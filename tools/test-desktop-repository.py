#!/usr/bin/env python3
"""Exercise the actual release inputs in a temporary directory. Uses public material only."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import tempfile

from desktop_repository import FEATURES, NAME, PREFIX, bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--desktop-repository', type=Path, required=True)
    parser.add_argument('--desktop-lock', type=Path, required=True)
    parser.add_argument('--desktop-lock-sha256', required=True)
    args = parser.parse_args()
    source = args.desktop_repository
    profile, files = bundle(source, args.desktop_lock, args.desktop_lock_sha256)
    lock = json.loads(args.desktop_lock.read_bytes())
    if set(profile['packages']) != set(FEATURES) or len(files) != 13:
        raise RuntimeError('Incorrect desktop output set')

    rejected = []
    with tempfile.TemporaryDirectory(prefix='desktop-repository-test-') as directory:
        root = Path(directory)
        for path, (data, mode) in files.items():
            if Path(path).parent != Path(PREFIX) or mode != 0o644:
                raise RuntimeError('Unexpected desktop file')
            name = Path(path).name
            for suffix in ('.db', '.files'):
                if name in (NAME + suffix, NAME + suffix + '.sig'):
                    name = name.replace(suffix, suffix + '.tar.zst')
            (root / name).write_bytes(data)

        def check(selected, digest=None):
            text = json.dumps(selected).encode()
            path = root / 'test-lock.json'
            path.write_bytes(text)
            return bundle(root, path, digest or hashlib.sha256(text).hexdigest())

        def reject(reason, selected=lock, digest=None):
            try:
                check(selected, digest)
            except ValueError:
                rejected.append(reason)
                return
            raise RuntimeError('Incorrectly accepted ' + reason)

        if check(lock)[1] != files:
            raise RuntimeError('Verified snapshot differs on repeat')
        reject('wrong lock digest', digest='0' * 64)
        other = copy.deepcopy(lock)
        other['fingerprint'] = 'F' * 40 if lock['fingerprint'] != 'F' * 40 else 'E' * 40
        reject('different certificate', other)
        other = copy.deepcopy(lock)
        del other['packages']['mutter']
        reject('missing provider', other)
        other = copy.deepcopy(lock)
        other['packages']['gnome-shell']['sha256'] = 'f' * 64
        reject('changed package identity', other)
        other = copy.deepcopy(lock)
        other['packages']['gnome-shell']['package'] = '../invalid'
        reject('invalid package basename', other)
        for name in (NAME + '.db.tar.zst', NAME + '.files.tar.zst.sig',
                     lock['packages']['mutter']['package'],
                     lock['packages']['gnome-control-center']['package'] + '.sig'):
            item = root / name
            original = item.read_bytes()
            item.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
            reject('damaged ' + name)
            item.write_bytes(original)
        item = root / 'certificate.gpg'
        item.rename(root / 'indirect')
        item.symlink_to('indirect')
        reject('indirect certificate')

    print(json.dumps(dict(signed_packages=sorted(FEATURES), repeat=True, rejected=rejected)))


if __name__ == '__main__':
    main()
