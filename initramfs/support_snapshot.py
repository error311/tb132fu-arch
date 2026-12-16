"""Prepare an Arch support update without writing the installation.

A read-only loop supplies the original to dm-snapshot. Its writable exception
store lives in the maintenance tmpfs. The only product exported to removable
storage is a list of changed blocks. Android must independently validate the
entire original and proposed result before applying it.
"""
import hashlib
import os
from pathlib import Path
import re
import stat
import struct

BLOCK = 4096
CHUNK = 65536
WINDOW = 1 << 20
CAPACITY = 768 << 20
MAGIC = b"PPD1ARCH"
TRAILER = struct.Struct("<8sQII")
DM = "/usr/bin/dmsetup"
LOOP = "/usr/bin/losetup"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def file_identity(path):
    s = path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and path.resolve() == path,
            "Invalid image name or backing")
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def source_anchor(path):
    # This is only an early selection check. Full disk and package verification
    # is mandatory in Android, independently of the removable-media report.
    identity = file_identity(path)
    require(identity[2] in (16 << 30, 32 << 30), "Unsupported installation size")
    h = hashlib.sha256()
    with path.open("rb", buffering=0) as fp:
        for offset in (0, identity[2] - WINDOW):
            page = os.pread(fp.fileno(), WINDOW, offset)
            require(len(page) == WINDOW, "Short selection read")
            h.update(page)
    require(file_identity(path) == identity, "Installation changed during selection")
    return h.hexdigest()


def exception_map(stream, size, used, metadata):
    """Read only the dense persistent v1 store produced in this transaction."""
    def read_chunk(n):
        stream.seek(n * CHUNK)
        b = stream.read(CHUNK)
        require(len(b) == CHUNK, "Short snapshot metadata")
        return b
    require(size in (16 << 30, 32 << 30) and stream.seek(0, 2) == CAPACITY and
            2 * CHUNK <= metadata < used < CAPACITY and not (used % CHUNK or metadata % CHUNK),
            "Invalid snapshot bounds")
    header = read_chunk(0)
    require(struct.unpack_from("<4I", header) == (0x70416e53, 1, 1, CHUNK // 512)
            and not any(header[16:]), "Invalid snapshot header")
    per = CHUNK // 16
    count = (used - metadata) // CHUNK
    areas = count // per + 1
    require(metadata == (1 + areas) * CHUNK, "Inconsistent snapshot area count")
    slots = set(range(1, used // CHUNK))
    seen = {}
    for area in range(areas):
        location = 1 + area * (per + 1)
        require(location in slots, "Overlapping metadata")
        slots.remove(location)
        page = read_chunk(location)
        length = min(per, count - len(seen)) * 16
        require(not any(page[length:]), "Unexpected entries after end")
        for original, replacement in struct.iter_unpack("<QQ", page[:length]):
            require(original < size // CHUNK and original not in seen and replacement in slots,
                    "Invalid or repeated snapshot chunk")
            slots.remove(replacement)
            seen[original] = replacement
    require(len(seen) == count and not slots, "Incomplete exception map")
    return seen


def export_changes(original, cow, folder, usage, display):
    """One sequential source pass. Never re-open the installation for writes."""
    identity = file_identity(original)
    size = identity[2]
    require(file_identity(cow)[2] == CAPACITY, "Unexpected snapshot size")
    temporary = folder / "changes.tmp"
    final = folder / "changes.bin"
    require(not os.path.lexists(final), "Existing change file")
    blocks = []
    old = hashlib.sha256()
    new = hashlib.sha256()
    bundle = hashlib.sha256()
    with cow.open("rb", buffering=0) as changes, original.open("rb", buffering=0) as source:
        mapping = exception_map(changes, size, *usage)
        with temporary.open("xb", buffering=WINDOW) as target:
            for offset in range(0, size, WINDOW):
                data = source.read(WINDOW)
                require(len(data) == WINDOW, "Truncated original")
                old.update(data)
                altered = None
                for pos in range(0, WINDOW, CHUNK):
                    at = mapping.pop((offset + pos) // CHUNK, None)
                    if at is None:
                        continue
                    updated = os.pread(changes.fileno(), CHUNK, at * CHUNK)
                    require(len(updated) == CHUNK, "Truncated snapshot")
                    if updated == data[pos:pos + CHUNK]:
                        continue
                    if altered is None:
                        altered = bytearray(data)
                    altered[pos:pos + CHUNK] = updated
                    for i in range(0, CHUNK, BLOCK):
                        part = updated[i:i + BLOCK]
                        if part != data[pos + i:pos + i + BLOCK]:
                            blocks.append((offset + pos + i) // BLOCK)
                            bundle.update(part)
                            require(target.write(part) == BLOCK, "Short change write")
                new.update(data if altered is None else altered)
                display.progress("Checking your Arch installation", offset + WINDOW, size)
            require(not mapping and not source.read(1) and 0 < len(blocks) <= CAPACITY // BLOCK,
                    "Unaccounted image blocks")
            index = struct.pack("<%dI" % len(blocks), *blocks)
            trailer = TRAILER.pack(MAGIC, size, BLOCK, len(blocks))
            for record in (index, trailer):
                bundle.update(record)
                require(target.write(record) == len(record), "Short change index write")
            target.flush()
            os.fsync(target.fileno())
    require(file_identity(original) == identity and old.digest() != new.digest(),
            "Installation changed while preparing update")
    length = len(blocks) * (BLOCK + 4) + TRAILER.size
    require(file_identity(temporary)[2] == length, "Incorrect change file size")
    with temporary.open("rb") as f:
        require(hashlib.file_digest(f, "sha256").digest() == bundle.digest(),
                "Change file readback failed")
    require(not os.path.lexists(final), "Unexpected change publication")
    os.rename(temporary, final)
    fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return {"original_sha256": old.hexdigest(), "stage_sha256": new.hexdigest(),
            "changes_sha256": bundle.hexdigest(), "changes_bytes": length,
            "changed_blocks": len(blocks), "image_bytes": size}


class Snapshot:
    """One unique mapping, two owned loops, no writable origin and no merge."""
    def __init__(self, area, original, operation, command):
        require(re.fullmatch("[0-9a-f]{32}", operation), "Invalid operation")
        self.name = "pp-arch-" + operation
        self.origin = original
        self.identity = file_identity(original)
        self.cow = area / "support.cow"
        self.command = command
        self.loops = {}
        self.attempted = False
        self.device = None
        self.usage = None

    def mappings(self):
        return [p for p in Path("/sys/block").glob("dm-*") if
                (p / "dm/name").read_text().strip() == self.name]

    def attached(self, path):
        report = self.command([LOOP, "--associated", str(path)])
        rows = [row.split(":", 1)[0] for row in report.stdout.decode().splitlines() if row.strip()]
        require(len(rows) <= 1 and all(re.fullmatch(r"/dev/loop[0-9]+", p) for p in rows),
                "Ambiguous loop attachment")
        return rows

    def attach_loop(self, path, readonly):
        require(not self.attached(path), "Backing already attached")
        self.loops[path] = None
        args = [LOOP, "--find", "--show"] + (["--read-only"] if readonly else [])
        q = self.command(args + [str(path)])
        loop = q.stdout.decode().strip()
        require(self.attached(path) == [loop], "Unexpected attachment")
        self.loops[path] = loop
        node = Path("/sys/class/block") / Path(loop).name
        require(stat.S_ISBLK(os.stat(loop).st_mode) and
                (node / "ro").read_text().strip() == ("1" if readonly else "0") and
                int((node / "size").read_text()) * 512 == path.stat().st_size,
                "Wrong loop mode or length")
        return loop

    def create(self):
        size = self.identity[2]
        require(size in (16 << 30, 32 << 30) and not self.mappings(), "Invalid snapshot selection")
        require(self.command(["/usr/bin/findmnt", "-no", "FSTYPE", "-T", str(self.cow.parent)]).stdout.strip()
                == b"tmpfs", "Snapshot scratch must be in RAM")
        space = os.statvfs(self.cow.parent)
        require(space.f_bavail * space.f_frsize >= CAPACITY + (128 << 20), "Insufficient scratch space")
        with self.cow.open("xb") as f:
            f.truncate(CAPACITY)
        readonly = self.attach_loop(self.origin, True)
        scratch = self.attach_loop(self.cow, False)
        table = f"0 {size // 512} snapshot {readonly} {scratch} P {CHUNK // 512}"
        self.attempted = True
        self.command([DM, "create", self.name, "--noudevsync", "--noudevrules", "--table", table])
        nodes = self.mappings()
        require(len(nodes) == 1, "Snapshot not found")
        self.device = Path("/dev") / nodes[0].name
        require(stat.S_ISBLK(self.device.stat().st_mode) and
                int((nodes[0] / "size").read_text()) * 512 == size, "Incorrect snapshot size")
        self.status()
        return str(self.device)

    def status(self):
        status = self.command([DM, "status", self.name]).stdout.decode().strip()
        row = re.fullmatch(r"0 ([0-9]+) snapshot ([0-9]+)/([0-9]+) ([0-9]+)", status)
        require(row and int(row[1]) * 512 == self.identity[2] and
                int(row[3]) * 512 == CAPACITY and int(row[2]) < int(row[3]),
                "Snapshot storage exhausted or invalid")
        return int(row[2]) * 512, int(row[4]) * 512

    def close(self, completed=False):
        # The caller has retired the guest namespace and filesystem. A failed
        # status check must not strand an otherwise removable mapping.
        problem = None
        if self.attempted:
            if completed:
                try:
                    self.usage = self.status()
                except BaseException as exc:
                    problem = exc
            if self.mappings():
                self.command([DM, "remove", "--noudevsync", "--noudevrules", self.name])
            require(not self.mappings(), "Snapshot still attached")
            self.attempted = False
        for path in reversed(list(self.loops)):
            attached = self.attached(path)
            if attached:
                require(self.loops[path] in (None, attached[0]), "Loop identity changed")
                self.command([LOOP, "--detach", attached[0]])
                require(not self.attached(path), "Snapshot loop still attached")
            del self.loops[path]
        self.device = None
        if problem:
            self.usage = None
            self.status_error = problem

    def export(self, folder, display):
        if getattr(self, "status_error", None):
            raise self.status_error
        require(not self.attempted and not self.loops and self.usage and
                file_identity(self.origin) == self.identity, "Snapshot ownership incomplete")
        return export_changes(self.origin, self.cow, folder, self.usage, display)
