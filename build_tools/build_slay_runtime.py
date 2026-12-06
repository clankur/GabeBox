#!/usr/bin/env python3
"""Build the hosted Slay the Spire Java runtime that every GabeBox release stages.

Downloads the pinned LWJGL, ASM and libGDX inputs from Maven Central (or reads them from
--jars), checks each SHA-256, compiles runtime/lwjgl/SlayConsoleDiagnostic.java and builds
slay-lwjgl-display.jar with runtime/lwjgl/build-lwjgl-sdl.py. Needs a JDK 11 or later on PATH.
Pass the output directory to prepare_big_picture_library --slay-sdl-host.
"""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
MAVEN = "https://repo1.maven.org/maven2/"
# The pins build-lwjgl-sdl.py checks; the render size is the one the verified Slay builds use.
JARS = {
    "lwjgl-2.9.2-sources.jar": ("org/lwjgl/lwjgl/lwjgl/2.9.2/lwjgl-2.9.2-sources.jar",
                                "89541c3c6e1cfadf1c0ddc3e9d291fdd8112ddad506c9eca2636223b728818b4"),
    "lwjgl-2.9.2.jar": ("org/lwjgl/lwjgl/lwjgl/2.9.2/lwjgl-2.9.2.jar",
                        "5be32082256ff3b7aa4a4a740fb9960375d83cfdaa8b79b62c28df1d7f1a3e31"),
    "asm-9.7.1.jar": ("org/ow2/asm/asm/9.7.1/asm-9.7.1.jar",
                      "8cadd43ac5eb6d09de05faecca38b917a040bb9139c7edeb4cc81c740b713281"),
    "gdx-1.9.5.jar": ("com/badlogicgames/gdx/gdx/1.9.5/gdx-1.9.5.jar",
                      "dee9df299c0aa8f7872851433fe383103bf476df4d22461693bdcf3fbdb68c1b"),
    "gdx-controllers-1.9.5.jar": ("com/badlogicgames/gdx/gdx-controllers/1.9.5/gdx-controllers-1.9.5.jar",
                                  "d4d248b6be5a87e958a8b0395f3fa100bfa147ec538ed7ce3829dd70b5d00bb1"),
}
RENDER_SIZE = "854x480"


def download(url, target, attempts=5):
    """Fetch url into target, backing off on rate limits and transient network errors."""
    for attempt in range(attempts):
        try:
            with urlopen(url, timeout=60) as response, target.open("xb") as output:
                shutil.copyfileobj(response, output)
            return
        except (HTTPError, URLError, TimeoutError) as error:
            target.unlink(missing_ok=True)
            if attempt + 1 == attempts or (isinstance(error, HTTPError) and error.code not in (429, 500, 502, 503, 504)):
                raise
            time.sleep(min(60, 5 * 2 ** attempt))


def fetch_jars(directory, source=None):
    directory.mkdir(parents=True, exist_ok=True)
    for name, (path, digest) in JARS.items():
        target = directory / name
        if not target.is_file():
            if source is not None:
                shutil.copyfile(source / name, target)
            else:
                download(MAVEN + path, target)
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            target.unlink()
            raise ValueError(f"{name} does not match its pinned SHA-256.")


def build(output, jars):
    if output.exists():
        raise FileExistsError(f"Use a new output directory: {output}")
    output.mkdir(parents=True)
    subprocess.run(["javac", "--release", "8", "-d", str(output),
                    str(ROOT / "runtime/lwjgl/SlayConsoleDiagnostic.java")], check=True)
    subprocess.run([sys.executable, str(ROOT / "runtime/lwjgl/build-lwjgl-sdl.py"),
                    str(jars / "lwjgl-2.9.2-sources.jar"), str(jars / "lwjgl-2.9.2.jar"), str(jars / "asm-9.7.1.jar"),
                    str(output / "slay-lwjgl-display.jar"),
                    "--gdx-api", str(jars / "gdx-1.9.5.jar"),
                    "--gdx-controllers-api", str(jars / "gdx-controllers-1.9.5.jar"),
                    "--render-size", RENDER_SIZE], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new runtime directory")
    parser.add_argument("--jar-cache", type=Path, help="directory for the pinned input JARs (default: output/../jars)")
    parser.add_argument("--jars", type=Path, help="read the pinned JARs from this directory instead of Maven Central")
    args = parser.parse_args()
    cache = args.jar_cache or args.output.parent / "slay-runtime-jars"
    fetch_jars(cache, args.jars)
    build(args.output, cache)
    print(f"Built the Slay runtime in {args.output}")


if __name__ == "__main__":
    main()
