// Early-userspace reader for the same signed support manifest as Android.
// The public key comes from the pinned build input, never from the SD card.
#include "support_manifest.h"
#include "support_request.h"
#include "boot_core.h"
#include "support_key.h"

#include <cerrno>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

namespace {
bool writeAll(const std::string& bytes) {
    size_t offset = 0;
    while (offset < bytes.size()) {
        const auto n = write(STDOUT_FILENO, bytes.data() + offset, bytes.size() - offset);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return false;
        offset += static_cast<size_t>(n);
    }
    return true;
}

bool readBounded(const char* path, size_t maximum, std::string* output) {
    const int fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return false;
    struct stat before{}, after{};
    int first = 0;
    if (fstat(fd, &before)) first = errno;
    else if (!S_ISREG(before.st_mode) || before.st_nlink != 1 || before.st_size <= 0 ||
             static_cast<uint64_t>(before.st_size) > maximum) first = EINVAL;
    std::string bytes;
    if (!first) {
        bytes.resize(static_cast<size_t>(before.st_size));
        size_t offset = 0;
        while (offset < bytes.size()) {
            const auto n = read(fd, bytes.data() + offset, bytes.size() - offset);
            if (n < 0 && errno == EINTR) continue;
            if (n <= 0) { first = n < 0 ? errno : EIO; break; }
            offset += static_cast<size_t>(n);
        }
        if (fstat(fd, &after)) { if (!first) first = errno; }
        else if (before.st_dev != after.st_dev || before.st_ino != after.st_ino ||
                 before.st_size != after.st_size || after.st_nlink != 1 ||
                 before.st_mtim.tv_sec != after.st_mtim.tv_sec ||
                 before.st_mtim.tv_nsec != after.st_mtim.tv_nsec ||
                 before.st_ctim.tv_sec != after.st_ctim.tv_sec ||
                 before.st_ctim.tv_nsec != after.st_ctim.tv_nsec) {
            if (!first) first = ESTALE;
        }
    }
    if (close(fd) != 0) {
        const int cleanup = errno;
        std::fprintf(stderr, "support-verify cleanup=close errno=%d\n", cleanup);
        if (!first) first = cleanup;
    }
    if (first) { errno = first; return false; }
    *output = std::move(bytes);
    return true;
}
}  // namespace

int main(int argc, char** argv) {
    if (argc == 2 && std::strcmp(argv[1], "kernel-id") == 0) {
        std::string notes;
        if (!readBounded("/sys/kernel/notes", 4096, &notes)) return 1;
        const std::vector<uint8_t> bytes(notes.begin(), notes.end());
        const auto id = archboot::kernelBuildId(bytes);
        return id.size() == 40 && writeAll(id + '\n') ? 0 : 1;
    }
    if (argc >= 2 && (std::strcmp(argv[1], "inspect-request") == 0 ||
                      std::strcmp(argv[1], "consume-request") == 0 ||
                      std::strcmp(argv[1], "cancel-request") == 0)) {
        const bool inspect = std::strcmp(argv[1], "inspect-request") == 0;
        if ((inspect && argc != 4) || (!inspect && argc != 5)) return 2;
        const int directory = open(argv[2], O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        if (directory < 0) return 1;
        archboot::SupportRequest request;
        bool exists = true;
        auto status = inspect ? archboot::readSupportRequest(directory, argv[3], &request, &exists) :
            archboot::retireSupportRequest(directory, argv[3], argv[4],
                std::strcmp(argv[1], "consume-request") == 0, &request);
        if (close(directory)) status.add("support-directory-close", errno);
        for (size_t i = 0; i < status.count; ++i)
            std::fprintf(stderr, "support-request phase=%s code=%lld\n",
                status.failures[i].operation, static_cast<long long>(status.failures[i].code));
        if (!status.ok()) return 1;
        if (!exists) return 3;
        const auto body = archboot::supportRequestDocument(request);
        return !body.empty() && writeAll(body) ? 0 : 1;
    }
    // manifest, signature, current Image, current ELF, current BTF, root UUID
    if (argc != 7) return 2;
    std::string document, signature;
    if (!readBounded(argv[1], archboot::kMaxSupportDocumentBytes, &document)) {
        std::fprintf(stderr, "support-verify phase=read-document errno=%d\n", errno);
        return 1;
    }
    if (!readBounded(argv[2], 16384, &signature)) {
        std::fprintf(stderr, "support-verify phase=read-signature errno=%d\n", errno);
        return 1;
    }
    const std::vector<uint8_t> publicKey(kSupportPublicKey,
        kSupportPublicKey + sizeof(kSupportPublicKey));
    const std::vector<uint8_t> proof(signature.begin(), signature.end());
    archboot::SupportManifest manifest;
    std::string error;
    if (!archboot::verifySupportManifest(document, proof, publicKey,
            argv[3], argv[4], argv[5], argv[6], archboot::kSupportReaderVersion, &manifest, &error)) {
        std::fprintf(stderr, "support-verify phase=manifest: %s\n", error.c_str());
        return 1;
    }
    // Emit the exact authenticated bytes held in memory. Do not reopen the
    // shared-SD pathname after validation or let consumers evaluate its text.
    return writeAll(document) ? 0 : 1;
}
