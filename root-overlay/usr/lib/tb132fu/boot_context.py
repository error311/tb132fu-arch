#!/usr/bin/python3
"""Validate the native PID-1 handoff; keep explicit-root development boots.

This records OS/lifecycle selection. It does not authenticate a writable root
filesystem or establish locked-boot compatibility.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
from dataclasses import dataclass


class BootContextError(RuntimeError):
    pass


@dataclass(frozen=True)
class Paths:
    context: Path = Path('/run/tb132fu/boot-context.json')
    cmdline: Path = Path('/proc/cmdline')
    boot_id: Path = Path('/proc/sys/kernel/random/boot_id')
    compatible: Path = Path('/proc/device-tree/compatible')
    init_comm: Path = Path('/proc/1/comm')
    kernel_btf: Path = Path('/sys/kernel/btf/vmlinux')


def require(condition, message):
    if not condition:
        raise BootContextError(message)


def _directory(path):
    require(path.is_absolute(), 'absolute context directory required')
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for component in path.parts[1:]:
            require(component not in ('.', '..'), 'invalid context component')
            next_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY |
                              os.O_CLOEXEC | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'duplicate context field: ' + key)
        result[key] = value
    return result


def _read_record(path):
    parent = _directory(path.parent)
    try:
        owner = os.fstat(parent)
        require(owner.st_uid == 0 and not stat.S_IMODE(owner.st_mode) & 0o022,
                'context directory ownership/permissions differ')
        fd = os.open(path.name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW,
                     dir_fd=parent)
        try:
            before = os.fstat(fd)
            require(stat.S_ISREG(before.st_mode) and before.st_uid == 0 and
                    stat.S_IMODE(before.st_mode) == 0o444 and
                    before.st_nlink == 1 and 0 < before.st_size <= 2048,
                    'context must be a bounded root-owned immutable regular file')
            raw = os.read(fd, 2049)
            after = os.fstat(fd)
            fields = ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns')
            require(all(getattr(before, key) == getattr(after, key) for key in fields)
                    and len(raw) == before.st_size, 'context changed while reading')
        finally:
            os.close(fd)
    finally:
        os.close(parent)
    try:
        return json.loads(raw.decode('ascii'), object_pairs_hook=_unique_object)
    except (ValueError, UnicodeError) as error:
        raise BootContextError('invalid native context encoding') from error


def native_context(paths=Paths()):
    require(b'lenovo,tb132fu\0' in paths.compatible.read_bytes(),
            'unexpected native hardware')
    require(paths.init_comm.read_text().strip() == 'systemd',
            'native systemd PID 1 required')
    tokens = paths.cmdline.read_text().split()
    explicit = [word.split('=', 1)[1] for word in tokens
                if word.startswith('tb132fu.arch=')]
    require(explicit in ([], ['root']), 'conflicting/duplicate explicit boot selection')
    boot = paths.boot_id.read_text().strip()
    require(re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', boot),
            'invalid current boot ID')
    if not os.path.lexists(paths.context):
        # Existing qualified private A31/A32 images explicitly select root.
        # Retain their shutdown and power-service compatibility during migration.
        return dict(source='legacy-cmdline', os='arch', boot_id=boot) if explicit else None
    record = _read_record(paths.context)
    expected = {'version', 'os', 'boot_id', 'owner_pid', 'kernel_image_sha256',
                'kernel_BTF_sha256', 'root_uuid', 'media_uuid', 'generation',
                'nonce', 'source'}
    require(type(record) is dict and set(record) == expected,
            'unknown/missing native context fields')
    require(type(record['version']) is int and record['version'] == 1 and
            type(record['owner_pid']) is int and record['owner_pid'] == 1,
            'invalid context version/PID-1 producer')
    require(record['os'] == 'arch' and record['boot_id'] == boot,
            'foreign OS or stale boot context')
    require(record['source'] in ('explicit', 'oneshot'), 'unknown native selection source')
    for key in ('kernel_image_sha256', 'kernel_BTF_sha256'):
        require(isinstance(record[key], str) and
                re.fullmatch(r'[0-9a-f]{64}', record[key]), 'invalid kernel digest')
    require(isinstance(record['root_uuid'], str) and re.fullmatch(
        r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', record['root_uuid']),
        'invalid root UUID')
    require(isinstance(record['media_uuid'], str) and
            re.fullmatch(r'[A-F0-9]{4}-[A-F0-9]{4}', record['media_uuid']),
            'invalid qualified removable-media UUID')
    require(isinstance(record['generation'], str) and re.fullmatch(
        r'[a-z0-9][a-z0-9_-]{0,31}', record['generation']), 'invalid native generation')
    require(isinstance(record['nonce'], str) and
            re.fullmatch(r'[0-9a-f]{32}', record['nonce']), 'invalid selection nonce')
    with paths.kernel_btf.open('rb') as stream:
        actual = hashlib.file_digest(stream, 'sha256').hexdigest()
    require(actual == record['kernel_BTF_sha256'], 'current kernel differs from handoff')
    return record


def is_native_arch(paths=Paths()):
    return native_context(paths) is not None


def native_operation_allowed(command, owned, paths=Paths()):
    """Fresh selection admits work; a proven same-boot owner can still retire.

    Callers derive owned under their existing lock from their exact boot/helper
    or suspend-invocation record. It is never an externally supplied override.
    Losing the handoff record must not strand already-held hardware resources.
    """
    require(command in ('start', 'stop', 'status'), 'unknown native operation')
    require(type(owned) is bool, 'invalid native ownership observation')
    if owned and command in ('stop', 'status'):
        require(b'lenovo,tb132fu\0' in paths.compatible.read_bytes() and
                paths.init_comm.read_text().strip() == 'systemd',
                'unexpected retirement environment')
        return True
    return is_native_arch(paths)


def main():
    if sys.argv[1:] != ['require-arch'] or os.geteuid() != 0:
        raise SystemExit('Usage as root: boot_context.py require-arch')
    try:
        record = native_context()
    except (BootContextError, OSError) as error:
        print('Native handoff refused: ' + str(error), file=sys.stderr)
        raise SystemExit(255)
    if record is None:
        raise SystemExit(1)
    print(json.dumps(dict(os='arch', boot_id=record['boot_id'], source=record['source'])))


if __name__ == '__main__':
    main()
