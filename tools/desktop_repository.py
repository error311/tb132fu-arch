"""Admit an independently signed, four-package pacman snapshot into a hardware package.

No private keys, user keyrings, downloaded indexes or installed roots are used.
The release job selects the lock by digest, independently of the repository.
"""
import base64
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

NAME = 'purepixel-tb132fu'
PREFIX = 'usr/share/purepixel/desktop'
# The unmodified pacman.conf shipped with K7. Qualify a changed factory
# configuration before selecting it for automatic first-boot setup.
STOCK_CONFIG = '73cfbc401786a7b08c9ed61dbe000b78994e060d8b5a5b14d6de4a037fdc3d5f'
FEATURES = {
    'gnome-control-center': 'purepixel-tb132fu-settings=1',
    'gnome-settings-daemon': 'purepixel-tb132fu-zero-lux=1',
    'gnome-shell': 'purepixel-tb132fu-brightness=1',
    'mutter': 'purepixel-tb132fu-panel=1',
}


def require(test, reason):
    if not test:
        raise ValueError(reason)


def unique(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, 'Repeated key ' + key)
        obj[key] = value
    return obj


def regular(path, maximum):
    require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= maximum,
            'Missing, indirect or oversized input ' + path.name)
    data = path.read_bytes()
    require(0 < len(data) <= maximum, 'Unexpected size for ' + path.name)
    return data


def sha(data):
    return hashlib.sha256(data).hexdigest()


def descriptor(data):
    fields = {}
    for block in data.decode().strip().split('\n\n'):
        tag, *values = block.splitlines()
        require(re.fullmatch(r'%[A-Z0-9_]+%', tag) and tag not in fields, 'Invalid repository field')
        fields[tag] = values
    return fields


def index(data, full):
    rows = {}
    directories = set()
    files = set()
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:zst') as archive:
        for entry in archive:
            if entry.isdir():
                require(entry.name not in directories and '/' not in entry.name and len(directories) < 4,
                        'Unexpected repository directory')
                directories.add(entry.name)
                continue
            parent, _, leaf = entry.name.partition('/')
            require(entry.isfile() and 0 < entry.size <= 4 * 1024 * 1024 and parent in directories,
                    'Unexpected repository member')
            if full and leaf == 'files':
                require(parent not in files, 'Repeated file list')
                files.add(parent)
                continue
            require(leaf == 'desc' and parent not in rows, 'Unexpected repository entry')
            rows[parent] = descriptor(archive.extractfile(entry).read())
    require(len(rows) == 4 and rows.keys() == directories and (not full or files == directories),
            'Expected exactly four repository entries')
    return rows


def check_package(data, name, version, fields):
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:*') as archive:
        infos = [m for m in archive if m.name == '.PKGINFO']
        require(len(infos) == 1 and infos[0].isfile() and infos[0].size <= 65536, 'Invalid .PKGINFO')
        pkg = {}
        for line in archive.extractfile(infos[0]).read().decode().splitlines():
            key, sep, value = line.partition(' = ')
            if sep and not key.startswith('#'):
                pkg.setdefault(key, []).append(value)
    for key, value in [('pkgname', name), ('pkgver', version), ('arch', 'aarch64')]:
        require(pkg.get(key) == [value], 'Unexpected ' + key + ' in ' + name)
    for key, tag in [('provides', 'PROVIDES'), ('depend', 'DEPENDS'), ('conflict', 'CONFLICTS'),
                     ('replaces', 'REPLACES')]:
        require(sorted(pkg.get(key, [])) == sorted(fields.get('%' + tag + '%', [])),
                'Mismatched ' + key + ' in ' + name)
    offered = [v for v in pkg.get('provides', []) if v.startswith('purepixel-tb132fu-')]
    require(offered == [FEATURES[name]], 'Wrong tablet capability in ' + name)


def bundle(repo, lock_path, expected_hash):
    lock_bytes = regular(lock_path, 65536)
    require(sha(lock_bytes) == expected_hash, 'Desktop lock digest mismatch')
    lock = json.loads(lock_bytes, object_pairs_hook=unique)
    require(set(lock) == {'schema_version', 'fingerprint', 'packages'} and
            type(lock['schema_version']) is int and lock['schema_version'] == 1 and
            lock['packages'].keys() == FEATURES.keys(), 'Invalid desktop lock')
    fp = lock['fingerprint']
    require(re.fullmatch('[A-F0-9]{40}', fp), 'Expected the full primary signing fingerprint')
    require(repo.is_dir() and not repo.is_symlink(), 'Invalid desktop repository')
    # Read every byte exactly once. Only the copies verified below reach the archive.
    out = {}
    with tempfile.TemporaryDirectory(prefix='tb132fu-desktop-') as home:
        work = Path(home)
        gpg = ['gpg', '--no-options', '--homedir', home, '--batch', '--no-autostart',
               '--no-auto-key-retrieve', '--no-auto-key-locate']

        def run(*args, data=None):
            result = subprocess.run([*gpg, *args], input=data, capture_output=True, timeout=30)
            require(result.returncode == 0, 'OpenPGP check failed for ' + args[-1])
            return result.stdout

        cert = regular(repo / 'certificate.gpg', 256 * 1024)
        info = run('--with-colons', '--show-keys', data=cert).decode().splitlines()
        keys = [row.split(':') for row in info if row.startswith(('pub:', 'sec:', 'ssb:'))]
        require(len(keys) == 1 and keys[0][0] == 'pub' and keys[0][1] not in ('e', 'r', 'd') and
                next((line.split(':')[9] for line in info if line.startswith('fpr:')), '') == fp,
                'Wrong or unusable desktop certificate')
        run('--import-options', 'import-minimal', '--import', data=cert)
        out['certificate.gpg'] = run('--export', fp)

        def verify(src, dst, maximum):
            data = regular(repo / src, maximum)
            sig = regular(repo / (src + '.sig'), 16384)
            (work / 'payload').write_bytes(data)
            (work / 'payload.sig').write_bytes(sig)
            status = run('--status-fd', '1', '--verify', str(work / 'payload.sig'), str(work / 'payload'))
            records = [s.split() for s in status.decode().splitlines() if s.startswith('[GNUPG:] ')]
            valid = [r for r in records if r[1] == 'VALIDSIG']
            require(len(valid) == 1 and valid[0][-1] == fp and
                    not any(r[1] in {'EXPSIG', 'EXPKEYSIG', 'REVKEYSIG', 'BADSIG', 'ERRSIG'}
                            for r in records), 'Unexpected signature on ' + src)
            out[dst] = data
            out[dst + '.sig'] = sig
            return data

        for suffix in ('.db', '.files'):
            dst = NAME + suffix
            verify(dst + '.tar.zst', dst, 4 * 1024 * 1024)
        rows = index(out[NAME + '.db'], False)
        require(rows == index(out[NAME + '.files'], True), 'Different repository and file indexes')
        for name, item in lock['packages'].items():
            require(set(item) == {'version', 'package', 'sha256'}, 'Unexpected lock fields')
            filename, version = item['package'], item['version']
            require(re.fullmatch(r'(?:[0-9]+:)?[0-9a-zA-Z.+_]+-[0-9.]+', version) and
                    filename in [name + '-' + version.split(':')[-1] + '-aarch64.pkg.tar.' + ext
                                 for ext in ('zst', 'xz')], 'Unexpected package name')
            data = verify(filename, filename, 64 * 1024 * 1024)
            require(sha(data) == item['sha256'], 'Unexpected package digest for ' + name)
            fields = rows.get(name + '-' + version, {})
            expected = {'NAME': name, 'VERSION': version, 'ARCH': 'aarch64', 'FILENAME': filename,
                        'CSIZE': str(len(data)), 'SHA256SUM': sha(data),
                        'PGPSIG': base64.b64encode(out[filename + '.sig']).decode()}
            for key, value in expected.items():
                require(fields.get('%' + key + '%') == [value], 'Wrong ' + key + ' for ' + name)
            check_package(data, name, version, fields)
    profile = dict(name=NAME, fingerprint=fp, lock_sha256=expected_hash, packages=lock['packages'],
                   stock_config_sha256=STOCK_CONFIG)
    return profile, {PREFIX + '/' + name: (data, 0o644) for name, data in out.items()}
