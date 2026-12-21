#!/usr/bin/env python3
"""Read only DTBO 34, G4 DTBs and the module ramdisk from a local Komodo image."""
from pathlib import Path
from struct import unpack_from
import sys
from zipfile import ZipFile, ZIP_STORED


def align(length, page):
    return (length + page - 1) // page * page


def extract(images, out):
    with images.open('vendor_kernel_boot.img') as boot:
        header = boot.read(4096)
        assert header[:8] == b'VNDRBOOT'
        version, page, size = unpack_from('<II8xI', header, 8)
        length, dt_size = unpack_from('<II', header, 2096)
        assert version == 4 and page == 2048 and length == 2128
        assert 0 < size < 32 << 20 and 0 < dt_size < 16 << 20
        start = align(length, page)
        boot.seek(start)
        ramdisk = boot.read(size)
        assert ramdisk[:4] == bytes.fromhex('02214c18') and len(ramdisk) == size
        (out / 'modules.lz4').write_bytes(ramdisk)
        boot.seek(start + align(size, page))
        trees = boot.read(dt_size)
        assert len(trees) == dt_size
        for n in range(8):
            magic, length = unpack_from('>II', trees)
            assert magic == 0xd00dfeed and 40 <= length <= len(trees)
            if n >= 4:
                (out / f'vendor.{n}.dtb').write_bytes(trees[:length])
            trees = trees[length:]
        assert not trees

    with images.open('dtbo.img') as img:
        header = img.read(4096)
        magic, total, _, stride, count, off = unpack_from('>6I', header)
        assert magic == 0xd7b7ab1e and count > 34 and stride == 32
        length, start = unpack_from('>II', header, off + stride * 34)
        assert length < 2 << 20 and start + length <= total
        img.seek(start)
        overlay = img.read(length)
        assert unpack_from('>II', overlay) == (0xd00dfeed, len(overlay))
        (out / 'dtbo.34.dtb').write_bytes(overlay)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    with ZipFile(sys.argv[1]) as factory:
        nested, = (i for i in factory.infolist() if Path(i.filename).match('image-komodo-*.zip'))
        if nested.compress_type != ZIP_STORED:
            raise ValueError('Expected a stored nested image ZIP')
        with factory.open(nested) as stream, ZipFile(stream) as images:
            extract(images, Path(sys.argv[2]))
