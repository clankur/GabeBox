#pragma once

// Portable core of the on-console Valve client setup. A published GabeBox
// package carries no Valve files. On first launch the host downloads the
// pinned Windows client archives from Valve's own CDN, as Steam's bootstrapper
// does, checks every archive and file against the pins below, and writes the
// client to LocalState. This header holds the parts that need no Windows API so
// they run in the portable test suite: SHA-256, CRC-32, raw DEFLATE, a bounded
// ZIP reader, the member plan and the audited keyboard import adaptation.

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace steam_client_provision {

// Valve Windows client release 1794536281, from
// runtime/steam/pins/steam_client_win64.manifest (sha2 fields).
inline constexpr std::string_view release = "1794536281";
inline constexpr std::string_view cdn = "https://client-update.akamai.steamstatic.com/";

enum class Role { Binaries, Ui, Glyphs };

struct Archive {
    std::string_view file;
    std::uint64_t size;
    std::string_view sha256;
    Role role;
};

inline constexpr std::array<Archive, 5> archives{{
    {"bins_win64.zip.119a215939f1426cff28bdf03a5c55fcd865720c", 64658652,
     "5c9337cc6712adc696db81d483cc63663559bcf8604539f6b745883f505526d6", Role::Binaries},
    {"steamui_websrc_all.zip.6b12af2378a42fe50e9fc3d8b636c5679e917581", 35981544,
     "c4ef0ef15369de9076657e67af5b218d95d71402ed3f92a1b3d096fb06a7b69b", Role::Ui},
    {"steamui_websrc_sounds_all.zip.74727ca40ef88c5012bb631488fd285418dce825", 4676203,
     "c823bd39d234e7d9a5fdb5ec6605eae3f175e52bb847725e8826ff526a61641c", Role::Ui},
    {"steamui_websrc_movies_all.zip.40e78cdda48e9a8a74baf614e0cdc7a6b96d26d1", 10900690,
     "885a32533327f0fd5ea98e6c6f13552e965cab4852dad7ce9ccf3d929d726b5b", Role::Ui},
    {"public_all.zip.d42bb278ed29446f3636f529f7f779a9bfa83a97", 32358864,
     "0a2e5641b37e30084a457bd4e0d740f1e6c477ca779190fd6365b8f97041cb00", Role::Glyphs},
}};

struct Library {
    std::string_view name;
    std::string_view original;  // SHA-256 in bins_win64
    std::string_view installed; // SHA-256 written to LocalState
};

// steamclient64.dll receives the one-byte MapVirtualKeyExA -> MapVirtualKeyExW
// import adaptation that build_tools/prepare_steam_core.py applies. Its result
// is the image ProbeNative.cpp pins for its RVAs.
inline constexpr std::array<Library, 3> libraries{{
    {"steamclient64.dll", "669fa08e259277fbf5a1dfe15ce88afe734e89151194304b44d92f418dcc985b",
     "5237b35064b7e1cf26754959643341fdf36c55ffefea54dcf20de6d62b46d822"},
    {"tier0_s64.dll", "d52dab31d164fccae9f8b4e7e68cfbe1ccd3b9ec2db69b8225de412e46236c07",
     "d52dab31d164fccae9f8b4e7e68cfbe1ccd3b9ec2db69b8225de412e46236c07"},
    {"vstdlib_s64.dll", "d1b604121cc8aea3ad49e60a9ed861e8afdee873d4ac3ba509bbec7e5b9f18ab",
     "d1b604121cc8aea3ad49e60a9ed861e8afdee873d4ac3ba509bbec7e5b9f18ab"},
}};

// Archives above 256 MiB or members above 128 MiB are rejected outright.
inline constexpr std::uint64_t maxArchive = 256ull << 20;
inline constexpr std::uint64_t maxMember = 128ull << 20;

// ---------------------------------------------------------------- SHA-256

class Sha256 {
public:
    Sha256() { reset(); }
    void reset() {
        state = {0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
                 0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u};
        length = 0;
        used = 0;
    }
    void update(const std::uint8_t *data, std::size_t size) {
        length += size;
        while (size) {
            std::size_t take = 64 - used < size ? 64 - used : size;
            std::memcpy(block.data() + used, data, take);
            used += take;
            data += take;
            size -= take;
            if (used == 64) {
                compress();
                used = 0;
            }
        }
    }
    std::array<std::uint8_t, 32> finish() {
        std::uint64_t bits = length * 8;
        std::uint8_t pad = 0x80;
        update(&pad, 1);
        pad = 0;
        while (used != 56) update(&pad, 1);
        std::array<std::uint8_t, 8> tail{};
        for (int i = 0; i < 8; ++i) tail[i] = static_cast<std::uint8_t>(bits >> (56 - 8 * i));
        update(tail.data(), tail.size());
        std::array<std::uint8_t, 32> digest{};
        for (int i = 0; i < 8; ++i)
            for (int j = 0; j < 4; ++j) digest[4 * i + j] = static_cast<std::uint8_t>(state[i] >> (24 - 8 * j));
        reset();
        return digest;
    }

private:
    static constexpr std::uint32_t rotate(std::uint32_t value, int bits) {
        return (value >> bits) | (value << (32 - bits));
    }
    void compress() {
        static constexpr std::array<std::uint32_t, 64> k{
            0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u, 0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
            0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u, 0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
            0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu, 0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
            0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u, 0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
            0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u, 0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
            0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u, 0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
            0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u, 0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
            0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u, 0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u};
        std::array<std::uint32_t, 64> w{};
        for (int i = 0; i < 16; ++i)
            w[i] = (std::uint32_t(block[4 * i]) << 24) | (std::uint32_t(block[4 * i + 1]) << 16) |
                   (std::uint32_t(block[4 * i + 2]) << 8) | std::uint32_t(block[4 * i + 3]);
        for (int i = 16; i < 64; ++i) {
            std::uint32_t s0 = rotate(w[i - 15], 7) ^ rotate(w[i - 15], 18) ^ (w[i - 15] >> 3);
            std::uint32_t s1 = rotate(w[i - 2], 17) ^ rotate(w[i - 2], 19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16] + s0 + w[i - 7] + s1;
        }
        auto v = state;
        for (int i = 0; i < 64; ++i) {
            std::uint32_t s1 = rotate(v[4], 6) ^ rotate(v[4], 11) ^ rotate(v[4], 25);
            std::uint32_t choice = (v[4] & v[5]) ^ (~v[4] & v[6]);
            std::uint32_t t1 = v[7] + s1 + choice + k[i] + w[i];
            std::uint32_t s0 = rotate(v[0], 2) ^ rotate(v[0], 13) ^ rotate(v[0], 22);
            std::uint32_t majority = (v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]);
            std::uint32_t t2 = s0 + majority;
            v = {t1 + t2, v[0], v[1], v[2], v[3] + t1, v[4], v[5], v[6]};
        }
        for (int i = 0; i < 8; ++i) state[i] += v[i];
    }
    std::array<std::uint32_t, 8> state{};
    std::array<std::uint8_t, 64> block{};
    std::uint64_t length = 0;
    std::size_t used = 0;
};

inline std::string hex(const std::array<std::uint8_t, 32> &digest) {
    static constexpr char digits[] = "0123456789abcdef";
    std::string result;
    for (auto byte : digest) {
        result += digits[byte >> 4];
        result += digits[byte & 15];
    }
    return result;
}

inline std::string sha256(const std::uint8_t *data, std::size_t size) {
    Sha256 hash;
    hash.update(data, size);
    return hex(hash.finish());
}

// ---------------------------------------------------------------- CRC-32

inline std::uint32_t crc32(const std::uint8_t *data, std::size_t size, std::uint32_t crc = 0) {
    static const auto table = [] {
        std::array<std::uint32_t, 256> values{};
        for (std::uint32_t n = 0; n < 256; ++n) {
            std::uint32_t c = n;
            for (int k = 0; k < 8; ++k) c = c & 1 ? 0xedb88320u ^ (c >> 1) : c >> 1;
            values[n] = c;
        }
        return values;
    }();
    crc = ~crc;
    for (std::size_t i = 0; i < size; ++i) crc = table[(crc ^ data[i]) & 0xff] ^ (crc >> 8);
    return ~crc;
}

// ---------------------------------------------------------------- DEFLATE

// RFC 1951 raw DEFLATE into an output of known size, after Mark Adler's puff.
// Returns false on malformed input or when the output size differs.
class Inflater {
public:
    static bool run(const std::uint8_t *input, std::size_t inputSize, std::uint8_t *output, std::size_t outputSize) {
        Inflater state(input, inputSize, output, outputSize);
        return state.decode();
    }

private:
    struct Huffman {
        std::array<std::uint16_t, 16> count{};
        std::array<std::uint16_t, 288> symbol{};
    };
    Inflater(const std::uint8_t *in, std::size_t inSize, std::uint8_t *out, std::size_t outSize)
        : in(in), inSize(inSize), out(out), outSize(outSize) {}

    bool bits(int need, std::uint32_t &value) {
        std::uint64_t buffer = bitBuffer;
        while (bitCount < need) {
            if (inPos == inSize) return false;
            buffer |= std::uint64_t(in[inPos++]) << bitCount;
            bitCount += 8;
        }
        bitBuffer = buffer >> need;
        bitCount -= need;
        value = static_cast<std::uint32_t>(buffer & ((1ull << need) - 1));
        return true;
    }
    bool stored() {
        bitBuffer = 0;
        bitCount = 0;
        if (inPos + 4 > inSize) return false;
        unsigned length = in[inPos] | (unsigned(in[inPos + 1]) << 8);
        unsigned complement = in[inPos + 2] | (unsigned(in[inPos + 3]) << 8);
        inPos += 4;
        if (length != (~complement & 0xffffu) || inPos + length > inSize || outPos + length > outSize) return false;
        std::memcpy(out + outPos, in + inPos, length);
        inPos += length;
        outPos += length;
        return true;
    }
    bool decodeSymbol(const Huffman &table, int &symbol) {
        int code = 0, first = 0, index = 0;
        for (int length = 1; length < 16; ++length) {
            std::uint32_t bit;
            if (!bits(1, bit)) return false;
            code |= static_cast<int>(bit);
            int count = table.count[length];
            if (code - count < first) {
                symbol = table.symbol[index + (code - first)];
                return true;
            }
            index += count;
            first += count;
            first <<= 1;
            code <<= 1;
        }
        return false;
    }
    // Returns 0 for a complete code, a positive value for an incomplete code,
    // and a negative value for an over-subscribed one.
    static int build(Huffman &table, const std::uint8_t *lengths, int n) {
        table.count.fill(0);
        for (int symbol = 0; symbol < n; ++symbol) ++table.count[lengths[symbol]];
        if (table.count[0] == n) return 0;
        int left = 1;
        for (int length = 1; length < 16; ++length) {
            left <<= 1;
            left -= table.count[length];
            if (left < 0) return left;
        }
        std::array<std::uint16_t, 16> offsets{};
        for (int length = 1; length < 15; ++length) offsets[length + 1] = offsets[length] + table.count[length];
        for (int symbol = 0; symbol < n; ++symbol)
            if (lengths[symbol]) table.symbol[offsets[lengths[symbol]]++] = static_cast<std::uint16_t>(symbol);
        return left;
    }
    bool codes(const Huffman &lengthCode, const Huffman &distanceCode) {
        static constexpr std::uint16_t lengthBase[29] = {3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
                                                         35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258};
        static constexpr std::uint8_t lengthExtra[29] = {0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2,
                                                         3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0};
        static constexpr std::uint16_t distanceBase[30] = {1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129,
                                                           193, 257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097,
                                                           6145, 8193, 12289, 16385, 24577};
        static constexpr std::uint8_t distanceExtra[30] = {0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6,
                                                           7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13};
        for (;;) {
            int symbol;
            if (!decodeSymbol(lengthCode, symbol)) return false;
            if (symbol < 256) {
                if (outPos == outSize) return false;
                out[outPos++] = static_cast<std::uint8_t>(symbol);
            } else if (symbol == 256) {
                return true;
            } else {
                symbol -= 257;
                if (symbol >= 29) return false;
                std::uint32_t extra;
                if (!bits(lengthExtra[symbol], extra)) return false;
                std::size_t length = lengthBase[symbol] + extra;
                if (!decodeSymbol(distanceCode, symbol) || symbol >= 30) return false;
                if (!bits(distanceExtra[symbol], extra)) return false;
                std::size_t distance = distanceBase[symbol] + extra;
                if (distance > outPos || outPos + length > outSize) return false;
                for (; length; --length, ++outPos) out[outPos] = out[outPos - distance];
            }
        }
    }
    bool fixed() {
        static const auto tables = [] {
            std::array<std::uint8_t, 288> lengths{};
            int symbol = 0;
            for (; symbol < 144; ++symbol) lengths[symbol] = 8;
            for (; symbol < 256; ++symbol) lengths[symbol] = 9;
            for (; symbol < 280; ++symbol) lengths[symbol] = 7;
            for (; symbol < 288; ++symbol) lengths[symbol] = 8;
            std::pair<Huffman, Huffman> result;
            build(result.first, lengths.data(), 288);
            lengths.fill(5);
            build(result.second, lengths.data(), 30);
            return result;
        }();
        return codes(tables.first, tables.second);
    }
    bool dynamic() {
        static constexpr std::uint8_t order[19] = {16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15};
        std::uint32_t literals, distances, lengthCodes;
        if (!bits(5, literals) || !bits(5, distances) || !bits(4, lengthCodes)) return false;
        literals += 257;
        distances += 1;
        lengthCodes += 4;
        if (literals > 286 || distances > 30) return false;
        std::array<std::uint8_t, 320> lengths{};
        for (std::uint32_t index = 0; index < lengthCodes; ++index) {
            std::uint32_t value;
            if (!bits(3, value)) return false;
            lengths[order[index]] = static_cast<std::uint8_t>(value);
        }
        Huffman lengthCode, distanceCode;
        if (build(lengthCode, lengths.data(), 19) != 0) return false;
        std::uint32_t index = 0;
        while (index < literals + distances) {
            int symbol;
            if (!decodeSymbol(lengthCode, symbol)) return false;
            if (symbol < 16) {
                lengths[index++] = static_cast<std::uint8_t>(symbol);
                continue;
            }
            std::uint8_t value = 0;
            std::uint32_t repeat;
            if (symbol == 16) {
                if (index == 0 || !bits(2, repeat)) return false;
                value = lengths[index - 1];
                repeat += 3;
            } else if (symbol == 17) {
                if (!bits(3, repeat)) return false;
                repeat += 3;
            } else {
                if (!bits(7, repeat)) return false;
                repeat += 11;
            }
            if (index + repeat > literals + distances) return false;
            while (repeat--) lengths[index++] = value;
        }
        if (lengths[256] == 0) return false;
        int left = build(lengthCode, lengths.data(), static_cast<int>(literals));
        if (left < 0 || (left > 0 && literals - lengthCode.count[0] != 1)) return false;
        left = build(distanceCode, lengths.data() + literals, static_cast<int>(distances));
        if (left < 0 || (left > 0 && distances - distanceCode.count[0] != 1)) return false;
        return codes(lengthCode, distanceCode);
    }
    bool decode() {
        std::uint32_t last = 0;
        do {
            std::uint32_t type;
            if (!bits(1, last) || !bits(2, type)) return false;
            bool ok = type == 0 ? stored() : type == 1 ? fixed() : type == 2 ? dynamic() : false;
            if (!ok) return false;
        } while (!last);
        return outPos == outSize;
    }

    const std::uint8_t *in;
    std::size_t inSize, inPos = 0;
    std::uint8_t *out;
    std::size_t outSize, outPos = 0;
    std::uint64_t bitBuffer = 0;
    int bitCount = 0;
};

// ---------------------------------------------------------------- ZIP

struct Entry {
    std::string name;
    std::uint16_t method = 0;
    std::uint16_t flags = 0;
    std::uint32_t crc = 0;
    std::uint64_t compressed = 0;
    std::uint64_t size = 0;
    std::uint64_t header = 0;
};

inline std::uint16_t le16(const std::uint8_t *p) { return static_cast<std::uint16_t>(p[0] | (p[1] << 8)); }
inline std::uint32_t le32(const std::uint8_t *p) {
    return std::uint32_t(p[0]) | (std::uint32_t(p[1]) << 8) | (std::uint32_t(p[2]) << 16) | (std::uint32_t(p[3]) << 24);
}

// Reads the central directory of a single-disk, non-ZIP64 archive.
inline std::optional<std::vector<Entry>> readDirectory(const std::uint8_t *data, std::size_t size) {
    if (size < 22 || size > maxArchive) return std::nullopt;
    std::size_t end = size - 22;
    std::size_t floor = size > 22 + 0xffff ? size - 22 - 0xffff : 0;
    for (;; --end) {
        if (le32(data + end) == 0x06054b50u && end + 22 + le16(data + end + 20) == size) break;
        if (end == floor) return std::nullopt;
    }
    if (le16(data + end + 4) || le16(data + end + 6) || le16(data + end + 8) != le16(data + end + 10))
        return std::nullopt;
    std::size_t count = le16(data + end + 10);
    std::size_t offset = le32(data + end + 16), length = le32(data + end + 12);
    if (offset > end || length > end - offset) return std::nullopt;
    std::vector<Entry> entries;
    std::size_t at = offset;
    for (std::size_t index = 0; index < count; ++index) {
        if (at + 46 > offset + length || le32(data + at) != 0x02014b50u) return std::nullopt;
        Entry entry;
        entry.flags = le16(data + at + 8);
        entry.method = le16(data + at + 10);
        entry.crc = le32(data + at + 16);
        entry.compressed = le32(data + at + 20);
        entry.size = le32(data + at + 24);
        std::size_t nameLength = le16(data + at + 28), extra = le16(data + at + 30), comment = le16(data + at + 32);
        entry.header = le32(data + at + 42);
        if (at + 46 + nameLength + extra + comment > offset + length) return std::nullopt;
        entry.name.assign(reinterpret_cast<const char *>(data + at + 46), nameLength);
        if (entry.compressed == 0xffffffffu || entry.size == 0xffffffffu || entry.header == 0xffffffffu)
            return std::nullopt;
        entries.push_back(std::move(entry));
        at += 46 + nameLength + extra + comment;
    }
    return entries;
}

// Extracts one stored or deflated member and checks its CRC-32.
inline std::optional<std::vector<std::uint8_t>> extract(const std::uint8_t *data, std::size_t size, const Entry &entry) {
    if ((entry.flags & 1) || entry.size > maxMember || (entry.method != 0 && entry.method != 8)) return std::nullopt;
    if (entry.header > size || size - entry.header < 30 || le32(data + entry.header) != 0x04034b50u)
        return std::nullopt;
    std::uint64_t start = entry.header + 30 + le16(data + entry.header + 26) + le16(data + entry.header + 28);
    if (start > size || entry.compressed > size - start) return std::nullopt;
    std::vector<std::uint8_t> output(static_cast<std::size_t>(entry.size));
    const std::uint8_t *source = data + start;
    if (entry.method == 0) {
        if (entry.compressed != entry.size) return std::nullopt;
        if (entry.size) std::memcpy(output.data(), source, output.size());
    } else if (!Inflater::run(source, static_cast<std::size_t>(entry.compressed), output.data(), output.size())) {
        return std::nullopt;
    }
    if (crc32(output.data(), output.size()) != entry.crc) return std::nullopt;
    return output;
}

// ---------------------------------------------------------------- Plan

// Valve ZIPs can mix Windows separators in directory entries with POSIX paths.
// Accept only plain relative names made of printable ASCII without traversal.
inline std::optional<std::string> safeName(std::string_view name) {
    std::string result;
    for (char c : name) {
        unsigned char u = static_cast<unsigned char>(c);
        if (u < 0x20 || u >= 0x7f || c == ':' || c == '*' || c == '?' || c == '"' || c == '<' || c == '>' || c == '|')
            return std::nullopt;
        result += c == '\\' ? '/' : c;
    }
    if (result.empty() || result.front() == '/') return std::nullopt;
    std::size_t start = 0;
    while (start <= result.size()) {
        std::size_t next = result.find('/', start);
        if (next == std::string::npos) next = result.size();
        std::string_view part(result.data() + start, next - start);
        if (part == "." || part == ".." || (part.empty() && next != result.size())) return std::nullopt;
        start = next + 1;
    }
    return result;
}

// Returns the path below the client root for an archive member, or nothing
// when the member is not part of the GabeBox client. Directory entries map
// to nothing; their files create the folders.
inline std::optional<std::string> target(Role role, std::string_view member) {
    auto name = safeName(member);
    if (!name || name->back() == '/') return std::nullopt;
    if (role == Role::Binaries) {
        for (const auto &library : libraries)
            if (*name == library.name) return *name;
        return std::nullopt;
    }
    if (role == Role::Ui) {
        if (name->rfind("steamui/", 0) != 0 || name->size() == 8) return std::nullopt;
        return name;
    }
    // SteamUI.dll serves steaminputglyphs/ from these public_all SVGs.
    constexpr std::string_view prefix = "controller_base/images/api/knockout/";
    if (name->rfind(prefix, 0) != 0) return std::nullopt;
    std::string_view file = std::string_view(*name).substr(prefix.size());
    if (file.size() < 5 || file.find('/') != std::string_view::npos ||
        file.substr(file.size() - 4) != ".svg")
        return std::nullopt;
    return "steamui/steaminputglyphs/" + std::string(file);
}

inline const Library *library(std::string_view name) {
    for (const auto &item : libraries)
        if (item.name == name) return &item;
    return nullptr;
}

// Applies the audited keyboard adaptation to steamclient64.dll and leaves the
// other libraries unchanged. Each library must match its pin before and after.
inline bool adapt(std::string_view name, std::vector<std::uint8_t> &bytes) {
    const Library *pin = library(name);
    if (!pin || sha256(bytes.data(), bytes.size()) != pin->original) return false;
    if (name == "steamclient64.dll") {
        static constexpr char ansi[] = "MapVirtualKeyExA";
        static constexpr char wide[] = "MapVirtualKeyExW";
        auto find = [&](const char *needle) {
            std::size_t found = std::string::npos, hits = 0, length = std::strlen(needle) + 1;
            for (std::size_t at = 0; at + length <= bytes.size(); ++at)
                if (std::memcmp(bytes.data() + at, needle, length) == 0) {
                    found = at;
                    ++hits;
                }
            return std::pair{found, hits};
        };
        auto [at, hits] = find(ansi);
        if (hits != 1 || find(wide).second != 0) return false;
        bytes[at + std::strlen(ansi) - 1] = 'W';
    }
    return sha256(bytes.data(), bytes.size()) == pin->installed;
}

// The completion marker written after every file is in place. The host trusts
// a client folder only when the marker names this release.
inline std::string marker() {
    std::string text = "release=" + std::string(release) + "\r\n";
    for (const auto &item : libraries) text += std::string(item.name) + "=" + std::string(item.installed) + "\r\n";
    return text;
}

} // namespace steam_client_provision
