#!/usr/bin/env python3
"""Build an explicit hardware-only profile; never copy a development root/home."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile
import time
from desktop_repository import FEATURES, bundle

p = argparse.ArgumentParser()
p.add_argument('--work-root', type=Path, required=True)
p.add_argument('--output', type=Path, required=True)
p.add_argument('--record', type=Path, required=True)
p.add_argument('--package-release', type=int, default=1)
p.add_argument('--desktop-repository', type=Path, help='Signed ARM64 pacman repository and certificate.gpg')
p.add_argument('--desktop-lock', type=Path, help='Independently selected desktop package and signer lock')
p.add_argument('--desktop-lock-sha256', help='Expected lock digest from the release job')
a = p.parse_args()
desktop_options = (a.desktop_repository, a.desktop_lock, a.desktop_lock_sha256)
if any(value is not None for value in desktop_options) and not all(desktop_options):
    p.error('select the signed repository, desktop lock and its digest together')
source = Path(__file__).resolve().parents[1]
assert not a.output.exists() and not a.record.exists()
assert 1 <= a.package_release <= 999
work_root = a.work_root.resolve(strict=True)
assert work_root.is_dir()
assert all(path.resolve().is_relative_to(work_root) for path in (a.output, a.record))
desktop_lock = json.loads((source / 'native-components-lock.json').read_text())
graphics_lock = json.loads((source / 'native-graphics-runtime-lock.json').read_text())
assert graphics_lock['package'] == 'purepixel-tb132fu-mesa-runtime'
assert re.fullmatch(r'/opt/tb132fu/gpu-a[0-9]{2,6}', graphics_lock['prefix'])
assert re.fullmatch(r'[0-9.a-z-]+', graphics_lock['package_version'])
compatibility = json.loads((source / 'android/config/compatibility.json').read_text())
assert graphics_lock['kernel_image_sha256'] == compatibility['Image_sha256']
for relative in ['root-overlay/etc/tb132fu/native-graphics.env',
                 'public-overlay/etc/environment.d/60-tb132fu-native-gpu.conf',
                 'public-overlay/etc/systemd/user/org.gnome.Shell@.service.d/60-tb132fu-native-gpu.conf']:
    configuration = (source / relative).read_text()
    assert set(re.findall(r'/opt/tb132fu/gpu-a[0-9]+', configuration)) == {graphics_lock['prefix']}
    assert 'PANVK_KBASE_DRI3=1' in configuration
    assert 'MOZ_DRM_DEVICE=/dev/dri/card0' in configuration
desktop_versions = {p['name']: p['version'] for p in desktop_lock['packages']}
desktop_features = FEATURES
assert set(desktop_versions) == set(desktop_features) - {'mutter'}
assert all(v and all(c in '0123456789.:-' for c in v) for v in desktop_versions.values())
repository, snapshot = bundle(*desktop_options) if a.desktop_repository else (None, {})
a.record.mkdir(parents=True)
files = {}
scripts = ['boot_context.py', 'charging-init', 'cpu-idle-init', 'normal-power-init',
           'screen-power', 'system-sleep-init', 'tablet-mode', 'wifi-control',
           'desktop-latency', 'calibration.py', 'plymouth-init', 'support-status']
selected = ['usr/lib/tb132fu/' + n for n in scripts]
selected += ['etc/systemd/system/' + n for n in [
    'tb132fu-charging-init.service', 'tb132fu-cpu-idle.service',
    'tb132fu-desktop-latency.service',
    'tb132fu-cpu-idle.timer', 'tb132fu-normal-power.service',
    'tb132fu-oled-brightness.service', 'tb132fu-tablet-mode.service', 'tb132fu-wifi.service',
    'systemd-suspend.service.d/20-tb132fu-native.conf',
    'serial-getty@ttyGS0.service.d/20-native-console-opt-in.conf',
    'geoclue.service.d/10-tb132fu-avahi.conf']]
selected += ['etc/NetworkManager/conf.d/20-tb132fu-wifi.conf']
selected += ['etc/systemd/system/' + n + '.service.d/20-tb132fu-native.conf'
             for n in ['plymouth-start', 'plymouth-reboot', 'plymouth-poweroff',
                       'plymouth-halt', 'plymouth-switch-root-initramfs']]
selected += ['usr/share/plymouth/themes/tb132fu-arch/' + n
             for n in ['arch-logo.png', 'tb132fu-arch.plymouth', 'tb132fu-arch.script']]
selected += ['etc/systemd/' + n for n in [
    'logind.conf.d/20-tb132fu-native-keys.conf',
    'sleep.conf.d/20-tb132fu-native-bringup.conf',
    'system.conf.d/10-no-diagnostic-resets.conf',
    'user/wireplumber.service.d/30-tb132fu-native-video-only.conf']]
selected += ['etc/udev/rules.d/' + n for n in [
    '61-tb132fu-hf-mount.rules', '70-tb132fu-native-ion.rules', '70-tb132fu-native-system-heap.rules',
    '71-tb132fu-charging-init.rules', '72-tb132fu-panel-brightness.rules',
    '73-tb132fu-oled-brightness.rules', '99-tb132fu-touchscreen.rules',
    '99-tb132fu-pen.rules']]
selected += ['etc/udev/hwdb.d/61-tb132fu-pen.hwdb',
             'etc/udev/hwdb.d/70-tb132fu-pogo.hwdb',
             'etc/alsa/conf.d/70-tb132fu-speakers.conf',
             'etc/wireplumber/wireplumber.conf.d/51-tb132fu-native-audio.conf',
             'etc/wireplumber/wireplumber.conf.d/52-tb132fu-codec-discovery.conf',
             'usr/share/alsa/ucm2/TB132FU/HiFi.conf',
             'usr/share/alsa/ucm2/TB132FU/pcm.conf',
             'usr/share/libwacom/lenovo-tb132fu.tablet',
             'usr/local/bin/gnome-control-center',
             'etc/tb132fu/native-graphics.env',
             'usr/share/alsa/ucm2/conf.d/mt6885-mt6359/mt6885-mt6359.conf',
             'usr/share/applications/tb132fu-restart-purepixel.desktop',
             'usr/share/icons/hicolor/scalable/apps/tb132fu-purepixel.svg',
             'usr/share/glib-2.0/schemas/90-tb132fu-tablet.gschema.override',
             'usr/share/glib-2.0/schemas/org.purepixel.tb132fu.tablet.gschema.xml']
selected += ['usr/share/gnome-shell/extensions/fluid-refresh@tb132fu.purepixel/' + n
             for n in ['metadata.json', 'activity.js', 'extension.js', 'workspace.js']]
for name in selected:
    path = source / 'root-overlay' / name
    assert path.is_file() and not path.is_symlink(), name
    files[name] = (path.read_bytes(), 0o755 if name.startswith(('usr/lib/tb132fu/', 'usr/local/bin/')) else 0o644)
for path in sorted((source / 'public-overlay').rglob('*')):
    if path.is_dir():
        continue
    assert path.is_file() and not path.is_symlink()
    name = str(path.relative_to(source / 'public-overlay'))
    files[name] = (path.read_bytes(), 0o755 if name.startswith('usr/lib/tb132fu/') else 0o644)
files['usr/share/purepixel/plymouthd.conf'] = (
    (source / 'root-overlay/etc/plymouth/plymouthd.conf').read_bytes(), 0o644)

links = {
    'etc/systemd/system/sysinit.target.wants/tb132fu-calibration.service': '../tb132fu-calibration.service',
    'etc/systemd/system/bluetooth.target.wants/bluetooth.service': '/usr/lib/systemd/system/bluetooth.service',
    'etc/systemd/system/multi-user.target.wants/NetworkManager.service': '/usr/lib/systemd/system/NetworkManager.service',
    'etc/systemd/system/multi-user.target.wants/tb132fu-wifi.service': '../tb132fu-wifi.service',
    'etc/systemd/system/multi-user.target.wants/tb132fu-charging-init.service': '../tb132fu-charging-init.service',
    'etc/systemd/system/multi-user.target.wants/tb132fu-desktop-latency.service': '../tb132fu-desktop-latency.service',
    'etc/systemd/system/multi-user.target.wants/tb132fu-tablet-mode.service': '../tb132fu-tablet-mode.service',
    'etc/systemd/system/timers.target.wants/tb132fu-cpu-idle.timer': '../tb132fu-cpu-idle.timer',
    # Fresh DSP firmware owns protection; never replay volatile mixer snapshots.
    'etc/systemd/system/alsa-restore.service': '/dev/null',
    'etc/systemd/system/alsa-state.service': '/dev/null',
    'etc/udev/rules.d/90-alsa-restore.rules': '/dev/null',
    'etc/systemd/system/systemd-repart.service': '/dev/null',
    'etc/systemd/system/systemd-repart.socket': '/dev/null',
    'etc/systemd/system/systemd-factory-reset-reboot.service': '/dev/null',
    'etc/systemd/system/mkinitcpio-generate-shutdown-ramfs.service': '/dev/null',
    'etc/systemd/system/multi-user.target.wants/tb132fu-pacman-keyring.service': '../tb132fu-pacman-keyring.service',
}
if repository:
    unit = 'tb132fu-desktop-repository.service'
    if files.keys() & snapshot.keys():
        raise ValueError('Desktop repository ownership conflict')
    files.update(snapshot)
    files['usr/lib/tb132fu/desktop-repository'] = (
        (source / 'recipes/desktop-repository').read_bytes(), 0o755)
    files['etc/systemd/system/' + unit] = ((source / 'recipes' / unit).read_bytes(), 0o644)
    links['etc/systemd/system/multi-user.target.wants/' + unit] = '../' + unit
for name in files:
    assert not any(x in name for x in ['.ssh', 'board-calibration', 'native-bluetooth.conf', 'php', 'FileRise'])
    assert not name.startswith(('home/', 'var/lib/bluetooth/'))
    data = files[name][0]
    if name in snapshot and name.endswith(('.pkg.tar.xz', '.pkg.tar.zst')):
        # bundle() already verified the signature, package digest and identity.
        # Check actual package paths. GNOME embeds demo video source paths.
        import posixpath
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:*') as package:
            for member in package:
                path = Path(member.name)
                if path.is_absolute() or '..' in path.parts or not path.parts:
                    raise ValueError('Invalid desktop package path')
                if member.name != '.PKGINFO' and path.parts[0] not in ('etc', 'usr'):
                    raise ValueError('Unexpected desktop package directory')
                if member.issym():
                    target = posixpath.normpath(posixpath.join(str(path.parent), member.linkname))
                    if not target.startswith(('etc/', 'usr/')):
                        raise ValueError('Unexpected desktop package link')
                elif not (member.isfile() or member.isdir()):
                    raise ValueError('Unexpected desktop package entry')
    else:
        assert b'/home/' not in data, name
manifest = dict(version=1, source_commit=subprocess.check_output(
    ['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip(),
    desktop_components=desktop_versions, desktop_features=desktop_features,
    graphics_runtime=graphics_lock,
    desktop_lock_sha256=hashlib.sha256((source / 'native-components-lock.json').read_bytes()).hexdigest(),
    files_sha256={n: hashlib.sha256(d).hexdigest() for n, (d, _) in files.items()},
    links=links, per_device_firmware_and_calibration_required=True,
    public_hardware_qualified=False, no_human_accounts_or_personal_root=True)
if repository:
    manifest['desktop_repository'] = repository
    # This is the clean image selection. A preserving update may keep
    # older feature-compatible GNOME packages until the next full upgrade.
    manifest['desktop_components'] = {
        name: item['version'] for name, item in repository['packages'].items()}
    manifest['desktop_lock_sha256'] = repository['lock_sha256']
files['usr/share/purepixel/platform-profile.json'] = ((json.dumps(manifest, indent=2) + '\n').encode(), 0o644)
# Keep the precise factory build in the source lock. Require the programs
# and versioned tablet features in pacman so later patched point releases
# can upgrade together without changing the managed platform package.
desktop_dependencies = ''.join(f'depend = {name}\ndepend = {feature}\n'
                               for name, feature in sorted(desktop_features.items()))
info = (f'pkgname = purepixel-tb132fu-platform\npkgver = 0.1-{a.package_release}\n'
        'pkgdesc = Native TB132FU hardware and standard first-user GNOME integration\n'
        f'arch = aarch64\nbuilddate = {int(time.time())}\n'
        f'size = {sum(len(v[0]) for v in files.values())}\n'
        'license = custom:PurePixel-native-integration\n'
        'depend = python\ndepend = python-libevdev\ndepend = python-pyudev\n'
        'depend = gjs\ndepend = gdm\ndepend = sudo\n'
        'optdepend = rtkit: GNOME display thread scheduling and PipeWire priority requests\n'
        f'{desktop_dependencies}'
        'depend = networkmanager\ndepend = bluez\ndepend = wireplumber\ndepend = zram-generator\n'
        'depend = plymouth\n'
        'depend = alsa-utils\ndepend = purepixel-tb132fu-kernel-support\n'
        f"depend = {graphics_lock['package']}={graphics_lock['package_version']}\n"
        'depend = purepixel-tb132fu-sensor-proxy\n').encode()
install_script = b'''post_install() {
  systemd-hwdb update
}
post_upgrade() { post_install; }
'''
with tarfile.open(a.output, 'x:zst') as tar:
    for name, (data, mode) in [('.PKGINFO', (info, 0o644)), ('.INSTALL', (install_script, 0o644))] + sorted(files.items()):
        entry = tarfile.TarInfo(name)
        entry.mode, entry.size = mode, len(data)
        tar.addfile(entry, io.BytesIO(data))
    for name, target in links.items():
        entry = tarfile.TarInfo(name)
        entry.type, entry.linkname, entry.mode = tarfile.SYMTYPE, target, 0o777
        tar.addfile(entry)
result = dict(status='CLEAN_NATIVE_PLATFORM_PACKAGE_BUILT_HOST_ONLY', package=str(a.output),
              sha256=hashlib.sha256(a.output.read_bytes()).hexdigest(), files=len(files),
              links=len(links), no_personal_root_read_or_copied=True,
              kernel_or_partition_writes=False, hardware_pending=True)
(a.record / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
(a.record / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result))
