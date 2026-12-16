"""Unix archive formats: cpio (newc), ar, Debian packages (ar around tar), and ext2 and squashfs images."""

import struct
import zlib

from ouroboros_archive_generator.formats import MTIME, check_padding, gzip_stored, tar_wrap


def _pad(blob: bytes, align: int, fill: bytes = b"\x00") -> bytes:
    return blob + fill * (-len(blob) % align)


def _cpio_entry(name: str, data: bytes, mode: int, nlink: int) -> bytes:
    raw = name.encode("utf-8") + b"\x00"
    fields = (1, mode, 0, 0, nlink, MTIME, len(data), 0, 0, 0, 0, len(raw), 0)
    header = b"070701" + b"".join(b"%08X" % f for f in fields)
    return _pad(header + raw, 4) + _pad(data, 4)


def cpio_newc(name: str, data: bytes, padding: int = 0) -> bytes:
    """A "newc" cpio archive with one file. ``padding`` bytes follow the trailer, which ends reading."""
    check_padding(padding, 1, 0xFFFFFFFF)
    entry = _cpio_entry(name, data, 0o100644, 1)
    return entry + _cpio_entry("TRAILER!!!", b"", 0, 1) + bytes(padding)


def _ar_member(field: str, data: bytes, file_fields: bool = True) -> bytes:
    """One member: 60-byte header, data, newline padding. The "//" table leaves its file fields blank."""
    mtime, uid, gid, mode = (str(MTIME), "0", "0", "100644") if file_fields else ("", "", "", "")
    header = f"{field:<16}{mtime:<12}{uid:<6}{gid:<6}{mode:<8}{len(data):<10}`\n".encode("ascii")
    if len(header) != 60:
        raise ValueError(f"ar header field overflow for {field!r}")
    return header + _pad(data, 2, b"\n")


def ar_archive(members: list[tuple[str, bytes]]) -> bytes:
    """A GNU ar archive. Names longer than 15 bytes go in the "//" long-name table."""
    table = bytearray()
    fields = []
    for name, _ in members:
        if "/" in name:
            raise ValueError(f"ar member names cannot contain '/': {name!r}")
        if len(name) <= 15:
            fields.append(f"{name}/")
        else:
            fields.append(f"/{len(table)}")
            table += f"{name}/\n".encode()
    out = b"!<arch>\n"
    if table:
        out += _ar_member("//", bytes(table), file_fields=False)
    for field, (_, data) in zip(fields, members, strict=True):
        out += _ar_member(field, data)
    return out


_CONTROL = (
    b"Package: ouroboros-archive-generator-step\n"
    b"Version: 1.0\n"
    b"Architecture: all\n"
    b"Maintainer: ouroboros-archive-generator <ouroboros-archive-generator@example.invalid>\n"
    b"Description: one step of a cycle of archives that ends where it started\n"
)


def _control_tar_gz() -> bytes:
    # tar_wrap, not tarfile: tarfile pads to a 10 KiB record, and ouroboros.zip carries a copy of it
    tar = tar_wrap("./control", _CONTROL)
    return gzip_stored(tar, zlib.crc32(tar))


def deb_package(name: str, data: bytes) -> bytes:
    """A Debian binary package whose uncompressed data.tar holds one file, ``./name``."""
    return ar_archive(
        [
            ("debian-binary", b"2.0\n"),
            ("control.tar.gz", _control_tar_gz()),
            ("data.tar", tar_wrap(f"./{name}", data)),
        ]
    )


_EXT2_BLOCK = 1024
_EXT2_INODES = 16  # one 8-bit multiple that fills whole inode-table blocks; inodes 1-10 are reserved
_EXT2_INODE_SIZE = 128
_EXT2_DIRECT = 12
_EXT2_PER_INDIRECT = _EXT2_BLOCK // 4
_EXT2_ROOT, _EXT2_LOST_FOUND, _EXT2_FILE = 2, 11, 12
_EXT2_BLOCKS_PER_GROUP = 8 * _EXT2_BLOCK  # one bitmap block's worth


def _ext2_inode(mode: int, size: int, links: int, blocks: list[int], indirect: int = 0) -> bytes:
    pointers = (blocks[:_EXT2_DIRECT] + [0] * _EXT2_DIRECT)[:_EXT2_DIRECT] + [indirect, 0, 0]
    sectors = (len(blocks) + (1 if indirect else 0)) * (_EXT2_BLOCK // 512)
    return struct.pack(
        "<HHIIIIIHHIII15IIIII12s",
        mode,
        0,  # uid
        size,
        MTIME,  # accessed
        MTIME,  # changed
        MTIME,  # modified
        0,  # deleted
        0,  # gid
        links,
        sectors,
        0,  # flags
        0,
        *pointers,
        0,  # generation
        0,  # extended attribute block
        0,  # high 32 bits of the size
        0,  # fragment address
        bytes(12),
    )


def _ext2_dir_block(entries: list[tuple[int, bytes]]) -> bytes:
    """A directory block; the last entry's record runs to the end of the block."""
    out = bytearray()
    for i, (inode, name) in enumerate(entries):
        length = (8 + len(name) + 3) // 4 * 4
        if i == len(entries) - 1:
            length = _EXT2_BLOCK - len(out)
        out += struct.pack("<IHBB", inode, length, len(name), 0) + name.ljust(length - 8, b"\x00")
    return bytes(out)


def _bitmap(used: int, valid: int) -> bytes:
    """A bitmap block: the first ``used`` bits set, and every bit past ``valid`` set as padding."""
    bits = bytearray(_EXT2_BLOCK)
    for i in list(range(used)) + list(range(valid, 8 * _EXT2_BLOCK)):
        bits[i // 8] |= 1 << (i % 8)
    return bytes(bits)


def ext2_image(name: str, data: bytes) -> bytes:
    """An ext2 image (revision 1, no optional features, no checksums) holding one file.

    The data starts at block 3, right after the boot block, superblock and group descriptors;
    everything else follows it, so little sits in front of the data.
    """
    raw = name.encode("utf-8")
    if not 0 < len(raw) <= 255 or b"/" in raw:
        raise ValueError(f"{name!r} is not a valid ext2 file name")
    count = -(-len(data) // _EXT2_BLOCK)
    if count > _EXT2_DIRECT + _EXT2_PER_INDIRECT:
        raise ValueError(f"{len(data)} bytes needs a double-indirect block, which this image doesn't use")
    first_data = 3
    data_blocks = list(range(first_data, first_data + count))
    after = first_data + count
    indirect = after if count > _EXT2_DIRECT else 0
    after += 1 if indirect else 0
    block_bitmap, inode_bitmap, inode_table = after, after + 1, after + 2
    inode_blocks = _EXT2_INODES * _EXT2_INODE_SIZE // _EXT2_BLOCK
    root_dir = inode_table + inode_blocks
    lost_found_dir = root_dir + 1
    total = lost_found_dir + 1
    if total > _EXT2_BLOCKS_PER_GROUP:
        raise ValueError("the image would need a second block group")

    image = bytearray(total * _EXT2_BLOCK)

    def put(block: int, blob: bytes) -> None:
        image[block * _EXT2_BLOCK : block * _EXT2_BLOCK + len(blob)] = blob

    free_inodes = _EXT2_INODES - _EXT2_FILE
    superblock = struct.pack(
        "<IIIIIIIIIIIIIHhHHHHIIIIHHIHHIII16s16s",
        _EXT2_INODES,
        total,  # blocks
        0,  # reserved for root
        0,  # free blocks: every block is in use
        free_inodes,
        1,  # first data block: block 0 is the boot block
        0,  # log2(block size) - 10
        0,  # log2(fragment size) - 10
        _EXT2_BLOCKS_PER_GROUP,
        _EXT2_BLOCKS_PER_GROUP,  # fragments per group
        _EXT2_INODES,  # inodes per group
        0,  # last mounted
        MTIME,  # last written
        0,  # mount count
        -1,  # mounts before a check: never
        0xEF53,  # magic
        1,  # state: clean
        1,  # on errors: continue
        0,  # minor revision
        MTIME,  # last checked
        0,  # check interval: none
        0,  # creator OS: Linux
        1,  # revision 1: the fields below are present
        0,  # default uid for reserved blocks
        0,  # default gid for reserved blocks
        _EXT2_LOST_FOUND,  # first non-reserved inode
        _EXT2_INODE_SIZE,
        0,  # this superblock's group
        0,  # compatible features: none
        0,  # incompatible features: none
        0,  # read-only compatible features: none
        bytes.fromhex("0b0b0b0b20260101a000ec0000000001"),  # filesystem UUID
        b"ouroboros",  # volume name
    )
    put(1, superblock)
    put(2, struct.pack("<IIIHHHH12s", block_bitmap, inode_bitmap, inode_table, 0, free_inodes, 2, 0, b""))
    put(first_data, data)
    if indirect:
        put(indirect, struct.pack(f"<{count - _EXT2_DIRECT}I", *data_blocks[_EXT2_DIRECT:]))
    put(block_bitmap, _bitmap(total - 1, total - 1))  # bit i is block i + 1
    put(inode_bitmap, _bitmap(_EXT2_FILE, _EXT2_INODES))
    inodes = {
        _EXT2_ROOT: _ext2_inode(0o40755, _EXT2_BLOCK, 3, [root_dir]),
        _EXT2_LOST_FOUND: _ext2_inode(0o40700, _EXT2_BLOCK, 2, [lost_found_dir]),
        _EXT2_FILE: _ext2_inode(0o100644, len(data), 1, data_blocks, indirect),
    }
    for number, inode in inodes.items():
        at = inode_table * _EXT2_BLOCK + (number - 1) * _EXT2_INODE_SIZE
        image[at : at + _EXT2_INODE_SIZE] = inode
    put(root_dir, _ext2_dir_block([(_EXT2_ROOT, b"."), (_EXT2_ROOT, b".."),
                                   (_EXT2_LOST_FOUND, b"lost+found"), (_EXT2_FILE, raw)]))  # fmt: skip
    put(lost_found_dir, _ext2_dir_block([(_EXT2_LOST_FOUND, b"."), (_EXT2_ROOT, b"..")]))
    return bytes(image)


_SQUASHFS_BLOCK = 1 << 17
_SQUASHFS_UNCOMPRESSED_BLOCK = 1 << 24  # set in a data block's size: stored as is
_SQUASHFS_UNCOMPRESSED_META = 0x8000  # set in a metadata block's header: stored as is
_SQUASHFS_NONE = 0xFFFFFFFFFFFFFFFF
_SQUASHFS_FLAGS = (
    0x0001  # uncompressed inodes
    | 0x0002  # uncompressed data
    | 0x0008  # uncompressed fragments
    | 0x0010  # no fragments: the last block of a file is stored as a short block
    | 0x0100  # uncompressed extended attributes
    | 0x0200  # no extended attributes
    | 0x0800  # uncompressed ID table
)


def _squashfs_meta(payload: bytes) -> bytes:
    if len(payload) > 8192:
        raise ValueError("a squashfs metadata block holds at most 8 KiB")
    return struct.pack("<H", _SQUASHFS_UNCOMPRESSED_META | len(payload)) + payload


def squashfs_image(name: str, data: bytes) -> bytes:
    """A squashfs 4.0 image with nothing compressed: one file in a root directory.

    The file's data starts right after the 96-byte superblock, in blocks with no headers between
    them; their sizes live in the inode.
    """
    raw = name.encode("utf-8")
    if not 0 < len(raw) <= 256 or b"/" in raw:
        raise ValueError(f"{name!r} is not a valid squashfs file name")
    superblock_size = 96
    blocks = [data[i : i + _SQUASHFS_BLOCK] for i in range(0, len(data), _SQUASHFS_BLOCK)]
    file_inode = struct.pack(
        "<HHHHIIIIII",
        2,  # basic file
        0o644,
        0,  # uid: ID table entry 0
        0,  # gid: ID table entry 0
        MTIME,
        1,  # inode number
        superblock_size,  # where the data blocks start
        0xFFFFFFFF,  # no fragment
        0,
        len(data),
    ) + b"".join(struct.pack("<I", _SQUASHFS_UNCOMPRESSED_BLOCK | len(b)) for b in blocks)
    listing = struct.pack("<III", 0, 0, 1)  # one entry, its inode in metadata block 0, numbers from 1
    listing += struct.pack("<HhHH", 0, 0, 2, len(raw) - 1) + raw  # at offset 0, inode 1 + 0, a file
    root_inode = struct.pack(
        "<HHHHIIIIHHI",
        1,  # basic directory
        0o755,
        0,
        0,
        MTIME,
        2,  # inode number
        0,  # its listing's metadata block, from the directory table start
        2,  # links
        len(listing) + 3,  # listing size, plus 3 as squashfs counts it
        0,  # offset of the listing in its block
        3,  # parent: one more than the inode count marks the root
    )
    inode_table_at = superblock_size + len(data)
    inode_table = _squashfs_meta(file_inode + root_inode)
    directory_table_at = inode_table_at + len(inode_table)
    directory_table = _squashfs_meta(listing)
    ids_at = directory_table_at + len(directory_table)
    ids = _squashfs_meta(struct.pack("<I", 0))  # uid and gid 0
    id_index_at = ids_at + len(ids)
    id_index = struct.pack("<Q", ids_at)
    end = id_index_at + len(id_index)
    superblock = struct.pack(
        "<IIIIIHHHHHHQQQQQQQQ",
        0x73717368,  # "hsqs"
        2,  # inodes
        MTIME,
        _SQUASHFS_BLOCK,
        0,  # fragment entries
        1,  # compressor: gzip, never used
        _SQUASHFS_BLOCK.bit_length() - 1,
        _SQUASHFS_FLAGS,
        1,  # ID table entries
        4,  # version 4.0
        0,
        len(file_inode),  # root inode: metadata block 0, at this offset
        end,  # bytes used
        id_index_at,
        _SQUASHFS_NONE,  # no extended attribute table
        inode_table_at,
        directory_table_at,
        ids_at,  # fragment table: empty, ending where the ID table begins
        _SQUASHFS_NONE,  # no export table
    )
    return superblock + data + inode_table + directory_table + ids + id_index


_EROFS_BLOCK_BITS = 9
_EROFS_BLOCK = 1 << _EROFS_BLOCK_BITS
_EROFS_SUPERBLOCK_AT = 1024
_EROFS_INODE = 32  # a compact inode; nids count 32-byte slots from the metadata start
_EROFS_FLAT_PLAIN, _EROFS_FLAT_INLINE = 0, 2
_EROFS_FT_REG_FILE, _EROFS_FT_DIR = 1, 2


def _erofs_inode(layout: int, mode: int, links: int, size: int, blkaddr: int, ino: int) -> bytes:
    return struct.pack("<HHHHIIIIHHI", layout << 1, 0, mode, links, size, 0, blkaddr, ino, 0, 0, 0)


def erofs_image(name: str, data: bytes) -> bytes:
    """An EROFS image with nothing compressed, no extended attributes and no checksums.

    The superblock, both inodes and the root directory (stored inline after its inode) sit in the
    first three 512-byte blocks; the file's data follows in contiguous blocks.
    """
    raw = name.encode("utf-8")
    if not 0 < len(raw) <= 255 or b"/" in raw:
        raise ValueError(f"{name!r} is not a valid EROFS file name")
    first_data = 3
    count = -(-len(data) // _EROFS_BLOCK)

    root_nid = (_EROFS_SUPERBLOCK_AT + 128) // _EROFS_INODE  # the first slot past the superblock
    entries = sorted(
        [(b".", root_nid, _EROFS_FT_DIR), (b"..", root_nid, _EROFS_FT_DIR), (raw, 0, _EROFS_FT_REG_FILE)]
    )
    dir_at = (root_nid + 1) * _EROFS_INODE
    dir_size = 12 * len(entries) + sum(len(entry[0]) for entry in entries)
    file_nid = -(-(dir_at + dir_size) // _EROFS_INODE)
    entries = [(n, file_nid if t == _EROFS_FT_REG_FILE else nid, t) for n, nid, t in entries]
    if (file_nid + 1) * _EROFS_INODE > first_data * _EROFS_BLOCK:
        raise ValueError("the metadata does not fit in front of the data")

    dirents, names = bytearray(), bytearray()
    for entry_name, nid, kind in entries:
        dirents += struct.pack("<QHBB", nid, 12 * len(entries) + len(names), kind, 0)
        names += entry_name
    total = first_data + count
    superblock = struct.pack(
        "<IIIBBHQQIIII16s16sIHHHBBIQB23s",
        0xE0F5E1E2,  # magic
        0,  # checksum: unused, since the checksum feature is off
        0,  # compatible features: none
        _EROFS_BLOCK_BITS,
        0,  # superblock extension slots
        root_nid,
        2,  # inodes
        MTIME,  # build time, which compact inodes use as their time
        0,
        total,  # blocks
        0,  # metadata starts at block 0, so nids are offsets / 32 from the image start
        0,  # no shared extended attributes
        bytes.fromhex("0b0b0b0b20260101a000e0f500000001"),  # uuid
        b"ouroboros",  # volume name
        0,  # incompatible features: none
        0,  # compression algorithms: none
        0,  # extra devices
        0,
        0,  # directory blocks are filesystem blocks
        0,
        0,
        0,  # no packed inode
        0,
        b"",
    )
    image = bytearray(total * _EROFS_BLOCK)
    image[_EROFS_SUPERBLOCK_AT : _EROFS_SUPERBLOCK_AT + len(superblock)] = superblock
    root = _erofs_inode(_EROFS_FLAT_INLINE, 0o40755, 2, dir_size, 0, 1)
    image[root_nid * _EROFS_INODE : dir_at] = root
    image[dir_at : dir_at + dir_size] = bytes(dirents + names)
    file_inode = _erofs_inode(_EROFS_FLAT_PLAIN, 0o100644, 1, len(data), first_data if data else 0, 2)
    image[file_nid * _EROFS_INODE : (file_nid + 1) * _EROFS_INODE] = file_inode
    image[first_data * _EROFS_BLOCK : first_data * _EROFS_BLOCK + len(data)] = data
    return bytes(image)
