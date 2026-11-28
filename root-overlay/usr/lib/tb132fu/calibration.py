#!/usr/bin/python3
"""Read fitted calibration without writing its supplier; gate native radio startup."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

RUNTIME = Path('/run/tb132fu-calibration')
READY = RUNTIME / 'ready.json'
WIFI = Path('/var/lib/tb132fu/board-calibration/WIFI')
BLUETOOTH = Path('/etc/modprobe.d/tb132fu-native-bluetooth.conf')


class CalibrationFailure(RuntimeError):
    def __init__(self, first, inverse=None):
        super().__init__('Native calibration transaction failed')
        self.first_error = repr(first) if first is not None else None
        self.inverse_error = repr(inverse) if inverse is not None else None


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def stable_read(path, sizes, owner=0):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        before = os.fstat(fd)
        require(stat.S_ISREG(before.st_mode) and before.st_uid == owner and
                before.st_nlink == 1 and before.st_size in sizes,
                'Unexpected calibration file identity or size')
        data = bytearray()
        while len(data) <= max(sizes):
            part = os.read(fd, max(sizes) + 1 - len(data))
            if not part:
                break
            data.extend(part)
        after = os.fstat(fd)
        require(len(data) == before.st_size and all(
            getattr(before, key) == getattr(after, key) for key in
            ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns')),
            'Calibration supplier changed while reading')
        return bytes(data)
    finally:
        os.close(fd)


def read_record(root, relative, sizes):
    parts = Path(relative).parts
    require(parts and not Path(relative).is_absolute() and
            all(p not in ('.', '..') for p in parts), 'Invalid calibration leaf')
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        for component in parts[:-1]:
            next_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY |
                              os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        leaf = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                       dir_fd=fd)
        try:
            before = os.fstat(leaf)
            require(stat.S_ISREG(before.st_mode) and before.st_uid == 0 and
                    before.st_nlink == 1 and before.st_size in sizes,
                    'Unexpected fitted NVDATA record')
            data = os.read(leaf, max(sizes) + 1)
            after = os.fstat(leaf)
            require(len(data) == before.st_size and all(
                getattr(before, key) == getattr(after, key) for key in
                ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns')),
                'Fitted NVDATA record changed')
            return data
        finally:
            os.close(leaf)
    finally:
        os.close(fd)


def bluetooth_options(record):
    require(len(record) == 440, 'Unsupported fitted Bluetooth record size')
    address = record[:6]
    require(not address[0] & 1 and address not in (
        bytes(6), bytes([255]) * 6, bytes([2, 0, 0, 0, 0, 0])),
        'Invalid fitted Bluetooth identity')
    return ('options bt_drv_6893 native_bdaddr=' +
            ':'.join(f'{b:02X}' for b in address) + '\n').encode()


def publish(path, data, token):
    require(path.is_absolute() and re.fullmatch(r'[a-z0-9-]+', token),
            'Invalid calibration publication identity')
    parent = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for name in path.parent.parts[1:]:
            require(name not in ('.', '..'), 'Invalid calibration directory')
            try:
                next_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY |
                                  os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
            except FileNotFoundError:
                os.mkdir(name, 0o755, dir_fd=parent)
                os.fsync(parent)
                next_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY |
                                  os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
            os.close(parent)
            parent = next_fd
            identity = os.fstat(parent)
            require(identity.st_uid == 0 and not identity.st_mode & 0o022,
                    'Calibration destination directory is not owned')
        try:
            old = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            old = None
        require(old is None or (stat.S_ISREG(old.st_mode) and old.st_uid == 0 and
                               old.st_nlink == 1), 'Foreign calibration destination retained')
        temporary = '.' + path.name + '.' + token + '.new'
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                     os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=parent)
        try:
            with os.fdopen(fd, 'wb', closefd=False) as output:
                output.write(data)
                output.flush()
                os.fsync(fd)
        finally:
            os.close(fd)
        require(stable_read(path.parent / temporary, {len(data)}) == data,
                'Calibration staging readback differs')
        os.replace(temporary, path.name, src_dir_fd=parent, dst_dir_fd=parent)
        os.fsync(parent)
        require(stable_read(path, {len(data)}) == data,
                'Published calibration readback differs')
    finally:
        os.close(parent)


def partition_candidates(sysfs=Path('/sys/class/block')):
    result = []
    for entry in sysfs.iterdir():
        if not (entry / 'partition').is_file():
            continue
        physical = entry.resolve()
        if not str(physical).startswith('/sys/devices/platform/11270000.ufshci/'):
            continue
        fields = dict(line.split('=', 1) for line in (entry / 'uevent').read_text().splitlines()
                      if '=' in line)
        if fields.get('PARTNAME') != 'nvdata':
            continue
        require(re.fullmatch(r'sd[a-z]+[0-9]+', entry.name),
                'Unexpected fitted NVDATA device name')
        numbers = (entry / 'dev').read_text().strip()
        require(re.fullmatch(r'[0-9]+:[0-9]+', numbers), 'Invalid NVDATA device identity')
        major, minor = (int(n) for n in numbers.split(':'))
        result.append((Path('/dev') / entry.name, major, minor))
    require(len(result) == 1, 'Expected one fitted UFS NVDATA partition')
    return result[0]


def mount_record(path):
    # The owned runtime path has no mountinfo escape characters.
    require(re.fullmatch(r'/[A-Za-z0-9_./-]+', str(path)), 'Invalid private mountpoint')
    rows = [row for row in (line.split() for line in
            Path('/proc/self/mountinfo').read_text().splitlines())
            if len(row) > 5 and row[4] == str(path)]
    require(len(rows) <= 1, 'Ambiguous private mountpoint')
    return rows[0] if rows else None


class NativeIO:
    def __init__(self):
        self.source_fd = None
        self.mountpoint = RUNTIME / 'nvdata'
        self.mount_attempted = False
        self.source_numbers = None
        self.operations = []

    def command(self, arguments, **kw):
        q = subprocess.run(arguments, capture_output=True, text=True, **kw)
        self.operations.append(dict(arguments=arguments, returncode=q.returncode,
                                    stdout=q.stdout[:4096], stderr=q.stderr[:4096]))
        return q

    def mount(self):
        require(os.readlink('/proc/self/ns/mnt') != os.readlink('/proc/1/ns/mnt'),
                'Private provisioning mount namespace required')
        device, major, minor = partition_candidates()
        self.source_fd = os.open(device, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        identity = os.fstat(self.source_fd)
        require(stat.S_ISBLK(identity.st_mode) and identity.st_rdev == os.makedev(major, minor),
                'NVDATA block identity differs')
        self.source_numbers = f'{major}:{minor}'
        path = '/proc/self/fd/' + str(self.source_fd)
        q = self.command(['blkid', '-p', '-s', 'TYPE', '-o', 'value', path],
                         pass_fds=[self.source_fd])
        require(q.returncode == 0 and q.stdout.strip() == 'ext4',
                'Fitted NVDATA filesystem differs')
        self.mountpoint.mkdir(mode=0o700)
        require(mount_record(self.mountpoint) is None, 'Private NVDATA mount already occupied')
        self.mount_attempted = True
        q = self.command(['mount', '-i', '-t', 'ext4', '-o',
                          'ro,noload,nosuid,nodev,noexec', path, str(self.mountpoint)],
                         pass_fds=[self.source_fd])
        row = mount_record(self.mountpoint)
        require(q.returncode == 0 and row is not None and
                row[2] == self.source_numbers and 'ro' in row[5].split(','),
                'Read-only NVDATA mount did not complete')
        return self.mountpoint

    def unmount(self):
        row = mount_record(self.mountpoint)
        if self.mount_attempted and row is not None:
            require(row[2] == self.source_numbers and 'ro' in row[5].split(','),
                    'Private supplier identity changed; retained without unmount')
            q = self.command(['umount', str(self.mountpoint)])
            require(q.returncode == 0 and mount_record(self.mountpoint) is None,
                    'NVDATA retirement incomplete; no calibration admission')
        if self.source_fd is not None:
            os.close(self.source_fd)
            self.source_fd = None


def transaction(io, boot, kernel, wifi=WIFI, bluetooth=BLUETOOTH, ready=READY):
    first = None
    data = None
    try:
        root = io.mount()
        data = (read_record(root, 'APCFG/APRDEB/WIFI', {6144, 6146}),
                bluetooth_options(read_record(root, 'APCFG/APRDEB/BT_Addr', {440})))
    except BaseException as error:
        first = error
    try:
        io.unmount()
    except BaseException as inverse:
        raise CalibrationFailure(first, inverse) from (first or inverse)
    if first is not None:
        raise CalibrationFailure(first) from first
    publish(wifi, data[0], boot)
    publish(bluetooth, data[1], boot)
    result = dict(version=1, boot_id=boot, kernel_image_sha256=kernel,
                  wifi_sha256=hashlib.sha256(data[0]).hexdigest(),
                  bluetooth_options_sha256=hashlib.sha256(data[1]).hexdigest(),
                  supplier_retired=True)
    publish(ready, (json.dumps(result, indent=2) + '\n').encode(), boot)
    return result


def require_ready():
    from boot_context import native_context
    context = native_context()
    require(context is not None, 'Native radio calibration context required')
    data = stable_read(READY, set(range(1, 2049)))
    record = json.loads(data)
    require(record['version'] == 1 and record['boot_id'] == context['boot_id'] and
            record['kernel_image_sha256'] == context['kernel_image_sha256'] and
            record['supplier_retired'] is True, 'Native radio calibration is not ready')
    require(hashlib.sha256(stable_read(WIFI, {6144, 6146})).hexdigest() == record['wifi_sha256'] and
            hashlib.sha256(stable_read(BLUETOOTH, set(range(1, 128)))).hexdigest() == record['bluetooth_options_sha256'],
            'Native radio calibration changed after admission')


def main():
    require(os.geteuid() == 0 and sys.argv[1:] == ['start'],
            'Root native calibration entry point required')
    from boot_context import native_context
    context = native_context()
    require(context is not None, 'Native Arch boot context required')
    require(Path('/etc/tb132fu/install-profile').read_text().strip() == 'TB132FU_CLEAN_FIRST_USER_V1',
            'Clean native provisioning profile required')
    RUNTIME.mkdir(mode=0o700, exist_ok=True)
    with (RUNTIME / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(not READY.exists(), 'Calibration transaction already completed this boot')
        require(not (RUNTIME / 'first-error.json').exists(),
                'Previous calibration failure retained; no automatic retry')
        io = NativeIO()
        try:
            transaction(io, context['boot_id'], context['kernel_image_sha256'])
        except BaseException as error:
            failure = dict(boot_id=context['boot_id'], stage='failed',
                           error_type=type(error).__name__, message=str(error),
                           first_error=getattr(error, 'first_error', repr(error)),
                           inverse_error=getattr(error, 'inverse_error', None),
                           supplier_operations=io.operations,
                           calibration_admitted=False, source_partition_writes=False)
            publish(RUNTIME / 'first-error.json', (json.dumps(failure, indent=2) + '\n').encode(), context['boot_id'])
            raise
    print('Native calibration ready; read-only supplier retired')


if __name__ == '__main__':
    main()
