#pragma once

#include <windows.h>
#include <fileapifromapp.h>
#include <winrt/Windows.ApplicationModel.h>
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Storage.h>
#include <winrt/Windows.Storage.Streams.h>
#include <winrt/Windows.Web.Http.h>
#include <algorithm>
#include <atomic>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

#include "steam-client-provision.h"

// Windows half of the Valve client setup. A published GabeBox package holds no
// Valve files. PrepareSteamClient downloads the pinned archives from Valve's
// CDN into memory, checks each against its size and SHA-256 pin, extracts only
// the planned members into LocalState\ValveClient\<release>.partial, checks the
// three libraries against their installed pins, writes the completion marker
// and renames the folder into place. An interrupted run leaves no marker, so the
// next launch starts again from a clean folder.
//
// A development package that still carries steamclient64.dll at its root keeps
// loading the packaged copy. Every other caller resolves Valve files through
// Root() and Load() below. Game processes receive the folder through
// XBOX_STEAM_CLIENT_DIR, which runtime/win32/steam-discovery.c reads.
namespace steam_client {

namespace provision = steam_client_provision;

inline constexpr wchar_t markerName[] = L"gabebox-client.txt";
inline constexpr wchar_t environmentName[] = L"XBOX_STEAM_CLIENT_DIR";

inline std::wstring Widen(std::string_view ascii) { return std::wstring(ascii.begin(), ascii.end()); }

inline std::wstring PackageRoot() {
    return std::wstring(winrt::Windows::ApplicationModel::Package::Current().InstalledLocation().Path()) + L"\\";
}

inline std::wstring LocalRoot() {
    return std::wstring(winrt::Windows::Storage::ApplicationData::Current().LocalFolder().Path()) +
           L"\\ValveClient\\" + Widen(provision::release);
}

inline bool Packaged() {
    return GetFileAttributesW((PackageRoot() + L"steamclient64.dll").c_str()) != INVALID_FILE_ATTRIBUTES;
}

inline std::string ReadSmallFile(std::wstring const& path) {
    HANDLE file = CreateFile2FromAppW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, nullptr);
    if (file == INVALID_HANDLE_VALUE) return {};
    std::string text(4096, '\0');
    DWORD read = 0;
    BOOL ok = ReadFile(file, text.data(), static_cast<DWORD>(text.size()), &read, nullptr);
    CloseHandle(file);
    if (!ok) return {};
    text.resize(read);
    return text;
}

inline bool Ready() {
    return ReadSmallFile(LocalRoot() + L"\\" + markerName) == provision::marker();
}

inline void Publish() {
    if (!Packaged() && Ready()) SetEnvironmentVariableW(environmentName, LocalRoot().c_str());
}

// The folder that holds steamclient64.dll, with a trailing separator, or an
// empty string when no verified client is available yet.
inline std::wstring Root() {
    if (Packaged()) return PackageRoot();
    return Ready() ? LocalRoot() + L"\\" : std::wstring{};
}

inline std::wstring SteamUi() {
    if (Packaged()) return PackageRoot() + L"ValveClient\\steamui";
    return Ready() ? LocalRoot() + L"\\steamui" : std::wstring{};
}

// Loads steamclient64.dll or one of its companions from the verified client.
// Imports of the loaded library resolve from the same folder.
inline HMODULE Load(const wchar_t* name) {
    if (Packaged()) return LoadPackagedLibrary(name, 0);
    if (!Ready()) {
        SetLastError(ERROR_MOD_NOT_FOUND);
        return nullptr;
    }
    Publish();
    return LoadLibraryExW((LocalRoot() + L"\\" + name).c_str(), nullptr,
                          LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
}

inline void RemoveTree(std::wstring const& path) {
    WIN32_FIND_DATAW data{};
    HANDLE find = FindFirstFileExFromAppW((path + L"\\*").c_str(), FindExInfoBasic, &data,
                                          FindExSearchNameMatch, nullptr, 0);
    if (find != INVALID_HANDLE_VALUE) {
        do {
            std::wstring_view name(data.cFileName);
            if (name == L"." || name == L"..") continue;
            auto child = path + L"\\" + std::wstring(name);
            if (data.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) RemoveTree(child);
            else DeleteFileFromAppW(child.c_str());
        } while (FindNextFileW(find, &data));
        FindClose(find);
    }
    RemoveDirectoryFromAppW(path.c_str());
}

inline void CreateFolder(std::wstring const& path) {
    if (!CreateDirectoryFromAppW(path.c_str(), nullptr) && GetLastError() != ERROR_ALREADY_EXISTS)
        winrt::throw_last_error();
}

// Writes base\relative, creating the folders named in relative ('/'-separated).
inline void WriteMember(std::wstring const& base, std::string const& relative, std::vector<std::uint8_t> const& bytes) {
    std::wstring path = base;
    std::size_t start = 0;
    for (;;) {
        auto slash = relative.find('/', start);
        if (slash == std::string::npos) break;
        path += L"\\" + Widen(std::string_view(relative).substr(start, slash - start));
        CreateFolder(path);
        start = slash + 1;
    }
    path += L"\\" + Widen(std::string_view(relative).substr(start));
    HANDLE file = CreateFile2FromAppW(path.c_str(), GENERIC_WRITE, 0, CREATE_NEW, nullptr);
    if (file == INVALID_HANDLE_VALUE) winrt::throw_last_error();
    std::size_t written = 0;
    while (written < bytes.size()) {
        DWORD chunk = static_cast<DWORD>(std::min<std::size_t>(bytes.size() - written, 1u << 24));
        DWORD done = 0;
        if (!WriteFile(file, bytes.data() + written, chunk, &done, nullptr) || done != chunk) {
            DWORD error = GetLastError();
            CloseHandle(file);
            winrt::throw_hresult(HRESULT_FROM_WIN32(error ? error : ERROR_WRITE_FAULT));
        }
        written += done;
    }
    CloseHandle(file);
}

inline std::wstring Hex(std::int32_t code) {
    wchar_t text[11];
    swprintf_s(text, L"0x%08X", static_cast<std::uint32_t>(code));
    return text;
}

inline std::atomic<std::uint32_t>& ProgressValue() {
    static std::atomic<std::uint32_t> value{0};
    return value;
}

// Percentage of the archive bytes received from Valve by the current or last
// Prepare() call. The sign-in page polls it: on Xbox, WWAHost never delivered
// the completion of an IAsyncOperationWithProgress returned by this component,
// while plain IAsyncOperation results arrive as usual.
inline std::uint32_t Progress() { return ProgressValue().load(); }

// Returns "packaged", "ready", "busy" or "failed:<stage>:<HRESULT>".
inline winrt::Windows::Foundation::IAsyncOperation<winrt::hstring> Prepare() {
    using namespace winrt::Windows::Web::Http;
    using winrt::Windows::Storage::Streams::Buffer;
    using winrt::Windows::Storage::Streams::InputStreamOptions;
    static std::atomic_flag running;
    auto progress = [](std::uint32_t percent) { ProgressValue().store(percent); };
    co_await winrt::resume_background();
    if (Packaged()) co_return L"packaged";
    if (Ready()) {
        Publish();
        progress(100);
        co_return L"ready";
    }
    if (running.test_and_set()) co_return L"busy";
    struct Release {
        ~Release() { running.clear(); }
    } release;
    progress(0);

    std::wstring stage = L"prepare";
    const auto final = LocalRoot();
    const auto staging = final + L".partial";
    try {
        CreateFolder(std::wstring(winrt::Windows::Storage::ApplicationData::Current().LocalFolder().Path()) +
                     L"\\ValveClient");
        RemoveTree(staging);
        RemoveTree(final);
        CreateFolder(staging);

        std::uint64_t total = 0, received = 0;
        for (auto const& archive : provision::archives) total += archive.size;
        HttpClient client;
        Buffer buffer(1u << 20);
        unsigned libraries = 0, glyphs = 0;
        for (auto const& archive : provision::archives) {
            stage = L"download:" + Widen(archive.file.substr(0, archive.file.find('.')));
            winrt::Windows::Foundation::Uri uri(winrt::hstring(Widen(provision::cdn) + Widen(archive.file)));
            auto response = co_await client.GetAsync(uri, HttpCompletionOption::ResponseHeadersRead);
            response.EnsureSuccessStatusCode();
            auto input = co_await response.Content().ReadAsInputStreamAsync();
            std::vector<std::uint8_t> data;
            data.reserve(static_cast<std::size_t>(archive.size));
            for (;;) {
                auto chunk = co_await input.ReadAsync(buffer, buffer.Capacity(), InputStreamOptions::Partial);
                const auto length = chunk.Length();
                if (!length) break;
                if (data.size() + length > archive.size) winrt::throw_hresult(HRESULT_FROM_WIN32(ERROR_INVALID_DATA));
                data.insert(data.end(), chunk.data(), chunk.data() + length);
                received += length;
                progress(static_cast<std::uint32_t>(received * 99 / total));
            }
            stage = L"verify:" + Widen(archive.file.substr(0, archive.file.find('.')));
            if (data.size() != archive.size || provision::sha256(data.data(), data.size()) != archive.sha256)
                winrt::throw_hresult(HRESULT_FROM_WIN32(ERROR_INVALID_DATA));
            auto entries = provision::readDirectory(data.data(), data.size());
            if (!entries) winrt::throw_hresult(HRESULT_FROM_WIN32(ERROR_INVALID_DATA));
            stage = L"extract:" + Widen(archive.file.substr(0, archive.file.find('.')));
            for (auto const& entry : *entries) {
                auto path = provision::target(archive.role, entry.name);
                if (!path) continue;
                auto bytes = provision::extract(data.data(), data.size(), entry);
                if (!bytes) winrt::throw_hresult(HRESULT_FROM_WIN32(ERROR_INVALID_DATA));
                if (archive.role == provision::Role::Binaries) {
                    if (!provision::adapt(*path, *bytes)) winrt::throw_hresult(HRESULT_FROM_WIN32(ERROR_INVALID_DATA));
                    ++libraries;
                } else if (archive.role == provision::Role::Glyphs) {
                    ++glyphs;
                }
                WriteMember(staging, *path, *bytes);
            }
        }
        stage = L"commit";
        if (libraries != provision::libraries.size() || !glyphs ||
            GetFileAttributesW((staging + L"\\steamui\\index.html").c_str()) == INVALID_FILE_ATTRIBUTES)
            winrt::throw_hresult(HRESULT_FROM_WIN32(ERROR_INVALID_DATA));
        auto marker = provision::marker();
        WriteMember(staging, winrt::to_string(markerName), std::vector<std::uint8_t>(marker.begin(), marker.end()));
        if (!MoveFileFromAppW(staging.c_str(), final.c_str())) winrt::throw_last_error();
        if (!Ready()) winrt::throw_hresult(HRESULT_FROM_WIN32(ERROR_INVALID_DATA));
    } catch (winrt::hresult_error const& error) {
        RemoveTree(staging);
        co_return winrt::hstring(L"failed:" + stage + L":" + Hex(error.code()));
    }
    Publish();
    progress(100);
    co_return L"ready";
}

}  // namespace steam_client
