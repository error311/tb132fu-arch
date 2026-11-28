/* File-backed image transport primitives. The caller admits the removable
 * directory and image identity. No block-device, mount, reboot or reset API. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#ifndef RENAME_NOREPLACE
#define RENAME_NOREPLACE 1
#endif

static const char *phase = "arguments";

static int leaf(const char *name)
{
    size_t n = strlen(name);
    if (!n || n > 192 || !strcmp(name, ".") || !strcmp(name, "..")) return 0;
    for (size_t i = 0; i < n; ++i)
        if (!((name[i] >= 'a' && name[i] <= 'z') ||
              (name[i] >= 'A' && name[i] <= 'Z') ||
              (name[i] >= '0' && name[i] <= '9') ||
              name[i] == '.' || name[i] == '-' || name[i] == '_')) return 0;
    return 1;
}

static int number(const char *text, uint64_t *value)
{
    if (!*text || *text == '-') return -1;
    for (const char *p = text; *p; ++p) if (*p < '0' || *p > '9') return -1;
    errno = 0;
    char *end;
    unsigned long long n = strtoull(text, &end, 10);
    if (errno || *end) return -1;
    *value = n;
    return 0;
}

static int directory(const char *path)
{
    if (*path != '/' || strlen(path) >= 4096) { errno = EINVAL; return -1; }
    char copy[4096];
    strcpy(copy, path + 1);
    int fd = open("/", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (fd < 0) return -1;
    char *remaining = copy, *part;
    while ((part = strsep(&remaining, "/")) != NULL) {
        if (!leaf(part)) { close(fd); errno = EINVAL; return -1; }
        int next = openat(fd, part, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        int error = errno;
        close(fd);
        if (next < 0) { errno = error; return -1; }
        fd = next;
    }
    return fd;
}

static int regular(const struct stat *file, const struct stat *parent)
{
    return S_ISREG(file->st_mode) && file->st_nlink == 1 && file->st_dev == parent->st_dev;
}

static int same(const struct stat *a, const struct stat *b)
{
    return a->st_dev == b->st_dev && a->st_ino == b->st_ino && a->st_size == b->st_size;
}

static int receive(int dir, const char *name, uint64_t expected)
{
    struct stat parent, before, after, named;
    if (fstat(dir, &parent)) return -1;
    phase = "exclusive-create";
    int fd = openat(dir, name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) return -1;
    int result = -1, error = 0;
    uint64_t total = 0;
    unsigned char buffer[128 * 1024];
    phase = "identity";
    if (fstat(fd, &before) || !regular(&before, &parent)) { errno = EINVAL; goto out; }
    phase = "receive";
    for (;;) {
        ssize_t n = read(STDIN_FILENO, buffer, sizeof(buffer));
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) goto out;
        if (!n) break;
        if ((uint64_t)n > expected - total) { errno = EFBIG; goto out; }
        size_t written = 0;
        while (written < (size_t)n) {
            ssize_t count = write(fd, buffer + written, (size_t)n - written);
            if (count < 0 && errno == EINTR) continue;
            if (count <= 0) { if (!count) errno = EIO; goto out; }
            written += (size_t)count;
        }
        total += (uint64_t)n;
    }
    if (total != expected) { errno = EINVAL; goto out; }
    phase = "file-sync";
    if (fsync(fd)) goto out;
    phase = "readback-identity";
    if (fstat(fd, &after) || fstatat(dir, name, &named, AT_SYMLINK_NOFOLLOW) ||
        !regular(&after, &parent) || !same(&after, &named) ||
        before.st_dev != after.st_dev || before.st_ino != after.st_ino ||
        (uint64_t)after.st_size != expected) { errno = EINVAL; goto out; }
    phase = "directory-sync";
    if (fsync(dir)) goto out;
    printf("received bytes=%" PRIu64 " device=%ju inode=%ju\n", total,
           (uintmax_t)after.st_dev, (uintmax_t)after.st_ino);
    result = 0;
out:
    error = errno;
    if (close(fd) && !result) { result = -1; error = errno; phase = "close"; }
    errno = error;
    return result;
}

static int rename_image(int dir, const char *old, const char *new,
                         uint64_t device, uint64_t inode, uint64_t bytes)
{
    struct stat parent, before, after, named;
    if (fstat(dir, &parent)) return -1;
    phase = "rename-source";
    int fd = openat(dir, old, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return -1;
    int result = -1, error;
    if (fstat(fd, &before) || !regular(&before, &parent) ||
        (uint64_t)before.st_dev != device || (uint64_t)before.st_ino != inode ||
        (uint64_t)before.st_size != bytes) { errno = EINVAL; goto out; }
    phase = "rename-noreplace";
    if (syscall(SYS_renameat2, dir, old, dir, new, RENAME_NOREPLACE)) goto out;
    phase = "rename-readback";
    if (fstat(fd, &after) || fstatat(dir, new, &named, AT_SYMLINK_NOFOLLOW) ||
        !regular(&named, &parent) || !same(&after, &named) ||
        after.st_size != before.st_size) { errno = EINVAL; goto out; }
    phase = "rename-directory-sync";
    if (fsync(dir)) goto out;
    printf("renamed bytes=%ju device=%ju inode=%ju\n", (uintmax_t)after.st_size,
           (uintmax_t)after.st_dev, (uintmax_t)after.st_ino);
    result = 0;
out:
    error = errno;
    if (close(fd) && !result) { result = -1; error = errno; phase = "close"; }
    errno = error;
    return result;
}

int main(int argc, char **argv)
{
    if (argc == 2 && !strcmp(argv[1], "--version")) {
        puts("TB132FU_IMAGE_FILE_TX_V1");
        return 0;
    }
    uint64_t bytes, device, inode;
    if (argc < 5 || !leaf(argv[3])) return 2;
    int dir = directory(argv[2]);
    if (dir < 0) { perror("image directory"); return 1; }
    int result = -1;
    if (!strcmp(argv[1], "receive") && argc == 5 && !number(argv[4], &bytes) &&
        bytes > 0 && bytes <= 256ull * 1024 * 1024 * 1024) {
        result = receive(dir, argv[3], bytes);
    } else if (!strcmp(argv[1], "rename") && argc == 8 && leaf(argv[4]) &&
               !number(argv[5], &device) && !number(argv[6], &inode) && !number(argv[7], &bytes)) {
        result = rename_image(dir, argv[3], argv[4], device, inode, bytes);
    } else { close(dir); return 2; }
    int error = errno;
    if (close(dir) && !result) { result = -1; error = errno; phase = "directory-close"; }
    if (result) {
        fprintf(stderr, "image transaction first_error phase=%s errno=%d; preserve owned output\n", phase, error);
        return 1;
    }
    return 0;
}
