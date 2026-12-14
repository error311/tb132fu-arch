#!/usr/bin/python3
"""Read-only GNOME package preflight. Use after staging current sync DBs in a disposable Arch root."""
import argparse
import json
import os
from pathlib import Path
import re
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


def upstream_versions(versions):
    """Query extra explicitly so a higher priority local repo cannot hide a new build."""
    stock = execute('pacman', '-Si', *('extra/' + name for name in FEATURES))
    found = {}
    for block in stock.stdout.strip().split('\n\n'):
        fields = dict(re.findall(r'^(Name|Version|Repository) +: (\S+)', block, re.M))
        if fields.get('Repository') == 'extra' and fields.get('Name') in FEATURES:
            found[fields['Name']] = fields.get('Version')
    if stock.returncode or found.keys() != FEATURES.keys() or not all(found.values()):
        raise RuntimeError('Could not verify all four upstream versions in extra')
    ahead = {}
    for key, available in found.items():
        if key not in versions:
            continue
        cmp = execute('vercmp', available, versions[key])
        if cmp.returncode or cmp.stdout.strip() not in ('-1', '0', '1'):
            raise RuntimeError('Could not compare ' + key)
        if int(cmp.stdout) > 0:
            ahead[key] = available
    return found, ahead


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--after-upgrade', action='store_true',
                        help='also reject an incomplete upgrade or unapplied package changes')
    parser.add_argument('--require-current', action='store_true',
                        help='report failure if an upstream desktop component is newer')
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
    upstream, ahead = {}, {}
    try:
        upstream, ahead = upstream_versions(versions)
    except RuntimeError as err:
        errors.append(str(err))
    if args.require_current and ahead:
        errors.append('Review tablet patches for newer upstream packages: ' + ', '.join(sorted(ahead)))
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
    print(json.dumps(dict(versions=versions, upstream=upstream, upstream_ahead=ahead,
                          holds=holds, transaction_size=len(pending) if not plan.returncode else None,
                          desktop_updates=[p for p in pending if p[1] in versions],
                          database_check=database.returncode, problems=errors), indent=2))
    return int(bool(errors))


if __name__ == '__main__':
    sys.exit(main())
