// SPDX-License-Identifier: GPL-3.0-only
// Spider-Man asset preparation for Xbox: rebuilds the reference overlay archives and runtime TOC
// from the player's own Steam install, verifying every input and output against the reference
// recipes. A C++ port of BBCPrince/UWP-Spider-Launcher asset-preparation (AssetBatch.cs,
// AssetGenerator.cs, AssetIndex.cs, ModelLod.cs, ResampledTexture.cs) at
// 1865c248825f617b24ee75b258f10e634338ff0b. See LICENSE.txt.
//
//   SpiderAssetPrepare.exe SOURCE RECIPES OUTPUT
//
// SOURCE is the install's asset_archive directory, RECIPES the reference recipes directory and
// OUTPUT a directory this tool owns. It reads only SOURCE and RECIPES. Complete outputs are
// verified and reused; a finished run writes OUTPUT\ready.tsv, and a later run that finds every
// listed file unchanged exits at once. Progress and the first failure go to OUTPUT\prepare.log.
// Exit codes: 0 ready, 2 usage, 3 source is not the supported build, 4 not enough free space,
// 5 generation or verification failed, 6 output error.
#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <unordered_set>
#include <vector>

#include "lz4.h"
#define MINIZ_NO_ZLIB_COMPATIBLE_NAMES
#include "miniz.h"
#include "sha256.h"

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
typedef std::wstring Path;
#define P(text) L##text
#else
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>
#include <cstdlib>
typedef std::string Path;
#define P(text) text
#endif

extern "C" int ConvertPixels(unsigned mode, const unsigned char *input, unsigned inputBytes, unsigned width,
    unsigned height, unsigned slices, unsigned format, unsigned char *output, unsigned outputBytes) noexcept;

namespace {

typedef std::vector<uint8_t> Bytes;
const int64_t MaxAsset = 64LL * 1024 * 1024;

struct Failure : std::runtime_error {
    int code;
    Failure(int value, const std::string &message) : std::runtime_error(message), code(value) {}
};

void Require(bool value, const std::string &message, int code = 5) {
    if (!value) throw Failure(code, message);
}

uint32_t U32(const uint8_t *b, size_t o) { uint32_t v; memcpy(&v, b + o, 4); return v; }
uint16_t U16(const uint8_t *b, size_t o) { uint16_t v; memcpy(&v, b + o, 2); return v; }
uint64_t U64(const uint8_t *b, size_t o) { uint64_t v; memcpy(&v, b + o, 8); return v; }
uint32_t U32(const Bytes &b, size_t o) { Require(o + 4 <= b.size(), "Read past asset"); return U32(b.data(), o); }
uint16_t U16(const Bytes &b, size_t o) { Require(o + 2 <= b.size(), "Read past asset"); return U16(b.data(), o); }
void Put32(Bytes &b, size_t o, uint32_t v) { Require(o + 4 <= b.size(), "Write past asset"); memcpy(&b[o], &v, 4); }
void Put16(Bytes &b, size_t o, int v) {
    Require(v >= 0 && v <= 65535 && o + 2 <= b.size(), "Dimension overflow");
    const uint16_t value = (uint16_t)v;
    memcpy(&b[o], &value, 2);
}
int N(const Bytes &b, size_t o) {
    const uint32_t v = U32(b, o);
    Require(v <= 0x7fffffffu, "Integer overflow");
    return (int)v;
}

std::string Hex(const uint8_t digest[32]) {
    static const char digits[] = "0123456789abcdef";
    std::string text(64, '0');
    for (int i = 0; i < 32; ++i) {
        text[i * 2] = digits[digest[i] >> 4];
        text[i * 2 + 1] = digits[digest[i] & 15];
    }
    return text;
}

std::string Hash(const uint8_t *data, size_t size) {
    Sha256 hash;
    hash.Update(data, size);
    uint8_t digest[32];
    hash.Final(digest);
    return Hex(digest);
}
std::string Hash(const Bytes &data) { return Hash(data.data(), data.size()); }

bool IsHash(const std::string &s) {
    return s.size() == 64 && std::all_of(s.begin(), s.end(), [](char c) { return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'); });
}

std::vector<std::string> Split(const std::string &line) {
    std::vector<std::string> fields;
    size_t start = 0;
    for (;;) {
        const size_t tab = line.find('\t', start);
        fields.push_back(line.substr(start, tab == std::string::npos ? std::string::npos : tab - start));
        if (tab == std::string::npos) return fields;
        start = tab + 1;
    }
}

int64_t Integer(const std::string &text) {
    Require(!text.empty() && text.size() <= 18 && std::all_of(text.begin(), text.end(), [](char c) { return c >= '0' && c <= '9'; }),
        "Invalid recipe number");
    return std::stoll(text);
}

// Recipe archive names come from the packaged reference recipes; keep them plain base names.
std::string SourceName(const std::string &name) {
    Require(!name.empty() && name.size() <= 64 && name != "." && name != ".." &&
        std::all_of(name.begin(), name.end(), [](char c) {
            return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '.' || c == '-';
        }), "Unsafe source archive name");
    return name;
}

Path Widen(const std::string &text) { return Path(text.begin(), text.end()); }
#ifdef _WIN32
Path Join(const Path &directory, const std::string &name) { return directory + L"\\" + Widen(name); }
#else
Path Join(const Path &directory, const std::string &name) { return directory + "/" + Widen(name); }
#endif

class File {
public:
    File(const Path &path, bool write) {
#ifdef _WIN32
        handle = CreateFile2(path.c_str(), write ? GENERIC_READ | GENERIC_WRITE : GENERIC_READ,
            write ? 0 : FILE_SHARE_READ, write ? CREATE_NEW : OPEN_EXISTING, nullptr);
        Require(handle != INVALID_HANDLE_VALUE, "Cannot open file (" + std::to_string(GetLastError()) + ")", write ? 6 : 5);
#else
        fd = open(path.c_str(), write ? O_RDWR | O_CREAT | O_EXCL : O_RDONLY, 0644);
        Require(fd >= 0, "Cannot open " + path, write ? 6 : 5);
#endif
    }
    ~File() {
#ifdef _WIN32
        if (handle != INVALID_HANDLE_VALUE) CloseHandle(handle);
#else
        if (fd >= 0) close(fd);
#endif
    }
    File(const File &) = delete;
    File &operator=(const File &) = delete;
    int64_t Size() const {
#ifdef _WIN32
        LARGE_INTEGER size;
        Require(GetFileSizeEx(handle, &size) != 0, "Cannot size file");
        return size.QuadPart;
#else
        struct stat info;
        Require(fstat(fd, &info) == 0, "Cannot size file");
        return info.st_size;
#endif
    }
    void ReadAt(int64_t offset, uint8_t *data, size_t size) const {
        while (size) {
            const DWORD_ chunk = (DWORD_)std::min<size_t>(size, 1u << 30);
#ifdef _WIN32
            OVERLAPPED at{};
            at.Offset = (DWORD)offset;
            at.OffsetHigh = (DWORD)(offset >> 32);
            DWORD done = 0;
            Require(ReadFile(handle, data, chunk, &done, &at) && done == chunk, "Short archive read");
#else
            const ssize_t done = pread(fd, data, chunk, offset);
            Require(done == (ssize_t)chunk, "Short archive read");
#endif
            data += chunk;
            offset += chunk;
            size -= chunk;
        }
    }
    void WriteAt(int64_t offset, const uint8_t *data, size_t size) {
        while (size) {
            const DWORD_ chunk = (DWORD_)std::min<size_t>(size, 1u << 30);
#ifdef _WIN32
            OVERLAPPED at{};
            at.Offset = (DWORD)offset;
            at.OffsetHigh = (DWORD)(offset >> 32);
            DWORD done = 0;
            Require(WriteFile(handle, data, chunk, &done, &at) && done == chunk, "Cannot write output", 6);
#else
            Require(pwrite(fd, data, chunk, offset) == (ssize_t)chunk, "Cannot write output", 6);
#endif
            data += chunk;
            offset += chunk;
            size -= chunk;
        }
    }
    void Flush() {
#ifdef _WIN32
        Require(FlushFileBuffers(handle) != 0, "Cannot flush output", 6);
#else
        Require(fsync(fd) == 0, "Cannot flush output", 6);
#endif
    }

private:
#ifdef _WIN32
    typedef DWORD DWORD_;
    HANDLE handle = INVALID_HANDLE_VALUE;
#else
    typedef size_t DWORD_;
    int fd = -1;
#endif
};

bool Exists(const Path &path) {
#ifdef _WIN32
    WIN32_FILE_ATTRIBUTE_DATA data;
    return GetFileAttributesExW(path.c_str(), GetFileExInfoStandard, &data) != 0;
#else
    struct stat info;
    return stat(path.c_str(), &info) == 0;
#endif
}

void Remove(const Path &path) {
#ifdef _WIN32
    if (!DeleteFileW(path.c_str())) Require(GetLastError() == ERROR_FILE_NOT_FOUND, "Cannot remove stale output", 6);
#else
    if (unlink(path.c_str()) != 0) Require(!Exists(path), "Cannot remove stale output", 6);
#endif
}

void Rename(const Path &from, const Path &to) {
#ifdef _WIN32
    Require(MoveFileExW(from.c_str(), to.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH) != 0, "Cannot finish output", 6);
#else
    Require(rename(from.c_str(), to.c_str()) == 0, "Cannot finish output", 6);
#endif
}

void MakeDirectory(const Path &path) {
#ifdef _WIN32
    if (!CreateDirectoryW(path.c_str(), nullptr)) Require(GetLastError() == ERROR_ALREADY_EXISTS, "Cannot create output directory", 6);
#else
    if (mkdir(path.c_str(), 0755) != 0) Require(Exists(path), "Cannot create output directory", 6);
#endif
}

int64_t FreeSpace(const Path &path) {
#ifdef _WIN32
    ULARGE_INTEGER available;
    Require(GetDiskFreeSpaceExW(path.c_str(), &available, nullptr, nullptr) != 0, "Cannot read free space", 6);
    return (int64_t)available.QuadPart;
#else
    struct statvfs info;
    Require(statvfs(path.c_str(), &info) == 0, "Cannot read free space", 6);
    return (int64_t)info.f_bavail * (int64_t)info.f_frsize;
#endif
}

// Size and last-write time identify a verified file in ready.tsv.
std::string Stamp(const Path &path) {
#ifdef _WIN32
    WIN32_FILE_ATTRIBUTE_DATA data;
    if (!GetFileAttributesExW(path.c_str(), GetFileExInfoStandard, &data)) return std::string();
    const uint64_t size = ((uint64_t)data.nFileSizeHigh << 32) | data.nFileSizeLow;
    const uint64_t time = ((uint64_t)data.ftLastWriteTime.dwHighDateTime << 32) | data.ftLastWriteTime.dwLowDateTime;
#else
    struct stat info;
    if (stat(path.c_str(), &info) != 0) return std::string();
    const uint64_t size = (uint64_t)info.st_size;
#ifdef __APPLE__
    const uint64_t time = (uint64_t)info.st_mtimespec.tv_sec * 1000000000ull + (uint64_t)info.st_mtimespec.tv_nsec;
#else
    const uint64_t time = (uint64_t)info.st_mtim.tv_sec * 1000000000ull + (uint64_t)info.st_mtim.tv_nsec;
#endif
#endif
    return std::to_string(size) + "\t" + std::to_string(time);
}

Bytes ReadAll(const Path &path, int64_t limit) {
    File file(path, false);
    const int64_t size = file.Size();
    Require(size >= 0 && size <= limit, "Unexpected file size");
    Bytes data((size_t)size);
    if (size) file.ReadAt(0, data.data(), data.size());
    return data;
}

std::vector<std::string> Lines(const Path &path, int64_t limit) {
    const Bytes data = ReadAll(path, limit);
    std::vector<std::string> lines;
    std::string current;
    for (uint8_t c : data) {
        if (c == '\n') {
            if (!current.empty() && current.back() == '\r') current.pop_back();
            lines.push_back(current);
            current.clear();
        } else {
            Require((c >= 0x20 && c < 0x7f) || c == '\t' || c == '\r', "Recipe is not ASCII text");
            current.push_back((char)c);
        }
    }
    if (!current.empty()) lines.push_back(current);
    return lines;
}

class Log {
public:
    void Open(const Path &path) {
#ifdef _WIN32
        file = _wfopen(path.c_str(), L"ab");
#else
        file = fopen(path.c_str(), "ab");
#endif
    }
    ~Log() { if (file) fclose(file); }
    void Line(const std::string &text) {
        fprintf(stderr, "%s\n", text.c_str());
        if (file) {
            fprintf(file, "%s\n", text.c_str());
            fflush(file);
        }
    }

private:
    FILE *file = nullptr;
};

Log journal;

// One cached block at most 4 MiB; bounds are checked before allocating or decompressing.
class DsarReader {
public:
    explicit DsarReader(const Path &path) : file(path, false) {
        uint8_t h[32];
        const int64_t length = file.Size();
        Require(length >= 32, "Short DSAR header");
        file.ReadAt(0, h, 32);
        Require(U32(h, 0) == 0x52415344 && U32(h, 4) == 0x10003, "Unsupported DSAR header");
        const uint32_t n = U32(h, 8), end = U32(h, 12);
        const uint64_t size = U64(h, 16);
        Require(n > 0 && n <= 1000000 && end >= 32ull + 32ull * n && end <= (uint64_t)length && size <= INT64_MAX, "Invalid DSAR table");
        total = (int64_t)size;
        Bytes table(32ull * n);
        file.ReadAt(32, table.data(), table.size());
        int64_t expected = 0;
        blocks.resize(n);
        for (uint32_t i = 0; i < n; ++i) {
            const uint8_t *row = table.data() + 32ull * i;
            const uint64_t start = U64(row, 0), offset = U64(row, 8);
            const uint32_t raw = U32(row, 16), packed = U32(row, 20);
            Require(start == (uint64_t)expected && raw > 0 && raw <= 4u * 1024 * 1024 && packed > 0 && packed <= 8u * 1024 * 1024 && row[24] == 3,
                "Invalid DSAR block");
            Require(offset >= end && offset <= (uint64_t)length && packed <= (uint64_t)length - offset, "DSAR data exceeds file");
            blocks[i] = Block{expected, (int64_t)offset, (int)raw, (int)packed};
            expected += raw;
        }
        Require(expected == total, "DSAR length mismatch");
    }
    int64_t Length() const { return total; }
    Bytes Read(int64_t offset, int64_t length) {
        Require(offset >= 0 && length >= 0 && length <= MaxAsset && offset <= total && length <= total - offset, "Asset range exceeds archive");
        Bytes result((size_t)length);
        int64_t done = 0;
        while (done < length) {
            size_t lo = 0, hi = blocks.size() - 1;
            while (lo < hi) {
                const size_t mid = lo + (hi - lo + 1) / 2;
                if (blocks[mid].start <= offset) lo = mid; else hi = mid - 1;
            }
            const Block &b = blocks[lo];
            if (cached != (int64_t)lo) {
                Bytes packed((size_t)b.packed);
                file.ReadAt(b.offset, packed.data(), packed.size());
                cache.resize((size_t)b.raw);
                Require(LZ4_decompress_safe((const char *)packed.data(), (char *)cache.data(), b.packed, b.raw) == b.raw, "Invalid LZ4 payload");
                cached = (int64_t)lo;
            }
            const int64_t within = offset - b.start;
            const int64_t take = std::min<int64_t>(length - done, b.raw - within);
            Require(take > 0, "Invalid archive range");
            memcpy(result.data() + done, cache.data() + within, (size_t)take);
            offset += take;
            done += take;
        }
        return result;
    }

private:
    struct Block { int64_t start, offset; int raw, packed; };
    File file;
    std::vector<Block> blocks;
    int64_t total = 0, cached = -1;
    Bytes cache;
};

class DsarWriter {
public:
    DsarWriter(const Path &path, int64_t length) : file(path, true), total(length) {
        Require(length > 0 && length < 0xffffffffll, "Unsupported output size");
        count = (int)((length + BlockSize - 1) / BlockSize);
        end = 32 + 32ll * count;
        uint8_t h[32] = {};
        const uint32_t fields[] = {0x52415344u, 0x10003u, (uint32_t)count, (uint32_t)end};
        memcpy(h, fields, 16);
        memcpy(h + 16, &total, 8);
        file.WriteAt(0, h, 32);
        table.resize(32ull * count);
        pending.resize(BlockSize);
        packed.resize((size_t)LZ4_compressBound(BlockSize));
    }
    int64_t Position() const { return position; }
    void Write(const uint8_t *data, size_t size) {
        Require(!completed && position + (int64_t)size <= total, "Output exceeds planned size");
        while (size) {
            const size_t n = std::min<size_t>(BlockSize - used, size);
            memcpy(pending.data() + used, data, n);
            data += n;
            size -= n;
            used += (int)n;
            position += n;
            if (used == BlockSize) FlushBlock();
        }
    }
    void Pad(int64_t to) {
        Require(to >= position, "Recipe offsets go backwards");
        static const uint8_t zero[16] = {};
        while (position < to) Write(zero, (size_t)std::min<int64_t>(16, to - position));
    }
    void Complete() {
        Require(position == total && !completed, "Incomplete archive");
        if (used) FlushBlock();
        Require(done == count, "Incomplete block table");
        file.WriteAt(32, table.data(), table.size());
        file.Flush();
        completed = true;
    }

private:
    static const int BlockSize = 262144;
    void FlushBlock() {
        const int n = LZ4_compress_default((const char *)pending.data(), (char *)packed.data(), used, (int)packed.size());
        Require(n > 0, "LZ4 encoder failed");
        file.WriteAt(end, packed.data(), (size_t)n);
        uint8_t *row = table.data() + 32ull * done;
        const uint64_t start = (uint64_t)done * BlockSize, offset = (uint64_t)end;
        memcpy(row, &start, 8);
        memcpy(row + 8, &offset, 8);
        memcpy(row + 16, &used, 4);
        memcpy(row + 20, &n, 4);
        row[24] = 3;
        end += n;
        ++done;
        used = 0;
    }
    File file;
    int64_t total, position = 0, end = 0;
    int count = 0, used = 0, done = 0;
    bool completed = false;
    Bytes table, pending, packed;
};

int BlockBytes(int f) {
    switch (f) {
    case 71: case 72: case 80: return 8;
    case 77: case 78: case 83: case 95: case 98: case 99: return 16;
    default: throw Failure(5, "Unsupported texture format");
    }
}
bool Pow2(int n) { return n > 0 && (n & (n - 1)) == 0; }
int Level(int w, int h, int bytes) {
    const int64_t value = (int64_t)std::max(1, (w + 3) / 4) * std::max(1, (h + 3) / 4) * bytes;
    Require(value <= 0x7fffffff, "Integer overflow");
    return (int)value;
}

Bytes Mip256(const Bytes &source) {
    Require(source.size() >= 128 && U32(source, 0) == 0x5c4580b9 && U32(source, 36) == 0x44415431, "Unsupported texture layout");
    Require(U32(source, 44) == 92 && U16(source, 48) == 1 && U32(source, 52) == 0x4ede3593 && U32(source, 56) == 48 && U32(source, 60) == 44,
        "Unsupported texture header");
    const int sd = N(source, 84), hd = N(source, 88);
    const int w = U16(source, 96), h = U16(source, 98), mips = source[114], hdmips = source[116], fmt = U16(source, 104);
    Require(U16(source, 100) == 1 && Pow2(w) && Pow2(h) && mips >= 2 && mips <= 16 && (int64_t)source.size() == 128ll + sd,
        "Unsupported texture dimensions");
    Require((int)U32(source, 8) == sd && (int)U32(source, 20) == sd, "Texture length fields differ");
    const int bytes = BlockBytes(fmt);
    int64_t sum = 0;
    int cut = 0, drop = 0;
    for (int i = 0; i < mips; ++i) {
        const int lw = std::max(1, w >> i), lh = std::max(1, h >> i), n = Level(lw, lh, bytes);
        sum += n;
        if (std::max(lw, lh) > 256) { cut += n; ++drop; }
    }
    Require(sum == sd && drop < mips, "Invalid mip chain");
    const int nw = std::max(1, w >> drop), nh = std::max(1, h >> drop);
    if (drop == 0) {
        Require(hdmips > 0 && hdmips <= 16 && hd > 0, "Small texture has no HD chain to close");
        const int hw = U16(source, 92), hh = U16(source, 94);
        Require(std::max(1, hw >> hdmips) == w && std::max(1, hh >> hdmips) == h, "HD dimensions mismatch");
        int64_t hs = 0;
        for (int i = 0; i < hdmips; ++i) hs += Level(std::max(1, hw >> i), std::max(1, hh >> i), bytes);
        Require(hs == hd, "HD byte count mismatch");
    }
    Bytes result(128 + (size_t)(sd - cut));
    memcpy(result.data(), source.data(), 128);
    memcpy(result.data() + 128, source.data() + 128 + cut, (size_t)(sd - cut));
    Put32(result, 8, sd - cut);
    Put32(result, 20, sd - cut);
    Put32(result, 84, sd - cut);
    Put32(result, 88, 0);
    Put16(result, 92, nw);
    Put16(result, 94, nh);
    Put16(result, 96, nw);
    Put16(result, 98, nh);
    result[114] = (uint8_t)(mips - drop);
    result[116] = 0;
    return result;
}

Bytes RestoreTexture(const Bytes &source, const Bytes *hd, int maximum) {
    Require(maximum >= 128 && maximum <= 4096 && Pow2(maximum), "Unsupported maximum dimension");
    Require(source.size() >= 128 && U32(source, 0) == 0x5c4580b9 && U32(source, 36) == 0x44415431 && U32(source, 44) == 92,
        "Unsupported texture layout");
    Require(U16(source, 48) == 1 && U32(source, 52) == 0x4ede3593 && U32(source, 56) == 48 && U32(source, 60) == 44 && U16(source, 100) == 1,
        "Unsupported texture header");
    const int sd = N(source, 84), sw = U16(source, 96), sh = U16(source, 98), sm = source[114], b = BlockBytes(U16(source, 104));
    Require(Pow2(sw) && Pow2(sh) && sm >= 1 && sm <= 16 && (int64_t)source.size() == 128ll + sd && (int)U32(source, 8) == sd &&
        (int)U32(source, 20) == sd, "Bad source dimensions");
    int64_t ss = 0;
    for (int i = 0; i < sm; ++i) ss += Level(std::max(1, sw >> i), std::max(1, sh >> i), b);
    Require(ss == sd, "Invalid base mip chain");
    int w = sw, h = sh, mips = sm, hdLength = 0;
    if (hd) {
        const int hm = source[116];
        w = U16(source, 92);
        h = U16(source, 94);
        hdLength = (int)hd->size();
        Require(hm > 0 && hm <= 16 && w > 0 && h > 0 && (int)U32(source, 88) == hdLength && std::max(1, w >> hm) == sw &&
            std::max(1, h >> hm) == sh, "Invalid HD chain");
        int64_t hs = 0;
        for (int i = 0; i < hm; ++i) hs += Level(std::max(1, w >> i), std::max(1, h >> i), b);
        Require(hs == hdLength, "Invalid HD length");
        mips += hm;
    }
    int skip = 0, cut = 0;
    while (std::max(std::max(1, w >> skip), std::max(1, h >> skip)) > maximum) {
        Require(skip < mips, "No requested mip");
        cut += Level(std::max(1, w >> skip), std::max(1, h >> skip), b);
        ++skip;
    }
    const int64_t pixels = (int64_t)hdLength + sd - cut;
    Require(pixels > 0 && pixels <= MaxAsset - 128 && mips - skip <= 255, "Invalid output length");
    Bytes output(128 + (size_t)pixels);
    memcpy(output.data(), source.data(), 128);
    int copied = 0;
    if (cut < hdLength) {
        copied = hdLength - cut;
        memcpy(output.data() + 128, hd->data() + cut, (size_t)copied);
    }
    const int sdCut = std::max(0, cut - hdLength);
    memcpy(output.data() + 128 + copied, source.data() + 128 + sdCut, (size_t)(sd - sdCut));
    const int nw = std::max(1, w >> skip), nh = std::max(1, h >> skip);
    Put32(output, 8, (uint32_t)pixels);
    Put32(output, 20, (uint32_t)pixels);
    Put32(output, 84, (uint32_t)pixels);
    Put32(output, 88, 0);
    Put16(output, 92, nw);
    Put16(output, 94, nh);
    Put16(output, 96, nw);
    Put16(output, 98, nh);
    output[114] = (uint8_t)(mips - skip);
    output[116] = 0;
    return output;
}

Bytes ResampledTexture(const Bytes &raw, bool zone, int section, int header, int payload) {
    if (!zone && raw.size() == 164 && U32(raw, 0) == 0x567cc2f0) {
        Require(N(raw, 116) == 812 && N(raw, 120) == 1472, "Invalid distant-light dimensions");
        Bytes owner = raw;
        Put32(owner, 116, 406);
        Put32(owner, 120, 736);
        return owner;
    }
    Require(header >= 0 && (int64_t)header <= (int64_t)raw.size() - 44 && payload >= header + 44 && (size_t)payload <= raw.size(),
        "Invalid texture header range");
    const int w = U16(raw, header + 12), h = U16(raw, header + 14), slices = U16(raw, header + 16), format = U16(raw, header + 20);
    const int old = (int)(raw.size() - payload);
    Require(N(raw, header) == old && slices > 0 && slices <= 64, "Invalid texture data size");
    const int divisor = zone ? 4 : 2, nw = w / divisor, nh = h / divisor;
    if (zone) {
        Require(section >= 36 && section <= header && N(raw, 16) == old && N(raw, section + 4) == old && N(raw, section + 12) == old &&
            format == 72 && w % 16 == 0 && h % 16 == 0 && (int64_t)old == (int64_t)w * h * slices / 2, "Unsupported embedded zone texture");
    } else {
        Require(header == 84 && payload == 128 && w == 812 && h == 1472 && ((format == 28 && slices == 12) || (format == 61 && slices == 1)) &&
            N(raw, 8) == old && N(raw, 20) == old, "Unsupported distant texture");
    }
    Bytes converted((size_t)(old / (divisor * divisor)));
    const int hr = ConvertPixels(zone ? 1u : 2u, raw.data() + payload, (unsigned)old, (unsigned)w, (unsigned)h, (unsigned)slices,
        (unsigned)format, converted.data(), (unsigned)converted.size());
    Require(hr >= 0, "Texture conversion failed (" + std::to_string(hr) + ")");
    Bytes output((size_t)payload + converted.size());
    memcpy(output.data(), raw.data(), (size_t)payload);
    memcpy(output.data() + payload, converted.data(), converted.size());
    const uint32_t length = (uint32_t)converted.size();
    if (zone) {
        Put32(output, 16, length);
        Put32(output, section + 4, length);
        Put32(output, section + 12, length);
        Put32(output, 20, (length + 65535) & ~65535u);
        Put32(output, header + 4, 0);
        output[header + 30] = 1;
        output[header + 32] = 0;
    } else {
        Put32(output, 8, length);
        Put32(output, 20, length);
    }
    Put32(output, header, length);
    Put16(output, header + 8, nw);
    Put16(output, header + 10, nh);
    Put16(output, header + 12, nw);
    Put16(output, header + 14, nh);
    return output;
}

// Authored-LOD model retention (ModelLod.cs).
namespace model {
struct Section { uint32_t tag; int offset, size, table; };
struct Mesh { int v, i, vc, ic, flags; };

void Range(int64_t start, int64_t size, int64_t length) {
    Require(start >= 0 && size >= 0 && start <= length && size <= length - start, "Model range outside input");
}

std::vector<int> Map(int total, const std::vector<std::pair<int, int>> &ranges, std::vector<int> &keep) {
    Require(total > 0 && total <= 16000000, "Model element count exceeds limit");
    std::vector<int> map((size_t)total, -1);
    for (const auto &r : ranges) {
        Range(r.first, r.second, total);
        for (int i = r.first; i < r.first + r.second; ++i) map[i] = 0;
    }
    int count = 0;
    for (int i = 0; i < total; ++i) if (map[i] == 0) map[i] = count++;
    Require(count > 0, "Empty selected model");
    keep.assign((size_t)count, 0);
    for (int i = 0; i < total; ++i) if (map[i] >= 0) keep[map[i]] = i;
    return map;
}

// Vertex streams: seven planar XOR channels, reset every 32768 vertices. Extra attributes
// interleave planes before XOR decoding.
Bytes SelectStream(const Bytes &raw, int offset, int length, int nv, const std::vector<int> &keep, bool vertex, int unit) {
    const int stride = vertex ? 16 : 4;
    Require((int64_t)length == (int64_t)nv * stride, "Model stream length mismatch");
    Range(offset, length, (int64_t)raw.size());
    Bytes result(keep.size() * stride);
    const int channels = vertex ? 7 : 1;
    std::vector<uint32_t> values((size_t)nv);
    for (int channel = 0; channel < channels; ++channel) {
        const int width = vertex ? (channel == 0 ? 4 : 2) : 4;
        for (int start = 0; start < nv; start += 32768) {
            const int count = std::min(32768, nv - start);
            uint32_t previous = 0;
            for (int i = 0; i < count; ++i) {
                uint32_t delta;
                if (vertex) {
                    const size_t p = (size_t)offset + (size_t)start * 16 + (size_t)(channel == 0 ? 0 : 4 + (channel - 1) * 2) * count + (size_t)i * width;
                    delta = width == 4 ? U32(raw.data(), p) : U16(raw.data(), p);
                } else {
                    delta = 0;
                    for (int plane = 0; plane < 4 / unit; ++plane) {
                        const size_t p = (size_t)offset + (size_t)start * 4 + (size_t)plane * count * unit + (size_t)i * unit;
                        delta |= (uint32_t)(unit == 2 ? U16(raw.data(), p) : raw[p]) << (plane * unit * 8);
                    }
                }
                previous ^= delta;
                values[(size_t)start + i] = previous;
            }
        }
        for (size_t start = 0; start < keep.size(); start += 32768) {
            const size_t count = std::min<size_t>(32768, keep.size() - start);
            uint32_t previous = 0;
            for (size_t i = 0; i < count; ++i) {
                const uint32_t value = values[(size_t)keep[start + i]], delta = value ^ previous;
                previous = value;
                if (vertex) {
                    const size_t p = start * 16 + (size_t)(channel == 0 ? 0 : 4 + (channel - 1) * 2) * count + i * width;
                    for (int k = 0; k < width; ++k) result[p + k] = (uint8_t)(delta >> (8 * k));
                } else {
                    for (int plane = 0; plane < 4 / unit; ++plane) {
                        const size_t p = start * 4 + (size_t)plane * count * unit + i * unit;
                        for (int k = 0; k < unit; ++k) result[p + k] = (uint8_t)(delta >> (8 * (plane * unit + k)));
                    }
                }
            }
        }
    }
    return result;
}

Bytes Transform(const Bytes &raw) {
    Require(raw.size() >= 64 && U32(raw, 0) == 0x98906b9f && U32(raw, 36) == 0x44415431 && (int64_t)N(raw, 44) == (int64_t)raw.size() - 36,
        "Invalid model header");
    const int count = U16(raw, 48), stream = N(raw, 4);
    Require(count >= 8 && count <= 40 && (int64_t)N(raw, 8) == (int64_t)raw.size() - 36 - stream, "Invalid model stream header");
    Range(52, (int64_t)count * 12, (int64_t)raw.size());
    Range(36, stream, (int64_t)raw.size());
    std::map<uint32_t, Section> ss;
    std::vector<Section> order;
    for (int i = 0; i < count; ++i) {
        const int p = 52 + i * 12;
        const Section s{U32(raw, p), N(raw, p + 4), N(raw, p + 8), p};
        Range(36ll + s.offset, s.size, (int64_t)raw.size());
        Require(!ss.count(s.tag), "Duplicate model section");
        ss[s.tag] = s;
        order.push_back(s);
    }
    auto section = [&](uint32_t tag) -> const Section & {
        auto found = ss.find(tag);
        Require(found != ss.end(), "Missing model section");
        return found->second;
    };
    const Section built = section(0x283d0383);
    Require(built.size >= 108, "Short model metadata");
    const int bo = 36 + built.offset, nv = N(raw, bo + 104), ni = N(raw, bo + 100);
    Require((U32(raw, bo + 40) & 0x100000) == 0, "Unsupported morph model");
    const Section looks = section(0x06eb7efc), subsets = section(0x78d9cbde), lookBuilt = section(0x811902d7);
    Require(looks.size % 32 == 0 && subsets.size % 64 == 0 && subsets.size / 64 <= 2048 && lookBuilt.size >= looks.size / 32 * 80,
        "Invalid model tables");
    const int lc = looks.size / 32, mc = subsets.size / 64;
    std::vector<Mesh> meshes((size_t)mc);
    std::vector<bool> selected((size_t)mc, false);
    std::vector<int> fallback((size_t)lc);
    for (int i = 0; i < mc; ++i) {
        const int p = 36 + subsets.offset + i * 64;
        meshes[i] = Mesh{N(raw, p + 20), N(raw, p + 24), N(raw, p + 32), N(raw, p + 28), U16(raw, p + 36)};
        Range(meshes[i].v, meshes[i].vc, nv);
        Range(meshes[i].i, meshes[i].ic, ni);
    }
    for (int i = 0; i < lc; ++i) {
        const int p = 36 + looks.offset + i * 32;
        int chosen = -1;
        for (int lod = 3; lod < 8; ++lod) if (U16(raw, p + lod * 4 + 2) > 0) { chosen = lod; break; }
        if (chosen < 0) for (int lod = 2; lod >= 0; --lod) if (U16(raw, p + lod * 4 + 2) > 0) { chosen = lod; break; }
        Require(chosen >= 0 && chosen <= 6, "Unsupported model LOD");
        fallback[i] = chosen;
        for (int lod = chosen; lod < 8; ++lod) {
            const int first = U16(raw, p + lod * 4), n = U16(raw, p + lod * 4 + 2);
            Range(first, n, mc);
            for (int j = first; j < first + n; ++j) selected[j] = true;
        }
    }
    // HashSet<int> enumeration order in .NET for small non-negative ints with no removals is
    // insertion order; the result depends only on the set, so iterate ascending.
    std::vector<std::pair<int, int>> vranges, iranges;
    for (int i = 0; i < mc; ++i) if (selected[i]) {
        vranges.emplace_back(meshes[i].v, meshes[i].vc);
        iranges.emplace_back(meshes[i].i, meshes[i].ic);
    }
    std::vector<int> vk, ik;
    const std::vector<int> vm = Map(nv, vranges, vk), im = Map(ni, iranges, ik);
    const Section indexSection = section(0x0859863d);
    Require((int64_t)indexSection.size == (int64_t)ni * 2 && indexSection.offset == stream, "Invalid model index stream");
    std::vector<uint16_t> indices((size_t)ni);
    uint16_t last = 0;
    for (int i = 0; i < ni; ++i) {
        last = (uint16_t)(last + U16(raw, 36 + (size_t)indexSection.offset + (size_t)i * 2));
        indices[i] = last;
    }
    std::vector<uint16_t> mapped(ik.size());
    std::vector<bool> seen(ik.size(), false);
    for (int i = 0; i < mc; ++i) {
        if (!selected[i]) continue;
        const Mesh &m = meshes[i];
        Require(m.vc > 0 && m.ic > 0, "Empty selected subset");
        const int newV = vm[m.v], newI = im[m.i];
        Require(newV >= 0 && newI >= 0 && vm[m.v + m.vc - 1] == newV + m.vc - 1 && im[m.i + m.ic - 1] == newI + m.ic - 1,
            "Noncontiguous retained subset");
        for (int j = 0; j < m.ic; ++j) {
            const int old = indices[(size_t)m.i + j];
            int value;
            if (m.flags & 16) {
                Require(old < m.vc, "Relative index outside subset");
                value = old;
            } else {
                Require(old >= m.v && old < m.v + m.vc, "Absolute index outside subset");
                value = vm[old];
                Require(value >= newV && value < newV + m.vc, "Invalid remapped index");
            }
            Require(value >= 0 && value <= 65535 && (!seen[(size_t)newI + j] || mapped[(size_t)newI + j] == value), "Conflicting index remap");
            mapped[(size_t)newI + j] = (uint16_t)value;
            seen[(size_t)newI + j] = true;
        }
    }
    Require(std::all_of(seen.begin(), seen.end(), [](bool x) { return x; }), "Unmapped retained indices");
    Bytes packedIndices(mapped.size() * 2);
    last = 0;
    for (size_t i = 0; i < mapped.size(); ++i) {
        const uint16_t delta = (uint16_t)(mapped[i] - last);
        last = mapped[i];
        packedIndices[i * 2] = (uint8_t)delta;
        packedIndices[i * 2 + 1] = (uint8_t)(delta >> 8);
    }
    std::map<uint32_t, Bytes> payload;
    payload[0x0859863d] = std::move(packedIndices);
    const Section vertices = section(0xa98be69b);
    payload[vertices.tag] = SelectStream(raw, 36 + vertices.offset, vertices.size, nv, vk, true, 0);
    for (uint32_t tag : {0x6b855eedu, 0x5cba9de9u}) {
        if (!ss.count(tag)) continue;
        const Section &s = ss[tag];
        payload[tag] = SelectStream(raw, 36 + s.offset, s.size, nv, vk, false, tag == 0x6b855eed ? 2 : 1);
    }
    std::vector<uint32_t> streams;
    for (const auto &entry : ss) if (entry.second.offset >= stream) streams.push_back(entry.first);
    std::vector<uint32_t> produced;
    for (const auto &entry : payload) produced.push_back(entry.first);
    Require(streams == produced, "Unknown model stream");
    const int prefix = 36 + stream;
    Bytes head(raw.begin(), raw.begin() + prefix);
    Put32(head, bo + 100, (uint32_t)ik.size());
    Put32(head, bo + 104, (uint32_t)vk.size());
    for (int i = 0; i < lc; ++i) {
        const int p = 36 + looks.offset + i * 32, chosen = fallback[i];
        const int first = U16(raw, p + chosen * 4), n = U16(raw, p + chosen * 4 + 2);
        const uint64_t mask = U64(raw.data(), 36 + (size_t)lookBuilt.offset + (size_t)i * 80 + 48);
        Require(mask <= 0x7fffffff, "Integer overflow");
        Range((int64_t)mask, 1536, lookBuilt.size);
        for (int lod = 0; lod < chosen; ++lod) {
            Put16(head, p + lod * 4, first);
            Put16(head, p + lod * 4 + 2, n);
            const size_t mp = 36 + (size_t)lookBuilt.offset + (size_t)mask + (size_t)lod * 256;
            Require(mp + 256 <= head.size(), "Model mask outside header");
            memset(head.data() + mp, 0, 256);
            for (int j = first; j < first + n; ++j) head[mp + j / 8] |= (uint8_t)(1 << (j % 8));
        }
    }
    for (int i = 0; i < mc; ++i) {
        const int p = 36 + subsets.offset + i * 64;
        const Mesh &m = meshes[i];
        if (selected[i]) {
            Put32(head, p + 20, (uint32_t)vm[m.v]);
            Put32(head, p + 24, (uint32_t)im[m.i]);
        } else {
            memset(head.data() + p + 20, 0, 16);
            head[p + 42] = 0;
        }
    }
    std::vector<Section> written;
    for (const Section &s : order) if (payload.count(s.tag)) written.push_back(s);
    std::stable_sort(written.begin(), written.end(), [](const Section &a, const Section &b) { return a.offset < b.offset; });
    Bytes output = head;
    for (const Section &s : written) {
        while ((output.size() - 36) % 16 != 0) output.push_back(0);
        Put32(head, s.table + 4, (uint32_t)(output.size() - 36));
        Put32(head, s.table + 8, (uint32_t)payload[s.tag].size());
        output.insert(output.end(), payload[s.tag].begin(), payload[s.tag].end());
    }
    Put32(head, 8, (uint32_t)(output.size() - prefix));
    Put32(head, 44, (uint32_t)(output.size() - 36));
    memcpy(output.data(), head.data(), head.size());
    return output;
}
}  // namespace model

struct Readers {
    Path root;
    std::map<std::string, std::unique_ptr<DsarReader>> open;
    DsarReader &Get(const std::string &name) {
        auto &reader = open[name];
        if (!reader) {
            if (open.size() > 8) {
                // Keep at most a handful of cached blocks resident.
                for (auto it = open.begin(); it != open.end();) {
                    if (it->first != name) it = open.erase(it); else ++it;
                }
            }
            reader.reset(new DsarReader(Join(root, SourceName(name))));
        }
        return *reader;
    }
};

void Generate(Readers &readers, const Path &recipe, const Path &output, const std::string &toc) {
    const std::vector<std::string> lines = Lines(recipe, 16ll * 1024 * 1024);
    Require(!lines.empty(), "Empty recipe");
    const std::vector<std::string> header = Split(lines[0]);
    Require(header.size() == 4 && IsHash(header[3]) && header[3] == toc, "Recipe is for a different game build");
    const std::string &type = header[0];
    const bool restore = type == "ASSETGEN_TEXTURE_V2", model = type == "ASSETGEN_MODELLOD3_V1", zone = type == "ASSETGEN_ZONE_V1",
        distant = type == "ASSETGEN_DISTANT_V1", mip = type == "ASSETGEN_MIP256_V1";
    Require(restore || model || zone || distant || mip, "Unknown recipe");
    const int64_t count = Integer(header[1]), total = Integer(header[2]);
    Require(count > 0 && count <= 100000 && total > 0 && total < 0xffffffffll && (int64_t)lines.size() == count + 1, "Recipe limit exceeded");
    const Path partial = output + P(".partial");
    Remove(partial);
    {
        DsarWriter writer(partial, total);
        int64_t completed = 0;
        for (size_t row = 1; row < lines.size(); ++row) {
            const std::vector<std::string> r = Split(lines[row]);
            Require(r.size() == (restore ? 12u : zone ? 10u : 7u), "Malformed recipe row");
            const std::string name = SourceName(r[0]);
            const int64_t off = Integer(r[1]), outoff = Integer(r[4]), size = Integer(r[2]), outsize = Integer(r[5]);
            Require(IsHash(r[3]) && IsHash(r[6]) && outoff == ((writer.Position() + 15) & ~15ll) && size <= MaxAsset && outsize <= MaxAsset,
                "Invalid recipe metadata");
            const Bytes original = readers.Get(name).Read(off, size);
            Require(Hash(original) == r[3], "Installed asset differs from the recipe at row " + std::to_string(row));
            Bytes changed;
            if (restore) {
                Bytes hd;
                const bool hasHd = r[8] != "-";
                if (hasHd) {
                    Require(IsHash(r[11]), "Invalid HD hash");
                    hd = readers.Get(SourceName(r[8])).Read(Integer(r[9]), Integer(r[10]));
                    Require(Hash(hd) == r[11], "Installed HD asset differs from the recipe at row " + std::to_string(row));
                }
                changed = RestoreTexture(original, hasHd ? &hd : nullptr, (int)Integer(r[7]));
            } else if (zone || distant) {
                changed = ResampledTexture(original, zone, zone ? (int)Integer(r[7]) : 0, zone ? (int)Integer(r[8]) : 84,
                    zone ? (int)Integer(r[9]) : 128);
            } else {
                changed = model ? model::Transform(original) : Mip256(original);
            }
            Require((int64_t)changed.size() == outsize && Hash(changed) == r[6], "Generated asset differs from the recipe at row " + std::to_string(row));
            writer.Pad(outoff);
            writer.Write(changed.data(), changed.size());
            ++completed;
        }
        Require(completed == count, "Missing recipe rows");
        writer.Complete();
    }
    Rename(partial, output);
}

Bytes Inflate(const Bytes &compressed, size_t offset, size_t expected) {
    Bytes raw(expected + 1);
    mz_stream stream{};
    Require(mz_inflateInit(&stream) == MZ_OK, "Cannot start TOC decompression");
    stream.next_in = compressed.data() + offset;
    stream.avail_in = (unsigned)(compressed.size() - offset);
    stream.next_out = raw.data();
    stream.avail_out = (unsigned)raw.size();
    const int status = mz_inflate(&stream, MZ_SYNC_FLUSH);
    const size_t produced = raw.size() - stream.avail_out;
    mz_inflateEnd(&stream);
    Require((status == MZ_OK || status == MZ_STREAM_END) && produced == expected, "Invalid compressed index");
    raw.resize(expected);
    return raw;
}

// AssetIndex.cs: rebuild the index from the original and the numeric routing recipe.
void Index(const Bytes &original, const Path &recipe, const Path &output) {
    const std::vector<std::string> lines = Lines(recipe, 16ll * 1024 * 1024);
    Require(lines.size() > 1 && lines.size() <= 100001, "Invalid index recipe size");
    const std::vector<std::string> header = Split(lines[0]);
    Require(header.size() == 3 && header[0] == "ASSETGEN_TOC_V1" && IsHash(header[1]) && IsHash(header[2]) && Hash(original) == header[1],
        "Invalid index recipe");
    Require(original.size() > 10, "Short index");
    const uint32_t size = U32(original, 4);
    Require(U32(original, 0) == 0x77af12af && size > 16 && size <= 64u * 1024 * 1024 && original[8] == 0x78 &&
        ((original[8] << 8) + original[9]) % 31 == 0 && (original[9] & 32) == 0, "Invalid compressed index header");
    const Bytes raw = Inflate(original, 8, size);
    Require(U32(raw, 0) == 0x44415431 && U32(raw, 8) == raw.size(), "Invalid DAT1 index");
    const int count = U16(raw, 12);
    Require(count > 0 && count < 32, "Invalid section count");
    struct Entry { int offset, size, table; };
    std::map<uint32_t, Entry> sections;
    for (int i = 0; i < count; ++i) {
        const int p = 16 + 12 * i;
        const uint32_t tag = U32(raw, p);
        const int offset = N(raw, p + 4), length = N(raw, p + 8);
        Require(offset >= 16 + 12 * count && (size_t)offset <= raw.size() && (size_t)length <= raw.size() - offset && !sections.count(tag),
            "Invalid index section");
        sections[tag] = Entry{offset, length, p};
    }
    Require(sections.count(0x398abff0) && sections.count(0xdcd720b5) && sections.count(0x65bcf461), "Missing index sections");
    const Entry archives = sections[0x398abff0], offsets = sections[0xdcd720b5], sizes = sections[0x65bcf461];
    Require((size_t)(archives.offset + archives.size) == raw.size() && archives.size % 72 == 0 && offsets.size % 8 == 0 &&
        sizes.size / 12 == offsets.size / 8, "Unsupported index layout");
    const int originalArchives = archives.size / 72, assets = offsets.size / 8;
    std::vector<std::string> added;
    std::vector<std::array<int, 4>> changes;
    std::unordered_set<int> seen;
    for (size_t line = 1; line < lines.size(); ++line) {
        const std::vector<std::string> r = Split(lines[line]);
        if (r[0] == "ARCHIVE") {
            const std::string &name = r.size() == 2 ? r[1] : std::string();
            Require(r.size() == 2 && changes.empty() && name.rfind("local_", 0) == 0 && name.size() > 5 &&
                name.compare(name.size() - 5, 5, ".dsar") == 0 && name.size() < 64 &&
                std::all_of(name.begin(), name.end(), [](char c) { return (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '.'; }) &&
                std::find(added.begin(), added.end(), name) == added.end(), "Invalid added archive");
            added.push_back(name);
            Require(added.size() <= 128, "Too many archives");
        } else {
            Require(r.size() == 5 && r[0] == "ASSET", "Invalid index operation");
            const int64_t i = Integer(r[1]), ar = Integer(r[2]), off = Integer(r[3]), length = Integer(r[4]);
            Require(i < assets && seen.insert((int)i).second && ar < originalArchives + (int64_t)added.size() && off <= 0xffffffffll &&
                length > 0 && length <= MaxAsset, "Invalid asset routing");
            Require(U32(raw, sizes.offset + 12 * (size_t)i) == 1 && U32(raw, sizes.offset + 12 * (size_t)i + 8) == (uint32_t)i,
                "Unexpected asset identity");
            changes.push_back({(int)i, (int)ar, (int)(uint32_t)off, (int)length});
        }
    }
    Bytes result(raw.size() + added.size() * 72);
    memcpy(result.data(), raw.data(), raw.size());
    for (size_t i = 0; i < added.size(); ++i) {
        const size_t p = raw.size() + 72 * i;
        memcpy(result.data() + p, raw.data() + archives.offset, 8);
        memcpy(result.data() + p + 8, added[i].data(), added[i].size());
    }
    Put32(result, 8, (uint32_t)result.size());
    Put32(result, archives.table + 8, (uint32_t)(archives.size + 72 * added.size()));
    for (const auto &r : changes) {
        Put32(result, offsets.offset + 8 * (size_t)r[0], (uint32_t)r[1]);
        Put32(result, offsets.offset + 8 * (size_t)r[0] + 4, (uint32_t)r[2]);
        Put32(result, sizes.offset + 12 * (size_t)r[0] + 4, (uint32_t)r[3]);
    }
    Require(Hash(result) == header[2], "Generated index differs from the reference");
    mz_ulong bound = mz_compressBound((mz_ulong)result.size());
    Bytes packed(8 + (size_t)bound);
    mz_ulong written = bound;
    Require(mz_compress2(packed.data() + 8, &written, result.data(), (mz_ulong)result.size(), MZ_DEFAULT_LEVEL) == MZ_OK,
        "Cannot compress index");
    const uint32_t magic = 0x77af12af, length = (uint32_t)result.size();
    memcpy(packed.data(), &magic, 4);
    memcpy(packed.data() + 4, &length, 4);
    packed.resize(8 + (size_t)written);
    const Path partial = output + P(".partial");
    Remove(partial);
    {
        File file(partial, true);
        file.WriteAt(0, packed.data(), packed.size());
        file.Flush();
    }
    Rename(partial, output);
}

// AssetBatch.Verify: hash the decoded content of a generated file.
bool Verify(const Path &path, bool index, int64_t length, const std::string &expected) {
    try {
        Sha256 hash;
        if (index) {
            const Bytes data = ReadAll(path, 64ll * 1024 * 1024);
            Require(data.size() > 10 && U32(data, 0) == 0x77af12af && U32(data, 4) == (uint64_t)length && data[8] == 0x78 &&
                ((data[8] << 8) + data[9]) % 31 == 0 && (data[9] & 32) == 0, "Generated index header mismatch");
            const Bytes raw = Inflate(data, 8, (size_t)length);
            hash.Update(raw.data(), raw.size());
        } else {
            DsarReader archive(path);
            Require(archive.Length() == length, "Generated archive length mismatch");
            for (int64_t offset = 0; offset < length; offset += 4 * 1024 * 1024) {
                const Bytes block = archive.Read(offset, std::min<int64_t>(4 * 1024 * 1024, length - offset));
                hash.Update(block.data(), block.size());
            }
        }
        uint8_t digest[32];
        hash.Final(digest);
        return Hex(digest) == expected;
    } catch (const Failure &) {
        return false;
    }
}

// Diagnostic: apply one recipe row to an asset (and its HD chain) saved as files, as Generate does.
int CheckRow(const Path &recipe, int64_t row, const Path &input, const Path *hdInput) {
    const std::vector<std::string> lines = Lines(recipe, 16ll * 1024 * 1024);
    Require(row >= 1 && row < (int64_t)lines.size(), "Row outside recipe", 2);
    const std::string type = Split(lines[0])[0];
    const std::vector<std::string> r = Split(lines[(size_t)row]);
    const bool restore = type == "ASSETGEN_TEXTURE_V2", zone = type == "ASSETGEN_ZONE_V1", distant = type == "ASSETGEN_DISTANT_V1";
    Require(r.size() == (restore ? 12u : zone ? 10u : 7u), "Malformed recipe row", 2);
    const Bytes original = ReadAll(input, MaxAsset);
    Require(Hash(original) == r[3], "Input differs from the recipe");
    Bytes changed;
    if (restore) {
        Bytes hd;
        if (r[8] != "-") {
            Require(hdInput != nullptr, "Row needs an HD input", 2);
            hd = ReadAll(*hdInput, MaxAsset);
            Require(Hash(hd) == r[11], "HD input differs from the recipe");
        }
        changed = RestoreTexture(original, r[8] != "-" ? &hd : nullptr, (int)Integer(r[7]));
    } else if (zone || distant) {
        changed = ResampledTexture(original, zone, zone ? (int)Integer(r[7]) : 0, zone ? (int)Integer(r[8]) : 84, zone ? (int)Integer(r[9]) : 128);
    } else if (type == "ASSETGEN_MODELLOD3_V1") {
        changed = model::Transform(original);
    } else {
        Require(type == "ASSETGEN_MIP256_V1", "Unknown recipe", 2);
        changed = Mip256(original);
    }
    const bool match = (int64_t)changed.size() == Integer(r[5]) && Hash(changed) == r[6];
    printf("%s row %lld: %s\n", type.c_str(), (long long)row, match ? "match" : "MISMATCH");
    return match ? 0 : 5;
}

struct Output { std::string kind, name, recipe; int64_t size; std::string hash; };

int Run(const Path &source, const Path &recipes, const Path &output) {
    const std::vector<std::string> lines = Lines(Join(recipes, "batch.tsv"), 65536);
    Require(lines.size() > 1 && lines.size() <= 130, "Unexpected generation manifest");
    const std::vector<std::string> header = Split(lines[0]);
    Require(header.size() == 2 && header[0] == "ASSETGEN_BATCH_V1" && IsHash(header[1]), "Unsupported generation manifest");
    std::vector<Output> outputs;
    std::unordered_set<std::string> names;
    for (size_t i = 1; i < lines.size(); ++i) {
        const std::vector<std::string> r = Split(lines[i]);
        Require(r.size() == 5 && (r[0] == "ARCHIVE" || r[0] == "INDEX") && IsHash(r[4]) && names.insert(r[1]).second, "Invalid generation manifest row");
        Require(std::all_of(r[1].begin(), r[1].end(), [](char c) { return (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '.' || c == '-'; }) &&
            std::all_of(r[2].begin(), r[2].end(), [](char c) { return (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '.' || c == '-'; }) &&
            !r[1].empty() && r[1].size() <= 80 && !r[2].empty() && r[2].size() <= 80, "Unsafe generated file name");
        const int64_t size = Integer(r[3]);
        Require(size > 0 && size < 0xffffffffll, "Invalid decoded size");
        if (r[0] == "INDEX") {
            // The game reads the reference's runtime index; the full asset-index variant is not needed.
            if (r[1] != "runtime-toc") continue;
            Require(size <= 64ll * 1024 * 1024, "Invalid index");
        } else {
            Require(r[1].rfind("local_", 0) == 0 && r[1].size() > 5 && r[1].compare(r[1].size() - 5, 5, ".dsar") == 0, "Invalid archive filename");
        }
        outputs.push_back(Output{r[0], r[1], r[2], size, r[4]});
    }
    Require(!outputs.empty() && outputs.back().kind == "INDEX", "Missing generated index");

    // Fast path: every file recorded in ready.tsv is unchanged since it was verified.
    const Path ready = Join(output, "ready.tsv");
    if (Exists(ready)) {
        bool current = true;
        try {
            const std::vector<std::string> recorded = Lines(ready, 65536);
            current = recorded.size() == outputs.size() + 1 && recorded[0] == "SPIDER_ASSETS_READY_V1\t" + header[1];
            for (size_t i = 0; current && i < outputs.size(); ++i) {
                current = recorded[i + 1] == outputs[i].name + "\t" + outputs[i].hash + "\t" + Stamp(Join(output, outputs[i].name));
            }
        } catch (const Failure &) {
            current = false;
        }
        if (current) {
            journal.Line("ready: verified outputs unchanged");
            return 0;
        }
        Remove(ready);
    }

    const Bytes toc = ReadAll(Join(source, "toc"), 64ll * 1024 * 1024);
    Require(Hash(toc) == header[1], "The installed game is not the supported build", 3);
    int64_t space = 0;
    for (const Output &item : outputs) if (!Exists(Join(output, item.name))) space += item.size;
    Require(FreeSpace(output) > space + 128ll * 1024 * 1024, "Not enough free space to prepare assets", 4);

    Readers readers{source, {}};
    std::string ledger = "SPIDER_ASSETS_READY_V1\t" + header[1] + "\n";
    int done = 0;
    for (const Output &item : outputs) {
        const Path target = Join(output, item.name);
        const bool index = item.kind == "INDEX";
        ++done;
        bool valid = Exists(target) && Verify(target, index, item.size, item.hash);
        if (!valid) {
            journal.Line("preparing " + std::to_string(done) + "/" + std::to_string(outputs.size()) + ": " + item.name);
            Remove(target);
            if (index) Index(toc, Join(recipes, item.recipe), target);
            else Generate(readers, Join(recipes, item.recipe), target, header[1]);
            valid = Verify(target, index, item.size, item.hash);
            Require(valid, "Generated content failed verification: " + item.name);
        } else {
            journal.Line("reused " + item.name);
        }
        const std::string stamp = Stamp(target);
        Require(!stamp.empty(), "Cannot read generated file", 6);
        ledger += item.name + "\t" + item.hash + "\t" + stamp + "\n";
    }
    const Path partial = ready + P(".partial");
    Remove(partial);
    {
        File file(partial, true);
        file.WriteAt(0, (const uint8_t *)ledger.data(), ledger.size());
        file.Flush();
    }
    Rename(partial, ready);
    journal.Line("ready: prepared and verified " + std::to_string(outputs.size()) + " files");
    return 0;
}

}  // namespace

#ifdef _WIN32
int wmain(int argc, wchar_t **argv) {
#else
int main(int argc, char **argv) {
#endif
    if (argc >= 5 && argc <= 6 && Path(argv[1]) == P("--check-row")) {
        try {
            const Path hd = argc == 6 ? Path(argv[5]) : Path();
#ifdef _WIN32
            const int64_t row = _wtoi64(argv[3]);
#else
            const int64_t row = atoll(argv[3]);
#endif
            return CheckRow(argv[2], row, argv[4], argc == 6 ? &hd : nullptr);
        } catch (const std::exception &error) {
            fprintf(stderr, "%s\n", error.what());
            return 5;
        }
    }
    if (argc != 4) {
        fprintf(stderr, "usage: SpiderAssetPrepare SOURCE RECIPES OUTPUT\n"
                        "       SpiderAssetPrepare --check-row RECIPE ROW INPUT [HD-INPUT]\n");
        return 2;
    }
    const Path source = argv[1], recipes = argv[2], output = argv[3];
    try {
        MakeDirectory(output);
        journal.Open(Join(output, "prepare.log"));
        return Run(source, recipes, output);
    } catch (const Failure &error) {
        journal.Line(std::string("failed: ") + error.what());
        return error.code;
    } catch (const std::bad_alloc &) {
        journal.Line("failed: out of memory");
        return 5;
    } catch (const std::exception &error) {
        journal.Line(std::string("failed: ") + error.what());
        return 5;
    }
}
