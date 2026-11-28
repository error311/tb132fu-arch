#!/usr/bin/env python3
"""Configure only a fresh authenticated distro tree for local GNOME first boot.

Run in the owned host-tools container with the fresh root at /target and its
extraction receipt at /receipt. Never run against the personal development tree.
"""
from pathlib import Path
import hashlib
import json
import os
import shutil

root = Path('/target')
assert os.geteuid() == 0 and root.is_mount()
receipt = json.loads(Path('/receipt/result.json').read_text())
assert receipt['status'] == 'FRESH_AUTHENTICATED_ARCH_BASE_EXTRACTED_NOT_CONFIGURED_OR_PUBLISHABLE'
assert receipt['personal_root_read_or_copied'] is False
assert Path(receipt['root']).name.startswith('tb132fu-arch-clean-')
assert 'ID=archarm' in (root / 'etc/os-release').read_text()
assert not (root / 'etc/tb132fu/install-profile').exists()
users = [line.split(':') for line in (root / 'etc/passwd').read_text().splitlines() if line]
assert [(u[0], u[2], u[5]) for u in users if 1000 <= int(u[2]) < 60000] == [('alarm', '1000', '/home/alarm')]
assert not (root / 'home/ryan').exists()
assert not (root / 'etc/sudoers.d/10-tb132fu-dev').exists()
assert not list((root / 'etc/ssh').glob('ssh_host_*'))

for name in ('passwd', 'shadow', 'group', 'gshadow'):
    path = root / 'etc' / name
    lines = []
    for line in path.read_text().splitlines():
        if not line:
            continue
        fields = line.split(':')
        if fields[0] == 'alarm':
            continue
        if name == 'shadow' and fields[0] == 'root':
            fields[1] = '!'
        if name in ('group', 'gshadow'):
            fields[-1] = ','.join(member for member in fields[-1].split(',') if member and member != 'alarm')
        lines.append(':'.join(fields))
    path.write_text('\n'.join(lines) + '\n')

home = root / 'home/alarm'
assert home.is_dir() and not home.is_symlink() and home.stat().st_uid == 1000
shutil.rmtree(home)  # This is the authenticated distro default, never a user's home.
assert not list((root / 'home').iterdir())
settings = {
    'etc/hostname': 'tb132fu-arch\n',
    'etc/locale.conf': 'LANG=en_US.UTF-8\n',
    'etc/gdm/custom.conf': '[daemon]\nWaylandEnable=true\nInitialSetupEnable=true\n',
    'etc/sudoers.d/10-tb132fu-wheel': '%wheel ALL=(ALL:ALL) ALL\n',
    'etc/tb132fu/install-profile': 'TB132FU_CLEAN_FIRST_USER_V1\n',
}
for relative, data in settings.items():
    path = root / relative
    assert not path.is_symlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data)
(root / 'etc/sudoers.d').chmod(0o750)
(root / 'etc/sudoers.d/10-tb132fu-wheel').chmod(0o440)

machine = root / 'etc/machine-id'
assert not machine.is_symlink()
machine.write_text('')
dbus = root / 'var/lib/dbus/machine-id'
if dbus.exists() or dbus.is_symlink():
    assert dbus.is_symlink() and dbus.readlink() == Path('/etc/machine-id')
else:
    dbus.parent.mkdir(parents=True, exist_ok=True)
    dbus.symlink_to('/etc/machine-id')

display = root / 'etc/systemd/system/display-manager.service'
assert not display.exists() and not display.is_symlink()
display.parent.mkdir(parents=True, exist_ok=True)
display.symlink_to('/usr/lib/systemd/system/gdm.service')
default = root / 'etc/systemd/system/default.target'
if default.is_symlink():
    assert default.readlink() in (Path('/usr/lib/systemd/system/multi-user.target'),
                                  Path('../system/multi-user.target'),
                                  Path('/usr/lib/systemd/system/graphical.target'))
    default.unlink()
assert not default.exists()
default.symlink_to('/usr/lib/systemd/system/graphical.target')
ssh = root / 'etc/systemd/system/multi-user.target.wants/sshd.service'
if ssh.exists() or ssh.is_symlink():
    assert ssh.is_symlink() and ssh.readlink() == Path('/usr/lib/systemd/system/sshd.service')
    ssh.unlink()

assert all(not (1000 <= int(line.split(':')[2]) < 60000)
           for line in (root / 'etc/passwd').read_text().splitlines() if line)
assert next(line.split(':')[1] for line in (root / 'etc/shadow').read_text().splitlines()
            if line.startswith('root:')) == '!'
assert not list((root / 'home').iterdir()) and not list((root / 'etc/ssh').glob('ssh_host_*'))
print(json.dumps(dict(status='CLEAN_FIRST_USER_CONFIGURATION_STAGED_PACKAGES_AND_NATIVE_QUALIFICATION_PENDING',
                     default_alarm_account_removed=True, root_password_locked=True,
                     human_accounts=0, developer_ssh=False, passwordless_sudo=False,
                     machine_id_empty=True, gdm_initial_setup=True,
                     gdm_user_session_not_yet_qualified=True)))
