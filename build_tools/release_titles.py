"""Stage the title set every GabeBox release carries.

A release is built from a published base with no per-game files, so each title's
build-matched profile has to be added again on every build. profiles/release-titles.json
declares the titles. For each one it names the build, the checked-in profile directory, whether
the title uses the shared offscreen presenter, and the files generated from the publisher's files
for that exact build: import recipes (generated) and files its adapters read from the package root
(assets). They are not checked in: they come from a separate title-data directory and must match
the SHA-256 the manifest pins.

The Java-hosted Slay the Spire adapter is built from source by the release workflow and staged
with stage_slay_host.
"""
import hashlib
import json
from pathlib import Path
import re
import shutil

from build_tools.stage_profiles import HOSTED_SDL_SCRIPT
from build_tools.stage_session import read_package_member

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "profiles/release-titles.json"
APP_ID = re.compile(r"[1-9][0-9]{0,7}")
BUILD_ID = re.compile(r"[1-9][0-9]{0,19}")
ASSET_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,47}\.dxil")
GENERATED_NAME = re.compile(r"steam-win32-shadow-(?P<app>[1-9][0-9]{0,7})(?:-[a-z0-9-]{1,24})?\.xwp")

SLAY_APP = "646570"
SLAY_RUNTIME = ("SlayConsoleDiagnostic.class", "slay-lwjgl-display.jar")
SLAY_TEMPLATE = ("slay-sdl-display.dll", "slay-working-directory.dll")
# The hosted adapter halves Slay's font atlas pages above this size (runtime/lwjgl/SlayConsoleDiagnostic.java).
SLAY_FONT_ATLAS_LIMIT = b"512\n"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_manifest(path=MANIFEST):
    data = json.loads(path.read_text(encoding="utf-8"))
    titles = data.get("titles")
    if not isinstance(titles, list) or not titles:
        raise ValueError("The release title manifest needs a list of titles.")
    seen = set()
    for title in titles:
        app, build = title.get("app_id"), title.get("build")
        if (not isinstance(app, str) or not APP_ID.fullmatch(app) or int(app) > 0xffffff
                or not isinstance(build, str) or not BUILD_ID.fullmatch(build) or app in seen):
            raise ValueError(f"Invalid or duplicate release title: {title!r}")
        seen.add(app)
        if not isinstance(title.get("name"), str) or not title["name"]:
            raise ValueError(f"Name release title {app}.")
        if not isinstance(title.get("surfaceless", False), bool):
            raise ValueError(f"surfaceless must be true or false for {app}.")
        profile = title.get("profile")
        if not isinstance(profile, str) or Path(profile).is_absolute() or ".." in Path(profile).parts:
            raise ValueError(f"Use a profile directory inside the repository for {app}.")
        source_profile = title.get("source_profile")
        if source_profile is not None and (not isinstance(source_profile, str) or Path(source_profile).is_absolute()
                                           or ".." in Path(source_profile).parts):
            raise ValueError(f"Use a source fingerprint list inside the repository for {app}.")
        generated = title.get("generated", {})
        if not isinstance(generated, dict) or not generated:
            raise ValueError(f"List the generated recipe files for {app}.")
        for name, digest in generated.items():
            match = GENERATED_NAME.fullmatch(name)
            if not match or match["app"] != app or not re.fullmatch(r"[0-9a-f]{64}", str(digest)):
                raise ValueError(f"Invalid generated file pin for {app}: {name}")
        assets = title.get("assets", {})
        if not isinstance(assets, dict) or any(
                not ASSET_NAME.fullmatch(name) or not re.fullmatch(r"[0-9a-f]{64}", str(digest))
                for name, digest in assets.items()):
            raise ValueError(f"Invalid package asset pin for {app}.")
    assets = [name for title in titles for name in title.get("assets", {})]
    if len(assets) != len(set(assets)):
        raise ValueError("Each package asset belongs to one release title.")
    return titles


def pins(title):
    """Every title-data file of a title: its import recipes and its package assets."""
    return {**title["generated"], **title.get("assets", {})}


def verified(title_data, name, digest):
    file = title_data / name
    if not file.is_file() or sha256(file) != digest:
        raise ValueError(f"Title data {name} is missing or differs from its pinned SHA-256.")
    return file


def stage_assets(layout, titles, title_data):
    """Copy each title's pinned package assets (files its adapters read from the package root)."""
    for title in titles:
        for name, digest in sorted(title.get("assets", {}).items()):
            shutil.copyfile(verified(Path(title_data), name, digest), layout / name)


def assemble_profiles(titles, title_data, work, root=ROOT):
    """Copy each checked-in profile, its source fingerprint list and its pinned generated files into work/APPID.

    Returns the --surfaceless-profile and --win32-trial-profile entries for prepare_layout.
    """
    surfaceless, trials = [], []
    for title in titles:
        app = title["app_id"]
        source = root / title["profile"]
        marker = source / f"steam-win32-shadow-{app}.txt"
        if not marker.is_file():
            raise ValueError(f"{title['profile']} has no launch marker for {app}.")
        marked_build = marker.read_text(encoding="ascii").splitlines()[0]
        if marked_build != title["build"]:
            raise ValueError(f"{title['profile']} is for build {marked_build}, not {title['build']}.")
        target = work / app
        target.mkdir(parents=True)
        for file in sorted(source.iterdir()):
            # Only the launch files; bindings and source lists stay in the repository.
            if file.is_file() and file.name.startswith("steam-win32-") and not file.name.endswith(".xwp"):
                shutil.copyfile(file, target / file.name)
        for name, digest in title["generated"].items():
            shutil.copyfile(verified(title_data, name, digest), target / name)
        if title.get("source_profile"):
            # prepare_layout stages it as the title's source fingerprint list.
            shutil.copyfile(root / title["source_profile"], target / f"steam-win32-source-{app}.json")
        if title.get("surfaceless", False):
            surfaceless.append(f"{app}={title['build']}")
        trials.append(f"{app}={target}")
    return surfaceless, trials


def add_hosted_app(layout, app):
    page = layout / "steam-signin.html"
    original = page.read_bytes()
    matches = list(HOSTED_SDL_SCRIPT.finditer(original))
    if len(matches) != 1:
        raise ValueError("The package must contain one SDL game profile list.")
    apps = matches[0]["apps"].decode("ascii").split()
    if app in apps:
        raise ValueError(f"AppID {app} already has a hosted SDL profile.")
    end = matches[0].end("apps")
    page.write_bytes(original[:end] + f" {app}".encode("ascii") + original[end:])


def stage_slay_host(layout, runtime, package):
    """Stage the hosted Slay the Spire player, as prepare_steam_core --slay-sdl-host does."""
    runtime = Path(runtime)
    classes = sorted(runtime.glob("SlayConsoleDiagnostic$*.class"))
    missing = [name for name in SLAY_RUNTIME if not (runtime / name).is_file()]
    if missing or not classes:
        raise ValueError("The Slay runtime needs the built SlayConsoleDiagnostic classes and slay-lwjgl-display.jar.")
    if not all((layout / name).is_file() for name in ("SDL2.dll", "LICENSE.SDL2")):
        raise ValueError("The hosted Slay player needs the shared SDL 2.30.9 runtime in the base.")
    for name in SLAY_TEMPLATE:
        data = read_package_member(package, name)
        if not data.startswith(b"MZ"):
            raise ValueError(f"Invalid {name} in the Steam Core template.")
        (layout / name).write_bytes(data)
    for file in (*(runtime / name for name in SLAY_RUNTIME), *classes):
        shutil.copyfile(file, layout / file.name)
    (layout / "slay-font-atlas-limit.txt").write_bytes(SLAY_FONT_ATLAS_LIMIT)
    (layout / f"steam-sdl-host-{SLAY_APP}.txt").touch()
    (layout / "slay-live-host.txt").touch()
    add_hosted_app(layout, SLAY_APP)


def required_members(titles=None):
    """Package members a release must carry so every manifest title and Slay the Spire can launch."""
    titles = read_manifest() if titles is None else titles
    names = {f"steam-sdl-host-{SLAY_APP}.txt", "slay-live-host.txt", *SLAY_RUNTIME, *SLAY_TEMPLATE}
    for title in titles:
        app = title["app_id"]
        names.update((f"steam-win32-shadow-{app}.txt", *pins(title)))
        adapters = ROOT / title["profile"] / f"steam-win32-adapters-{app}.json"
        if adapters.is_file():
            names.update(json.loads(adapters.read_text(encoding="utf-8"))["required_adapters"])
        if title.get("surfaceless", False):
            names.add(f"steam-sdl-surfaceless-{app}.txt")
    return names


def missing_members(members, titles=None):
    present = {name.casefold() for name in members}
    return sorted(name for name in required_members(titles) if name.casefold() not in present)


def pack_title_data(source, output, titles=None):
    """Write the pinned generated files as one deterministic tar for the title-data release asset."""
    import tarfile
    titles = read_manifest() if titles is None else titles
    if output.exists():
        raise FileExistsError(f"Use a new output file: {output}")
    with tarfile.open(output, "x", format=tarfile.PAX_FORMAT) as archive:
        for title in titles:
            for name, digest in sorted(pins(title).items()):
                file = source / name
                if not file.is_file() or sha256(file) != digest:
                    raise ValueError(f"{name} is missing or differs from its pinned SHA-256.")
                info = tarfile.TarInfo(name)
                info.size, info.mode, info.mtime = file.stat().st_size, 0o644, 0
                with file.open("rb") as stream:
                    archive.addfile(info, stream)
    return sha256(output)


def unpack_title_data(archive_path, output, titles=None):
    """Extract only the pinned generated files from a title-data tar and verify each one."""
    import tarfile
    titles = read_manifest() if titles is None else titles
    expected = {name: digest for title in titles for name, digest in pins(title).items()}
    output.mkdir(parents=True)
    with tarfile.open(archive_path) as archive:
        for member in archive.getmembers():
            if member.name not in expected or not member.isfile():
                continue
            with archive.extractfile(member) as stream, (output / member.name).open("xb") as target:
                shutil.copyfileobj(stream, target)
    for name, digest in expected.items():
        if not (output / name).is_file() or sha256(output / name) != digest:
            raise ValueError(f"The title data has no verified {name}.")


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    pack = commands.add_parser("pack", help="write the title-data tar from a directory of generated files")
    pack.add_argument("source", type=Path)
    pack.add_argument("output", type=Path)
    unpack = commands.add_parser("unpack", help="verify and extract a title-data tar into a new directory")
    unpack.add_argument("archive", type=Path)
    unpack.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "pack":
        print(pack_title_data(args.source, args.output))
    else:
        unpack_title_data(args.archive, args.output)


if __name__ == "__main__":
    main()
