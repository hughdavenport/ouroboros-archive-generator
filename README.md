# ouroboros-archive-generator

Builds an `ouroboros.zip` that passes through a chain of up to twenty-four other archive formats,
in random order, and comes back to itself byte for byte:

```
$ uv run ouroboros-archive-generator --seed 6 --all-layers out/
profile all
seed 6
ouroboros.zip -> ouroboros.cpio -> ouroboros.cab -> ouroboros.zoo -> ouroboros.rar.zst.lz4 -> ... -> ouroboros.zip.lzo -> ouroboros.zip
```

The methods are gz, 7z, xz, tar, zst, cpio, lz4, ar, lzo, br (brotli), lzfse, deb, ext2, squashfs
and erofs (filesystem images), lha, arj, rar, pdf (a PDF with the next layer attached), cab, fat
(a FAT12 disk image), t64 (a Commodore 64 tape image), zoo and arc.
zip is always first, because it carries the quine.

```sh
uv run ouroboros-archive-generator out/                 # every method, random order; prints the seed
uv run ouroboros-archive-generator --seed 42 out/       # reproducible order
uv run ouroboros-archive-generator --profile common out/   # only formats most people meet
uv run ouroboros-archive-generator --fixed-order out/   # gz -> arc -> 7z -> xz -> tar -> ... -> zoo
uv run ouroboros-archive-generator --disable-rar --disable-deb out/   # leave methods out
uv run ouroboros-archive-generator --all-layers out/    # also write every intermediate file
```

### Profiles

A profile picks the set of methods to chain. `--disable-<method>` flags apply on top, so
`--profile common --disable-rar` leaves out RAR, for example.

| Profile | Methods (zip is always there too) | For |
|---|---|---|
| `all` (default) | every method | the full tour |
| `common` | gz, xz, tar, zst, 7z, rar, pdf | what most people meet: tarballs, 7-Zip and RAR downloads, and PDFs |
| `unix` | gz, xz, tar, zst, lz4, lzo, br, cpio, ar, deb, ext2, squashfs, erofs | Linux packaging, distro tooling and filesystem images |
| `retro` | lha, arj, zoo, arc, cab, fat, t64, ar | the BBS and shareware era, the floppy disk and the C64 tape; ar (1971) gives ARC a name short enough to hold |

The `common` chain extracts with tools most machines already have, or can get easily: unzip,
tar, gzip, xz, zstd, 7-Zip, unrar and poppler's pdfdetach.

Stream methods name their output after their input (`ouroboros.7z` becomes `ouroboros.7z.gz`). Archive
methods are called `ouroboros.<ext>` and hold their input as a named member. With every method
disabled you get a plain zip that contains itself.

ARC stores member names of at most 12 characters (8.3 DOS names), and only `ouroboros.7z` and
`ouroboros.a` fit. So arc always directly wraps 7z or ar, in random orders too, and disabling
both 7z and ar while keeping arc is an error. ZOO has no such limit: its type-2 directory
entries carry the full name.

T64 stores names of at most 16 characters. It also keeps the first two bytes of the file it holds
in its directory entry, because a C64 program file starts with its load address. So t64 never
holds `ouroboros.zip` itself, which has to appear unchanged in every layer, and t64 with nothing
else enabled is an error.

## How it works

- **Only one layer compresses anything.** The zip member's DEFLATE stream `Z` is a generalised
  [Russ Cox quine](https://research.swtch.com/zip): it inflates to `P + Z + S`, where `P` and `S`
  are everything in the zip's member before and after the zip's own compressed data. The repeat
  that reproduces `P` is split across several matches and padded to an exact byte size, so `P`
  can be kilobytes of headers rather than one 258-byte match.
- **Every other layer stores its payload verbatim:**

  | Method | Stored as |
  |---|---|
  | gz | stored blocks |
  | 7z | the `Copy` coder |
  | xz | LZMA2 uncompressed chunks, check type None |
  | zst | raw blocks |
  | lz4 | uncompressed blocks |
  | lzo | blocks whose compressed size equals their uncompressed size |
  | lha | method `-lh0-` |
  | arj | method 0 |
  | rar | RAR 5 store |
  | pdf | an embedded-file stream with no filter |
  | cab | no compression |
  | br | uncompressed meta-blocks |
  | lzfse | a raw block |
  | fat | a FAT12 volume with the file in contiguous clusters and a VFAT long name |
  | ext2 | an ext2 volume with the file in contiguous blocks |
  | squashfs | a squashfs 4.0 image with nothing compressed |
  | erofs | an EROFS image with nothing compressed, the file in contiguous blocks |
  | t64 | a PRG file: all but its first two bytes, the load address, which sit in the directory |
  | zoo | no packing |
  | arc | method 2 |
  | tar, cpio, ar, deb | already stored |

  So `ouroboros.zip` appears unchanged inside every layer.
- **Sizes.** Several formats pad to a boundary (tar to 512, cpio to 4, ar to 2, xz to 4). Because
  `Z` contains that padding, its length depends on itself. The outermost layer is always one that
  can hold filler bytes, and it takes up the slack:

  | Method | Holds filler in |
  |---|---|
  | gz | an `FEXTRA` field |
  | 7z | a `kDummy` record |
  | zst, lz4 | a skippable frame |
  | cpio | trailing bytes |
  | cab | the reserved header area |

  A random order always puts one of these first.
- **Checksums.** The zip CRC-32 and the stored-data checksums of gz, rar, arj (CRC-32) and lha,
  zoo, arc (CRC-16) each cover data that contains all of these fields. Both CRCs are affine over
  GF(2), so the fields come from solving one linear system, with no brute force. Checksums that
  aren't linear (xxHash, Adler-32) are either left off or cover only headers.

  One case needs an extra free bit. CRC-16's polynomial has `x + 1` as a factor, so a CRC-16's
  parity is the parity of the data it covers, and in some orders ARC's comes out fixed and wrong.
  LHA and ZOO avoid this because their header CRCs also cover the field. In those orders ARC's
  timestamp moves on by one two-second tick, to 00:00:02, and that fixes the parity.

## Extracting each layer

To walk a whole chain automatically, run `ouroboros-walk`:

```sh
uv run ouroboros-walk out/ouroboros.zip
```

It extracts each layer in a fresh temporary directory, using the commands below, and prints
every command with that tool's output. It stops when the starting file comes back, recognised by its
bytes under any name (so a downloaded `ouroboros-common.zip` works as is) or by its name. It
exits 0 if the bytes match and 1 otherwise, including when a step fails.

The walker is safe to point at files you didn't make:
- tools run without a shell;
- file names are passed as `./name`, so a name starting with `-` can't pass for an option;
- each step must produce exactly one regular file, so symlinks and multi-file archives stop the
  walk;
- each step has a 60-second timeout and a 64 MiB size limit, and the walk gives up after 64 steps
  (`--max-steps`).

The extractors themselves still parse untrusted input, so their own bugs are not covered.

For walking by hand:

Each command takes only the file to extract, so you can paste it with any layer's name.
It extracts into the current directory and works out the output name itself. Most tools print
that name. xz, zstd and lz4 print only the input name, and their output is that name minus the
extension. The tests run the same tools, quietly. The last column is the
Ubuntu package.

| File | Command | Shows the output name by | Package |
|---|---|---|---|
| `ouroboros.zip` | `unzip ouroboros.zip` | default | unzip |
| `*.gz` | `gzip -d -k -v ouroboros.7z.gz` | `-v` | gzip |
| `ouroboros.7z` | `7z x -bb1 ouroboros.7z` | `-bb1` | 7zip |
| `*.xz` | `unxz -k -v ouroboros.zip.xz` | input name minus `.xz` | xz-utils |
| `ouroboros.tar` | `tar -xvf ouroboros.tar` | `-v` | tar |
| `*.zst` | `zstd -d -k ouroboros.cpio.zst` | input name minus `.zst` | zstd |
| `ouroboros.cpio` | `cpio -i -v -F ouroboros.cpio` | `-v` | cpio |
| `*.lz4` | `lz4 -d -m -v ouroboros.a.lz4` | input name minus `.lz4` | lz4 |
| `*.br` | `brotli -d -v ouroboros.deb.br` | input name minus `.br` | brotli |
| `*.lzfse` | `f=ouroboros.tar.lzfse; lzfse -decode -v -i "$f" -o "${f%.lzfse}"` | `-v` | lzfse |
| `ouroboros.a` | `ar xv ouroboros.a` | `v` | binutils |
| `*.lzo` | `lzop -d -v ouroboros.deb.lzo` | `-v` | lzop |
| `ouroboros.deb` | `dpkg-deb -X ouroboros.deb .` | `-X` (capital) | dpkg |
| `ouroboros.ext2` | `7z x -bb1 ouroboros.ext2` | `-bb1` | 7zip |
| `ouroboros.squashfs` | `unsquashfs -no-progress ouroboros.squashfs` | default | squashfs-tools |
| `ouroboros.erofs` | `fsck.erofs -d7 --extract=. ouroboros.erofs` | `-d7` (among debug lines) | erofs-utils |
| `ouroboros.lzh` | `lha x ouroboros.lzh` | default | lhasa |
| `ouroboros.arj` | `arj x -y ouroboros.arj` | default | arj |
| `ouroboros.rar` | `unrar x ouroboros.rar` | default | unrar |
| `ouroboros.pdf` | `pdfdetach -saveall ouroboros.pdf` | nothing: it is the one attachment | poppler-utils |
| `ouroboros.cab` | `cabextract ouroboros.cab` | default | cabextract |
| `ouroboros.img` | `mcopy -v -i ouroboros.img '::*' .` | `-v` | mtools |
| `ouroboros.t64` | `cbmconvert -v2 -t ouroboros.t64 && for f in *.prg; do mv -v "$f" "${f%.prg}"; done` | `-v2` | cbmconvert |
| `ouroboros.zoo` | `unar -D ouroboros.zoo` | default | unar |
| `ouroboros.arc` | `arc x ouroboros.arc` | default | arc |

A few of these need more than the obvious command:

- **zip:** the member is the next layer, such as `ouroboros.arc.gz`, except in a run with every
  method disabled. Then the zip contains itself, as a member called `ouroboros.zip`, and
  extracting it in place would overwrite the archive while unzip is reading it. Use
  `unzip -d unzipped ouroboros.zip` for that one. `ouroboros-walk` switches to it by itself.
- **xz:** `unxz` is `xz -d`.
- **lz4:** use `-m`. Without it, and with no output name, lz4 writes to stdout whenever stdout
  isn't a terminal, such as in a script. `-m` makes it derive the name from the input instead.
- **gz, xz and zstd:** `-k` keeps the input file (lz4 always does). You don't need it, but it lets you compare layers afterwards.
  With `-v`, gzip also prints `extra field of N bytes ignored`. That's expected: the field is the
  padding that holds the cycle's sizes together, and gzip skips it without error.
- **img:** `::*` means every file on the image's root directory. Quote it so the shell leaves it
  alone. `7z x ouroboros.img` reads the image too.
- **ext2:** 7-Zip reads ext2 without mounting it, and also writes the empty `lost+found`
  directory that e2fsck expects. `debugfs -R "rdump / ." ouroboros.ext2` works too, but as a
  normal user it complains that it can't change the files' owner.
- **squashfs:** unsquashfs writes into `squashfs-root/`. Add `-d .` to extract into the current
  directory instead (it then refuses to run if the directory isn't empty unless you also add `-f`).
- **lzfse:** the tool won't work out an output name, so the command makes one from the input
  name. It also fails on empty input, which a cycle never has.
- **erofs:** `fsck.erofs` checks the image as it extracts; `--extract=.` writes into the current
  directory.
- **t64:** cbmconvert adds the C64 file type, `.prg`, to every name it writes, so the loop takes it
  off again. It also puts the load address back in front of the file, so the result matches the
  file that went in. It prints to stderr even when all goes well.
- **pdf:** `pdfdetach -list ouroboros.pdf` shows the attachment's name first, if you want to see it.
  The PDF itself is one blank page; any PDF viewer with an attachments pane shows the file too.
- **deb:** `dpkg-deb -X` unpacks `data.tar`, which holds the next layer, and lists what it wrote
  (lower-case `-x` is silent). `ar xv ouroboros.deb` also works, but it leaves `data.tar` for you to
  extract.
- **arc:** use a native extractor (`arc` or `nomarch`), not `unar`. Every layer contains every
  other layer's headers, an ARJ header included. ARJ readers scan forward for the header magic, to
  handle self-extracting executables, and unar runs that check before its ARC check. So unar reads
  `ouroboros.arc` as an ARJ archive and extracts the wrong member. unar is fine for
  `ouroboros.zoo`, which has no native Ubuntu extractor.

To check that you got back where you started, compare the last ouroboros.zip with the first
using `cmp`, which prints nothing when the files are identical. Extract each step in its own
directory, so the zip that comes back doesn't land on top of the one you started with.

Here is `ouroboros-walk` on a short chain, made with `--seed 2` and every method disabled except gz, xz,
tar, zst and ar:

```
$ uv run ouroboros-walk out/ouroboros.zip

step 1: ouroboros.zip
$ unzip ./ouroboros.zip
    Archive:  ./ouroboros.zip
      inflating: ouroboros.tar.xz.zst
  -> ouroboros.tar.xz.zst (4,896 bytes)

step 2: ouroboros.tar.xz.zst
$ zstd -d -k ./ouroboros.tar.xz.zst
    ./ouroboros.tar.xz.zst: 4660 bytes
  -> ouroboros.tar.xz (4,660 bytes)

step 3: ouroboros.tar.xz
$ unxz -k -v ./ouroboros.tar.xz
    ./ouroboros.tar.xz: 4,660 B / 4,608 B = 1.011
  -> ouroboros.tar (4,608 bytes)

step 4: ouroboros.tar
$ tar -xvf ./ouroboros.tar
    ouroboros.a.gz
  -> ouroboros.a.gz (2,813 bytes)

step 5: ouroboros.a.gz
$ gzip -d -k -v ./ouroboros.a.gz
    ./ouroboros.a.gz:    -0.2% -- created ./ouroboros.a
  -> ouroboros.a (2,778 bytes)

step 6: ouroboros.a
$ ar xv ./ouroboros.a
    x - ouroboros.zip
  -> ouroboros.zip (2,710 bytes)

back to ouroboros.zip after 6 steps, sha256 7c94c308b3f4af8af1b150403311102263c61f5556c5786fbd9f1109975722a3: identical to the start
```

Each step shows the command, the tool's own output (indented), and the file it produced.

## Caution

This is a well-formed archive that never bottoms out. A scanner that unpacks archives
recursively without a depth or total-size limit will loop until something gives out. Every
format here is one such scanners routinely unpack. Only feed it to systems you're allowed to
test.

## Development

```sh
uv run pytest      # unit, integration and end-to-end tests against the real tools
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

The end-to-end tests extract every layer with its real tool and fail if any tool writes to
stderr or prints a warning. The tools are unzip, gzip, 7z, xz, tar, zstd, cpio, lz4, ar, lzop,
brotli, lzfse, dpkg-deb, lha, arj, unrar, cabextract, mtools, unar (zoo), arc, pdfdetach and
pdfinfo, unsquashfs, fsck.erofs, cbmconvert, and e2fsck and debugfs. On Ubuntu:

```sh
sudo apt install unzip 7zip xz-utils zstd cpio lz4 binutils lzop brotli lhasa arj unrar cabextract mtools unar arc poppler-utils squashfs-tools lzfse erofs-utils cbmconvert  # gzip, tar, dpkg, e2fsprogs are already there
```
