#!/usr/bin/env python3
"""Build the optional offline support ZIP from an authenticated Arch update.

The signed manifest already distributed in Boot Arch is authoritative. This ZIP
just groups the same three packages used for normal downloads.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from zipfile import ZipFile, ZipInfo, ZIP_STORED


def require(check, message):
    if not check:
        raise ValueError(message)


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def build(directory, destination):
    config = Path(__file__).resolve().parents[1] / 'android/config'
    key = config / 'catalog-public-key.der'
    public = json.loads((config / 'catalog-public-key.json').read_bytes())
    require(digest(key) == public['spki_sha256'], 'Wrong support key')
    data = (directory / 'manifest-v1.json').read_bytes()
    require(0 < len(data) <= 2 << 20, 'Invalid manifest size')
    subprocess.run(['openssl', 'dgst', '-sha256', '-keyform', 'DER', '-verify', key,
                    '-signature', directory / 'manifest-v1.json.sig'],
                   input=b'PurePixelArchSupportV1\0' + data, stdout=subprocess.DEVNULL, check=True)
    manifest = json.loads(data)
    items = manifest['packages']
    require(manifest['model'] == 'TB132FU' and len(items) == 3 and
            {p['role'] for p in items} == {'kernel', 'mesa', 'platform'}, 'Wrong support set')
    names = [p['filename'] for p in items]
    require(len(set(names)) == 3 and sum(p['bytes'] for p in items) <= 512 << 20,
            'Unexpected bundle size or duplicate name')
    for p in items:
        name = p['filename']
        require(name == Path(name).name and name.endswith('-aarch64.pkg.tar.zst'), 'Invalid name')
        source = directory / name
        require(source.is_file() and not source.is_symlink() and
                source.stat().st_size == p['bytes'] > 0 and digest(source) == p['sha256'], 'Wrong package bytes')
    partial = destination.with_name(destination.name + '.partial')
    require(not os.path.lexists(destination), 'Refusing to overwrite an archive')
    with ZipFile(partial, 'x', compression=ZIP_STORED, allowZip64=False) as z:
        for name in names:
            entry = ZipInfo(name)
            entry.external_attr = 0o100644 << 16
            with (directory / name).open('rb') as src, z.open(entry, 'w') as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
    with ZipFile(partial) as z:
        require(z.namelist() == names, 'Wrong file set')
        for p in items:
            entry = z.getinfo(p['filename'])
            require(entry.compress_type == ZIP_STORED and entry.file_size == p['bytes'], 'Wrong stored size')
            with z.open(entry) as src:
                require(hashlib.file_digest(src, 'sha256').hexdigest() == p['sha256'], 'Wrong stored digest')
    with partial.open('rb') as f:
        os.fsync(f.fileno())
    os.link(partial, destination)
    partial.unlink()
    print(json.dumps(dict(id=manifest['id'], version=manifest['target']['kernel_release'],
                          filename=destination.name, bytes=destination.stat().st_size, sha256=digest(destination),
                          manifest_sha256=hashlib.sha256(data).hexdigest(), package_count=len(items)), indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--support-dir', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    build(args.support_dir, args.output)
