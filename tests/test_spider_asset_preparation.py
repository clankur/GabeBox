"""Spider-Man asset preparation: pinned inputs, the build-matched profile and the host-loader contract."""
import importlib.util
import re
import unittest
from pathlib import Path
from zipfile import ZipFile
import io

from build_tools.stage_profiles import read_asset_preparation

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "runtime/win32/spider-man-assets"
PROFILE = ROOT / "profiles/1817070/23986256/steam-win32-asset-preparation-1817070.txt"


def fetch_module():
    spec = importlib.util.spec_from_file_location("fetch_inputs", COMPONENT / "fetch_inputs.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AssetPreparationTest(unittest.TestCase):
    def test_inputs_are_pinned_once_each(self):
        sources = fetch_module().SOURCES
        names = [name for name, _, _ in sources]
        self.assertEqual(len(names), len(set(names)))
        for name, url, digest in sources:
            self.assertTrue(url.startswith("https://raw.githubusercontent.com/"), name)
            # Each repository is pinned to a full commit.
            self.assertRegex(url, r"/[0-9a-f]{40}/", name)
            if not name.endswith(".txt") or name == "recipes/LICENSE.txt":
                self.assertRegex(digest or "", r"^[0-9a-f]{64}$", name)
        recipes = {name.removeprefix("recipes/") for name in names if name.startswith("recipes/")}
        # The game reads the runtime index; the archives are the reference batch's twelve.
        self.assertIn("batch.tsv", recipes)
        self.assertIn("runtime-toc.tsv", recipes)
        self.assertEqual(len([name for name in recipes if name.endswith(".dsar.tsv") or name == "mip256-full.tsv"]), 12)
        compiled = {name.removeprefix("src/") for name in names if name.endswith(".cpp")}
        workflow = (ROOT / ".github/workflows/xbox-probe.yml").read_text()
        for source in compiled:
            self.assertIn(f"'{source.removesuffix('.cpp')}'", workflow)

    def test_profile_declares_the_packaged_generator(self):
        package = io.BytesIO()
        with ZipFile(package, "w") as archive:
            archive.writestr("SpiderAssetPrepare.exe", b"generator")
            archive.writestr("spider-man-assets/batch.tsv", b"batch")
        with ZipFile(package) as archive:
            marker, members = read_asset_preparation(PROFILE, archive, "1817070", True)
            self.assertEqual(members, ["SpiderAssetPrepare.exe", "spider-man-assets/batch.tsv"])
            self.assertIn(b"output=Win32AssetOverlay-1817070-23986256\r\n", marker)
            with self.assertRaisesRegex(ValueError, "loader trace"):
                read_asset_preparation(PROFILE, archive, "1817070", False)

    def test_host_passes_the_folder_only_after_a_ready_exit(self):
        native = (ROOT / "runtime/steam/ProbeNative.cpp").read_text()
        self.assertIn('steam_asset_preparation=ready\\r\\n") != std::wstring_view::npos)\n            shadowPreparedAssets = output;',
                      native)
        self.assertIn('{L"XBOX_WIN32_PREPARED_ASSETS", shadowTrace ? shadowPreparedAssets : std::wstring{}}', native)
        loader = (ROOT / "runtime/win32/spider-man-loader/trace.c").read_text()
        self.assertIn('GetEnvironmentVariableW(L"XBOX_WIN32_PREPARED_ASSETS"', loader)
        self.assertIn('L"runtime-toc"', loader)
        source = (COMPONENT / "prepare.cpp").read_text()
        # The generator writes the file names the loader serves.
        self.assertIn('if (r[1] != "runtime-toc") continue;', source)
        self.assertTrue(re.search(r'Join\(output, "ready\.tsv"\)', source))


if __name__ == "__main__":
    unittest.main()
