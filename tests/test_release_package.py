import hashlib
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from build_tools import package_release, release_titles

MICROSOFT = package_release.MICROSOFT
STEAMCLIENT_INSTALLED = "5237b35064b7e1cf26754959643341fdf36c55ffefea54dcf20de6d62b46d822"


def manifest(version="1.0.300.0", dependencies=(("Microsoft.VCLibs.140.00.UWPDesktop", "14.0.33321.0"),)):
    declared = "".join(f'<PackageDependency Name="{name}" Publisher="{MICROSOFT}" MinVersion="{minimum}" />'
                       for name, minimum in dependencies)
    return (f'<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10">'
            f'<Identity Name="XboxPortabilityProbe.ChildProcess.SteamCore" Publisher="CN=Xbox Portability Probe" '
            f'Version="{version}" ProcessorArchitecture="x64" />'
            f'<Dependencies>{declared}</Dependencies></Package>').encode()


def framework(name, version, publisher=MICROSOFT):
    return (f'<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10">'
            f'<Identity Name="{name}" Publisher="{publisher}" Version="{version}" ProcessorArchitecture="x64" />'
            f'<Properties><Framework>true</Framework></Properties></Package>').encode()


GOOD = {
    "AppxManifest.xml": manifest(),
    "ProbeNative.dll": b"MZ gabebox",
    "XboxProbe.Native.winmd": b"MZ PrepareSteamClient\x00",
    "ValveClient/steamui/xbox/bridge.js": b"(() => {})();",
    "steam-signin.html": b"<html></html>",
}
# Every release also carries the titles in profiles/release-titles.json.
RELEASE = {**GOOD, **{name: b"MZ title" for name in release_titles.required_members()}}


def write_appx(path, members, signed=True):
    with ZipFile(path, "w") as package:
        for name, data in members.items():
            package.writestr(name, data)
        if signed:
            package.writestr("AppxSignature.p7x", b"PKCX")
    return path


class RedistributableTests(unittest.TestCase):
    def test_pins_come_from_the_provisioning_header(self):
        names, digests = package_release.valve_pins()
        self.assertEqual(names, {"steamclient64.dll", "tier0_s64.dll", "vstdlib_s64.dll"})
        self.assertIn(STEAMCLIENT_INSTALLED, digests)

    def test_clean_package_passes(self):
        self.assertEqual(package_release.problems(GOOD.items()), [])

    def test_rejects_valve_files_by_name_folder_digest_and_version_resource(self):
        client = bytes.fromhex("00") * 4
        members = dict(GOOD)
        members.update({
            "SteamClient64.DLL": b"MZ",
            "ValveClient/steamui/index.html": b"<html>",
            "ValveClient%2Fpublic/url_list.txt": b"urls",
            "renamed.bin": client,
            "helper.dll": b"MZ" + "Valve Corporation".encode("utf-16-le"),
        })
        digest = hashlib.sha256(client).hexdigest()
        original = package_release.valve_pins
        package_release.valve_pins = lambda: (original()[0], original()[1] | {digest})
        try:
            found = package_release.problems(members.items())
        finally:
            package_release.valve_pins = original
        self.assertEqual([line.split(":")[0] for line in found], [
            "SteamClient64.DLL", "ValveClient/steamui/index.html", "ValveClient/public/url_list.txt",
            "renamed.bin", "helper.dll"])

    def test_requires_the_download_capable_native_component_and_bridge(self):
        members = dict(GOOD)
        members["XboxProbe.Native.winmd"] = b"MZ ResumeSteamSignIn\x00"
        del members["ValveClient/steamui/xbox/bridge.js"]
        found = package_release.problems(members.items())
        self.assertEqual(len(found), 2)
        self.assertIn("cannot download", found[0])
        self.assertIn("bridge", found[1])

    def test_rejects_unsafe_member_names(self):
        with self.assertRaises(ValueError):
            package_release.problems([("../escape.js", b"")])

    def test_strip_keeps_the_bridge_and_drops_valve_files(self):
        with tempfile.TemporaryDirectory() as temp:
            source, destination = Path(temp) / "layout", Path(temp) / "release"
            for name, data in {**GOOD, "steamclient64.dll": b"MZ", "tier0_s64.dll": b"MZ",
                               "ValveClient/steamui/library.js": b"valve",
                               "ValveClient/steamui/steaminputglyphs/a.svg": b"<svg/>"}.items():
                (source / name).parent.mkdir(parents=True, exist_ok=True)
                (source / name).write_bytes(data)
            removed = package_release.strip(source, destination)
            self.assertEqual(sorted(removed), ["ValveClient/steamui/library.js",
                                               "ValveClient/steamui/steaminputglyphs/a.svg",
                                               "steamclient64.dll", "tier0_s64.dll"])
            package_release.check(destination)
            self.assertEqual((destination / "ValveClient/steamui/xbox/bridge.js").read_bytes(), b"(() => {})();")
            with self.assertRaises(FileExistsError):
                package_release.strip(source, destination)


class AssembleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cer = self.root / "signer.cer"
        self.cer.write_bytes(b"0\x82cert")

    def tearDown(self):
        self.temp.cleanup()

    def desktop(self, version="14.0.33728.0", publisher=MICROSOFT):
        return write_appx(self.root / "Microsoft.VCLibs.x64.14.00.Desktop.appx",
                          {"AppxManifest.xml": framework("Microsoft.VCLibs.140.00.UWPDesktop", version, publisher)})

    def test_release_assets_match_the_moonlight_layout(self):
        appx = write_appx(self.root / "PackagedProcessProbe-x64.appx", RELEASE)
        output = self.root / "release"
        package_release.assemble(appx, self.cer, output, [self.desktop()])
        files = sorted(p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file())
        self.assertEqual(files, [
            "GabeBox_1.0.300.0_x64.appx", "GabeBox_1.0.300.0_x64.cer", "GabeBox_1.0.300.0_x64.zip",
            "Microsoft.VCLibs.x64.14.00.Desktop.appx", "SHA256SUMS"])
        with ZipFile(output / "GabeBox_1.0.300.0_x64.zip") as bundle:
            self.assertEqual(sorted(bundle.namelist()), [
                "Dependencies/x64/Microsoft.VCLibs.x64.14.00.Desktop.appx",
                "GabeBox_1.0.300.0_x64.appx", "GabeBox_1.0.300.0_x64.cer"])
        raw = (output / "SHA256SUMS").read_bytes()
        self.assertNotIn(b"\r", raw)
        sums = raw.decode("ascii").splitlines()
        self.assertEqual(len(sums), 4)
        for line in sums:
            digest, name = line.split("  ")
            self.assertEqual(hashlib.sha256((output / name).read_bytes()).hexdigest(), digest)

    def test_rejects_a_release_without_its_titles(self):
        for missing in ("steam-win32-shadow-1145360.xwp", "steam-sdl-host-646570.txt", "steam-win32-shadow-427520.txt"):
            members = {name: data for name, data in RELEASE.items() if name != missing}
            appx = write_appx(self.root / f"{missing}.appx", members)
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, missing):
                package_release.assemble(appx, self.cer, self.root / "out", [self.desktop()])
            self.assertFalse((self.root / "out").exists())

    def test_rejects_old_missing_or_foreign_frameworks(self):
        appx = write_appx(self.root / "PackagedProcessProbe-x64.appx", RELEASE)
        for dependencies, message in (
            (lambda: [self.desktop("14.0.30000.0")], "older"),
            (lambda: [], "Supply"),
            (lambda: [self.desktop(publisher="CN=Someone")], "Microsoft x64 framework"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                package_release.assemble(appx, self.cer, self.root / "out", dependencies())
            self.assertFalse((self.root / "out").exists())

    def test_rejects_unsigned_or_valve_carrying_packages(self):
        unsigned = write_appx(self.root / "unsigned.appx", RELEASE, signed=False)
        with self.assertRaisesRegex(ValueError, "not signed"):
            package_release.assemble(unsigned, self.cer, self.root / "out", [self.desktop()])
        carrying = write_appx(self.root / "carrying.appx", {**RELEASE, "vstdlib_s64.dll": b"MZ"})
        with self.assertRaisesRegex(ValueError, "Not redistributable"):
            package_release.assemble(carrying, self.cer, self.root / "out", [self.desktop()])


if __name__ == "__main__":
    unittest.main()
