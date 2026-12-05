import hashlib
from pathlib import Path
import tempfile
import unittest

from build_tools import release_titles

ROOT = Path(__file__).resolve().parents[1]


def title(source, data):
    return {"app_id": "427520", "name": "Factorio", "build": "26700955", "profile": "p",
            "surfaceless": True,
            "generated": {"steam-win32-shadow-427520.xwp": hashlib.sha256(data).hexdigest()}}


class ReleaseTitlesTest(unittest.TestCase):
    def test_checked_in_manifest_matches_profiles(self):
        titles = release_titles.read_manifest()
        for entry in titles:
            marker = ROOT / entry["profile"] / f"steam-win32-shadow-{entry['app_id']}.txt"
            self.assertEqual(marker.read_text(encoding="ascii").splitlines()[0], entry["build"])
        self.assertIn("steam-sdl-host-646570.txt", release_titles.required_members(titles))

    def test_assembles_profiles_and_rejects_changed_title_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            profile, data = tmp / "p", tmp / "data"
            profile.mkdir()
            data.mkdir()
            (profile / "steam-win32-shadow-427520.txt").write_text("26700955\n", encoding="ascii")
            (profile / "steam-win32-shadow-427520.xwp").write_bytes(b"stale")
            (profile / "bindings.json").write_text("{}")
            (data / "steam-win32-shadow-427520.xwp").write_bytes(b"recipe")
            entry = title(profile, b"recipe")
            surfaceless, trials = release_titles.assemble_profiles([entry], data, tmp / "work", root=tmp)
            self.assertEqual(surfaceless, ["427520=26700955"])
            self.assertEqual(trials, [f"427520={tmp / 'work' / '427520'}"])
            staged = tmp / "work" / "427520"
            self.assertEqual(sorted(p.name for p in staged.iterdir()),
                             ["steam-win32-shadow-427520.txt", "steam-win32-shadow-427520.xwp"])
            self.assertEqual((staged / "steam-win32-shadow-427520.xwp").read_bytes(), b"recipe")
            (data / "steam-win32-shadow-427520.xwp").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                release_titles.assemble_profiles([entry], data, tmp / "work2", root=tmp)

    def test_stages_source_profile_and_requires_declared_adapters(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "p").mkdir()
            (tmp / "p" / "steam-win32-shadow-427520.txt").write_text("26700955\n", encoding="ascii")
            (tmp / "source.json").write_text('{"26700955": []}')
            (tmp / "steam-win32-shadow-427520.xwp").write_bytes(b"x")
            entry = {**title(None, b"x"), "source_profile": "source.json"}
            release_titles.assemble_profiles([entry], tmp, tmp / "work", root=tmp)
            self.assertEqual((tmp / "work/427520/steam-win32-source-427520.json").read_text(), '{"26700955": []}')
        spider = next(entry for entry in release_titles.read_manifest() if entry["app_id"] == "1817070")
        self.assertIn("XboxWin32SpiderTrace.dll", release_titles.required_members([spider]))

    def test_stages_pinned_package_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "data").mkdir()
            (tmp / "layout").mkdir()
            (tmp / "data" / "owned-compression-0.dxil").write_bytes(b"dxil")
            entry = {**title(None, b"x"), "assets": {"owned-compression-0.dxil": hashlib.sha256(b"dxil").hexdigest()}}
            release_titles.stage_assets(tmp / "layout", [entry], tmp / "data")
            self.assertEqual((tmp / "layout" / "owned-compression-0.dxil").read_bytes(), b"dxil")
            self.assertIn("owned-compression-0.dxil", release_titles.required_members([entry]))
            (tmp / "data" / "owned-compression-0.dxil").write_bytes(b"other")
            with self.assertRaises(ValueError):
                release_titles.stage_assets(tmp / "layout", [entry], tmp / "data")

    def test_rejects_profile_for_another_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "p").mkdir()
            (tmp / "p" / "steam-win32-shadow-427520.txt").write_text("1\n", encoding="ascii")
            with self.assertRaises(ValueError):
                release_titles.assemble_profiles([title(tmp / "p", b"x")], tmp, tmp / "work", root=tmp)

    def test_title_data_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "src").mkdir()
            (tmp / "src" / "steam-win32-shadow-427520.xwp").write_bytes(b"recipe")
            titles = [title(None, b"recipe")]
            first = release_titles.pack_title_data(tmp / "src", tmp / "a.tar", titles)
            second = release_titles.pack_title_data(tmp / "src", tmp / "b.tar", titles)
            self.assertEqual(first, second)
            release_titles.unpack_title_data(tmp / "a.tar", tmp / "out", titles)
            self.assertEqual((tmp / "out" / "steam-win32-shadow-427520.xwp").read_bytes(), b"recipe")
            with self.assertRaises(ValueError):
                release_titles.unpack_title_data(tmp / "a.tar", tmp / "out2", [title(None, b"other")])

    def test_missing_members_is_case_insensitive(self):
        titles = [title(None, b"x")]
        present = [name.upper() for name in release_titles.required_members(titles)]
        self.assertEqual(release_titles.missing_members(present, titles), [])
        self.assertIn("steam-sdl-surfaceless-427520.txt", release_titles.missing_members([], titles))


if __name__ == "__main__":
    unittest.main()
