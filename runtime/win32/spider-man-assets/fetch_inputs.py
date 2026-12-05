#!/usr/bin/env python3
"""Fetch the checksum-pinned inputs of the Spider-Man asset preparation tool.

    python3 runtime/win32/spider-man-assets/fetch_inputs.py DIRECTORY

DIRECTORY receives src/ (LZ4, miniz, DirectXTex and DirectXMath sources for the build) and
recipes/ (the reference recipes and license the package stages next to SpiderAssetPrepare.exe).
Existing files are reused when their SHA-256 matches. Standard library only.
"""
import argparse
import hashlib
import io
from pathlib import Path
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
import zipfile

RAW = "https://raw.githubusercontent.com/"
REFERENCE = RAW + "BBCPrince/UWP-Spider-Launcher/1865c248825f617b24ee75b258f10e634338ff0b/asset-preparation/"
DIRECTXTEX = RAW + "microsoft/DirectXTex/4feb3e11a020f35b796fc769a74216a555d4f5ef/"
DIRECTXMATH = RAW + "microsoft/DirectXMath/d837578297c6c93849573858182350ede04987dc/"  # tag feb2024 (3.19)
LZ4 = RAW + "lz4/lz4/ebb370ca83af193212df4dcbadcc5d87bc0de2f0/"  # tag v1.10.0
MINIZ = "https://github.com/richgel999/miniz/releases/download/3.1.2/miniz-3.1.2.zip"
MINIZ_SHA256 = "f0446d863f9c19926ad9483c523fdc42e42b8d4a6a431d27e09d49c79a140d9a"

# (destination, URL, SHA-256)
SOURCES = [
    ("src/lz4.c", LZ4 + "lib/lz4.c", "9396f7de527bc8435de9c7569fb7998e56545a84b4f3c2d808c0235c01774539"),
    ("src/lz4.h", LZ4 + "lib/lz4.h", "26b82efc53d1570f3b54eef02e9c4764c1ad374ff03cac04e2ced5ea4d4c552f"),
    ("src/LICENSE-lz4.txt", LZ4 + "lib/LICENSE", "8b58c446121a109ccf32edc094bba3010a3d85e4ee3702950db55e4d3e87736c"),
    *((f"src/{name}", DIRECTXTEX + "DirectXTex/" + name, digest) for name, digest in (
        ("BC.cpp", "dc61d119d031e5fc2a20935e3661999f853adac6be55b60fc60bab0930aed1ec"),
        ("BC.h", "ebfad6ada75845d31f3978a47476605fe84060cc671a1a094c6b869551a6a100"),
        ("BC4BC5.cpp", "cf0bbd4c57e1ed890eab31cf3141f89345538082ea0a70c68c481ba1f9d7d3b3"),
        ("BC6HBC7.cpp", "6205e7ac2c5b8fe0a6438e3428c3f58dcd3897c23adae6442655afde630db88b"),
        ("DirectXTex.h", "b773b1ec480b3ae6a9b3bf6c64ccd9bbd94944d70e82a0da33da21ceafb33a87"),
        ("DirectXTex.inl", "a12883f7aa0c2f3a2c7b18754badcffed227e035996a66a38cddd224d00969bb"),
        ("DirectXTexCompress.cpp", "791c632e30c9e8ebefd53181a05599910096e35e24a2709b223a2b5f45d9488e"),
        ("DirectXTexConvert.cpp", "f744e81e8a6dd2d926270ab8d3872d4f859e48c2cf5b3666b1a9bb3ba8097f0c"),
        ("DirectXTexImage.cpp", "42ec60847c5318149d5018a026e95f1aa4bd570b9ba1b9b16ed6bb033d3239e3"),
        ("DirectXTexMipmaps.cpp", "0056c74236d9d326c018fe5b8cd23c78dae81781572d027e45cbf988c8ff4d27"),
        ("DirectXTexMisc.cpp", "22050114472012d7e85f90ebd5c8357894670536ce78ffa29b9ac9645dd26822"),
        ("DirectXTexP.h", "baa82c78d8a75228233e9e8c234d00fb33a239fa3d50e900a22ca1606b6e67c5"),
        ("DirectXTexResize.cpp", "97b1fa58e90f963b040f86c527b6d66344848f5ec960c0e2d0f9c9e5fc06da8a"),
        ("DirectXTexUtil.cpp", "30feab4184ca263d189978f50457b6048a7b6925bbae4d824523fa821270bcde"),
        ("filters.h", "d8f2de4826d9c5d0b30ab9f866b9e77539a8642b4758e9b46bb182a634e1422a"),
        ("scoped.h", "f2e9b6e06f7041af4eba5bffbcf77334560fe9aec999dfe4ceb4fe2f16aa4e1c"),
    )),
    ("src/LICENSE-DirectXTex.txt", DIRECTXTEX + "LICENSE", None),
    *((f"src/{name}", DIRECTXMATH + "Inc/" + name, digest) for name, digest in (
        ("DirectXMath.h", "c603b458fa3c079bb4274b8a2dd6a11394df303ebe23ec879bc11ca2507fb3d7"),
        ("DirectXMathConvert.inl", "eb77f0b0cd66fc7473d2615a4931dc6521614e4b7eafa66d3442e7aacffe3351"),
        ("DirectXMathMatrix.inl", "73116706cccc344995d055d0307f9895ffc133e17f9484b067a05cd16c824db1"),
        ("DirectXMathMisc.inl", "0c79b710ff605f18b6023d640505410de30c4c27d9b247508091a7446b8e50ac"),
        ("DirectXMathVector.inl", "735e0ec7de8a76109bc3fed99454ba7ce0926e3f6f0fd61f7dc0c58839350a00"),
        ("DirectXPackedVector.h", "ecff4f8e4925fa2dfa2aa93ce0c28601e0324c82318ecb69ca792240d05f177a"),
        ("DirectXPackedVector.inl", "8e1a3eebb65ac75540c025106698f68fb8397e55052ad7615b7cd16e26685f8c"),
    )),
    ("src/LICENSE-DirectXMath.txt", DIRECTXMATH + "LICENSE", None),
    ("recipes/LICENSE.txt", REFERENCE + "LICENSE.txt", "3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986"),
    *((f"recipes/{name}", REFERENCE + "recipes/" + name, digest) for name, digest in (
        ("batch.tsv", "1ca4819c158c345f74eb4e63323ebba32e596d7713adac73c4eea9c4b679fe1b"),
        ("runtime-toc.tsv", "0d0b00d7b6486c8da70cd2c5d971f7c404dec3ae00d505025f09bbb7155a6d44"),
        ("mip256-full.tsv", "8e2aa785657eee18692b21cb3ebd2648dd9e96f79abec1d91f6ff0e9fd51d2ed"),
        ("local_distant_xyhalf.dsar.tsv", "3d68508d87cda701bc23e833f626d4f62d1879a1480d579468758f7e90cd6c33"),
        ("local_ground29_1024_20260923.dsar.tsv", "f97511cf5376b045e2b4ae2a3a275b66aae7119fda60deeb86e2fc1277a87b61"),
        ("local_model1356_lod3_20260916.dsar.tsv", "dc9d33cc4737d5f354daaf4104630fe6881dd65a9ab65a31a60441e0a89d3b23"),
        ("local_opening51_1024_20260919.dsar.tsv", "df179b5daf29ee4b8e665ae18c7a862934ff4d07904868cec1f26bfc6845b836"),
        ("local_openingbill3_1024_20260919.dsar.tsv", "89ea39ec76efd9f6d975d6952fc1fe3bfc21e0df801e444294ca336bb05b0807"),
        ("local_openingbroad111_512_20260919.dsar.tsv", "2a8b490f034d4212e04760a72d1c35c1a1f9417b4784003ccb652d0e0428fd0f"),
        ("local_openingfinishes9_1024_20260919.dsar.tsv", "cb67149855589c19386daee75d7680cfaadf31a3e539e96ebfe1635915993df0"),
        ("local_openingroom36_1024_20260919.dsar.tsv", "453cc0edd80ed0d8c9d6219d01f83764439b24b24b32a602817009a3af66f0fa"),
        ("local_openingscreen3_1024_20260919.dsar.tsv", "2267b632cd93c564fb31cf9a3d0e4c741258623473fa5271286031c93826de1e"),
        ("local_street12_sd512_20260918.dsar.tsv", "dffd78e5b49b1597100b9c1b87b3c6395372975683453485998fa5b22a938e70"),
        ("local_zone_sdquarter_closed.dsar.tsv", "2accf64c101ed33458e2a8876c4c478caf472738953134943b092f04f1c5a30f"),
    )),
]
MINIZ_FILES = ("miniz.c", "miniz.h", "LICENSE")


def download(url, attempts=5):
    for attempt in range(attempts):
        try:
            with urlopen(url, timeout=60) as response:
                return response.read()
        except (HTTPError, URLError, TimeoutError) as error:
            if attempt + 1 == attempts or (isinstance(error, HTTPError) and error.code not in (429, 500, 502, 503, 504)):
                raise
            time.sleep(min(60, 5 * 2 ** attempt))


def fetch(directory):
    for name, url, digest in SOURCES:
        target = directory / name
        if target.is_file() and (digest is None or hashlib.sha256(target.read_bytes()).hexdigest() == digest):
            continue
        data = download(url)
        if digest is not None and hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"{url} does not match its pinned SHA-256.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    if not all((directory / "src" / name).is_file() for name in ("miniz.c", "miniz.h", "LICENSE-miniz.txt")):
        archive = download(MINIZ)
        if hashlib.sha256(archive).hexdigest() != MINIZ_SHA256:
            raise ValueError("miniz does not match its pinned SHA-256.")
        with zipfile.ZipFile(io.BytesIO(archive)) as package:
            for member in MINIZ_FILES:
                target = directory / "src" / ("LICENSE-miniz.txt" if member == "LICENSE" else member)
                target.write_bytes(package.read(member))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        fetch(args.directory)
    except (OSError, ValueError) as error:
        sys.exit(str(error))
    print(f"Fetched the asset preparation inputs into {args.directory}")


if __name__ == "__main__":
    main()
