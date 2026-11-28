"""Optional trusted Plymouth feedback, with an owned and checked DRM lifetime."""
import json
import os
import stat
import subprocess
import time
from pathlib import Path


class MaintenanceSplash:
    def __init__(self, area=Path('/run/tb132fu/support-update'),
                 control_program='/usr/bin/plymouth'):
        self.area = area
        self.child = None
        self.baseline = set()
        self.errors = []
        self.last_update = 0
        self.last_message = ''
        self.renderer_observed = False
        self.closed = False
        self.retired = True
        self.control_program = control_program
        self.updates_enabled = True

    def warn(self, operation, error):
        if len(self.errors) < 12:
            self.errors.append({'operation': operation, 'error': str(error)[:500]})

    @staticmethod
    def drm_holders():
        holders = set()
        for task in Path('/proc').iterdir():
            if not task.name.isdigit():
                continue
            try:
                for fd in (task / 'fd').iterdir():
                    try:
                        info = fd.stat()
                        if stat.S_ISCHR(info.st_mode) and os.major(info.st_rdev) == 226:
                            holders.add(int(task.name))
                    except FileNotFoundError:
                        pass
            except FileNotFoundError:
                pass
        return holders

    def control(self, *args, timeout=2, startup_poll=False):
        try:
            result = subprocess.run([self.control_program, *args], stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=timeout, close_fds=True)
            if result.returncode and not startup_poll:
                self.warn('control-' + args[0], result.stderr.decode(errors='replace'))
            return result.returncode == 0
        except (OSError, subprocess.TimeoutExpired) as error:
            if not startup_poll:
                self.warn('control-' + args[0], error)
            return False

    def start(self):
        try:
            if os.geteuid() != 0 or not Path('/usr/bin/plymouthd').is_file():
                raise RuntimeError('trusted maintenance renderer unavailable')
            self.baseline = self.drm_holders()
            if self.baseline:
                raise RuntimeError('an existing display owner is present')
            until = time.monotonic() + 3
            while True:
                ready = all(path.exists() and stat.S_ISCHR(path.stat().st_mode)
                            for path in (Path('/dev/dri/card0'), Path('/dev/tty1')))
                if ready or time.monotonic() >= until:
                    break
                time.sleep(.05)
            if not ready:
                raise RuntimeError('DRM device or VT has not appeared')
            self.area.mkdir(parents=True, exist_ok=True)
            Path('/run/plymouth').mkdir(mode=0o700, exist_ok=True)
            command_line = Path('/proc/cmdline').read_text().strip()
            command_line += ' plymouth.ignore-udev plymouth.set-mode-on-redraws'
            args = ['/usr/bin/plymouthd', '--no-daemon', '--mode=updates',
                    '--no-boot-log', '--graphical-boot', '--tty=/dev/tty1',
                    '--pid-file=/run/plymouth/maintenance.pid',
                    '--kernel-command-line=' + command_line]
            with (self.area / 'splash.log').open('xb') as log:
                self.child = subprocess.Popen(args, stdin=subprocess.DEVNULL,
                                              stdout=log, stderr=log, close_fds=True)
            self.retired = False
            until = time.monotonic() + 4
            while self.child.poll() is None:
                if self.control('--ping', timeout=1, startup_poll=True):
                    break
                if time.monotonic() >= until:
                    raise RuntimeError('renderer control endpoint not ready')
                time.sleep(.1)
            if self.child.poll() is not None or not self.control('show-splash'):
                raise RuntimeError('maintenance splash did not start')
            maps = Path('/proc') / str(self.child.pid) / 'maps'
            loaded = maps.read_text()
            self.renderer_observed = (self.child.pid in self.drm_holders() and
                                      '/plymouth/renderers/drm.so' in loaded and
                                      '/plymouth/script.so' in loaded)
            if not self.renderer_observed:
                self.warn('renderer-observation', 'DRM/script renderer not yet observed')
            self.stage('Preparing Arch support update')
            return True
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            self.warn('start', error)
            return False

    def stage(self, message):
        if (self.child is None or self.child.poll() is not None or self.closed or
                not self.updates_enabled):
            return
        if message != self.last_message:
            if self.control('update', '--status=' + message):
                self.last_message = message
            else:
                # One optional UI failure must not add another timeout to
                # every subsequent digest chunk. Keep the actual owner for
                # mandatory quit/join at retirement, but stop status traffic.
                self.updates_enabled = False

    def progress(self, label, done, total):
        now = time.monotonic()
        if now - self.last_update < 1 and done != total:
            return
        self.last_update = now
        percent = min(100, done * 100 // total) if total else 0
        self.stage(f'{label} - {percent}% ({done / 2**30:.1f} / {total / 2**30:.1f} GiB)')

    def close(self):
        if self.closed:
            return self.retired
        self.closed = True
        if self.child is None:
            return True
        try:
            if self.child.poll() is None:
                self.control('quit', timeout=5)
                try:
                    self.child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    # Updates mode never requests Plymouth's reboot/shutdown
                    # escrow helper. Termination is confined to our child.
                    self.warn('quit', 'control quit did not retire the child')
                    self.child.terminate()
                    try:
                        self.child.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        self.child.kill()
                        self.child.wait(timeout=3)
            self.retired = self.child.poll() is not None and not (self.drm_holders() - self.baseline)
        except (OSError, subprocess.SubprocessError) as error:
            self.warn('retirement', error)
            self.retired = False
        if not self.retired:
            self.warn('retirement', 'maintenance display owner remains')
        return self.retired

    def summary(self):
        return {'started': self.child is not None, 'renderer_observed': self.renderer_observed,
                'retired': self.retired, 'updates_enabled': self.updates_enabled,
                'errors': self.errors}

