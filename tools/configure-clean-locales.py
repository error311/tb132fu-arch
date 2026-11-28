#!/usr/bin/python3
"""Generate actual UTF-8 language locales for a fresh Arch GNOME image."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

assert os.geteuid() == 0
assert 'ID=archarm' in Path('/etc/os-release').read_text()
assert Path('/etc/tb132fu/install-profile').read_text().strip() == 'TB132FU_CLEAN_FIRST_USER_V1'
assert not [line for line in Path('/etc/passwd').read_text().splitlines()
            if line and 1000 <= int(line.split(':')[2]) < 60000]

supported = []
for line in Path('/usr/share/i18n/SUPPORTED').read_text().splitlines():
    words = line.split()
    if len(words) == 2 and words[1] == 'UTF-8':
        assert re.fullmatch(r'[A-Za-z0-9_.@-]+', words[0])
        supported.append(words[0])
assert supported and len(set(supported)) == len(supported) and 'en_US.UTF-8' in supported

def normalized(name):
    return name.lower().replace('.utf-8', '.utf8')

def available():
    q = subprocess.run(['locale', '-a'], capture_output=True, text=True, check=True)
    return {normalized(line.strip()) for line in q.stdout.splitlines() if line.strip()}

def atomic(path, data):
    temporary = path.with_name(path.name + '.tb132fu-new')
    assert not temporary.exists()
    with temporary.open('x') as output:
        os.fchmod(output.fileno(), 0o644)
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
    temporary.replace(path)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

generation = ''.join(name + ' UTF-8\n' for name in supported)
path = Path('/etc/locale.gen')
if path.read_text() != generation:
    atomic(path, generation)
expected = {normalized(name) for name in supported}
before = available()
if not expected.issubset(before):
    # The distro script can return success even if one localedef failed.
    subprocess.run(['locale-gen'], check=True)
after = available()
missing = sorted(expected - after)
assert not missing, ('Locale generation incomplete', missing)
conf = Path('/etc/locale.conf')
if conf.read_text() != 'LANG=en_US.UTF-8\n':
    atomic(conf, 'LANG=en_US.UTF-8\n')
archive = Path('/usr/lib/locale/locale-archive')
assert archive.is_file() and archive.stat().st_size > 0
result = dict(version=1, generated_UTF8_locales=len(expected), available_locales=len(after),
              default='en_US.UTF-8', glibc_supported_sha256=hashlib.sha256(
                  Path('/usr/share/i18n/SUPPORTED').read_bytes()).hexdigest(),
              human_accounts_created=False)
metadata = Path('/usr/share/purepixel/locale-profile.json')
metadata.parent.mkdir(parents=True, exist_ok=True)
atomic(metadata, json.dumps(result, indent=2) + '\n')
print(json.dumps(result), flush=True)
