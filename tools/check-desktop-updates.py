#!/usr/bin/python3
"""Read-only GNOME package preflight. Use after staging current sync DBs in a disposable Arch root."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

FEATURES = {
    'gnome-control-center': 'purepixel-tb132fu-settings=1',
    'gnome-settings-daemon': 'purepixel-tb132fu-zero-lux=1',
    'gnome-shell': 'purepixel-tb132fu-brightness=1',
    'mutter': 'purepixel-tb132fu-panel=1',
}


def execute(*args):
    return subprocess.run(args, env={**os.environ, 'LC_ALL': 'C'}, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--after-upgrade', action='store_true',
                        help='also reject an incomplete upgrade or unapplied package changes')
    args = parser.parse_args()
    if Path('/var/lib/pacman/db.lck').exists():
        sys.exit('A package transaction is active or needs recovery.')
    errors = []
    database = execute('pacman', '-Dk')
    if database.returncode:
        errors.append(database.stderr.strip() or 'Pacman database check failed')
    missing = execute('pacman', '-T', *FEATURES.values())
    if missing.returncode:
        errors.append('Missing tablet features: ' + (missing.stdout or missing.stderr).strip())
    programs = execute('pacman', '-Q', *FEATURES, 'purepixel-tb132fu-platform')
    if programs.returncode:
        errors.append(programs.stderr.strip())
    versions = dict(line.split(' ', 1) for line in programs.stdout.splitlines() if ' ' in line)
    holds = {}
    for name in ['IgnorePkg', 'IgnoreGroup']:
        found = execute('pacman-conf', name)
        if found.returncode:
            errors.append('Could not read ' + name)
        elif found.stdout.strip():
            holds[name] = found.stdout.split()
    if holds:
        errors.append('Package holds are active. Repeat the release test without them.')
    plan = execute('pacman', '-Sup', '--noconfirm', '--print-format', '%r|%n|%v')
    pending = []
    if plan.returncode:
        errors.append((plan.stderr + '\n' + plan.stdout).strip())
    else:
        pending = [line.split('|') for line in plan.stdout.splitlines() if line.count('|') == 2]
        if args.after_upgrade and pending:
            errors.append('The repeat transaction still proposes upgrades.')
    print(json.dumps(dict(versions=versions, holds=holds, transaction_size=len(pending),
                          desktop_updates=[p for p in pending if p[1] in versions],
                          database_check=database.returncode, problems=errors), indent=2))
    return int(bool(errors))


if __name__ == '__main__':
    sys.exit(main())
