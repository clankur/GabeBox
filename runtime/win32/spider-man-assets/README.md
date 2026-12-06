# Spider-Man asset preparation

`SpiderAssetPrepare.exe` rebuilds the reduced texture and model overlays that let Marvel's Spider-Man Remastered (AppID 1817070, Steam build 23986256) load its world within the Xbox game memory budget. It reads only the player's own Steam install and writes the overlays to a folder it owns in the Steam library. The package ships no game content: only this tool, the reference recipes (offsets, sizes and SHA-256 fingerprints) and their licenses.

The tool is a C++ port of the asset preparation in [BBCPrince/UWP-Spider-Launcher](https://github.com/BBCPrince/UWP-Spider-Launcher/tree/1865c248825f617b24ee75b258f10e634338ff0b/asset-preparation) (`AssetBatch.cs`, `AssetGenerator.cs`, `AssetIndex.cs`, `ModelLod.cs`, `ResampledTexture.cs`). It follows that project's recipes exactly:

| Output | Recipe | Transform |
| --- | --- | --- |
| `local_mip256_hdclosed.dsar` | `mip256-full.tsv` | Drops mips above 256 pixels and closes the HD chain |
| `local_model1356_lod3_20260916.dsar` | `local_model1356_lod3_20260916.dsar.tsv` | Keeps authored LOD 3 and coarser geometry |
| `local_zone_sdquarter_closed.dsar` | `local_zone_sdquarter_closed.dsar.tsv` | BC1 zone arrays at quarter size (DirectXTex decode, box mips, BC1 encode) |
| `local_distant_xyhalf.dsar` | `local_distant_xyhalf.dsar.tsv` | Distant-light arrays at half size (DirectXTex linear resize) |
| Eight texture-restore archives | `local_*_1024_*.dsar.tsv`, `local_*_512_*.dsar.tsv` | Rejoins HD and base mip chains, capped at 512 or 1024 pixels |
| `runtime-toc` | `runtime-toc.tsv` | The original index with the reference runtime routes |

Every source asset, every generated asset, each archive's decoded content and the rebuilt index are checked against the recipe and `batch.tsv` fingerprints. A mismatch stops the run, and the game keeps its stock files.

## How it runs

The build-matched profile declares the step in `steam-win32-asset-preparation-1817070.txt`. Before a Big Picture launch, ProbeNative runs:

```text
SpiderAssetPrepare.exe <install>\asset_archive <package>\spider-man-assets <library>\Win32AssetOverlay-1817070-23986256
```

- **First launch.** The tool generates the files (about 1.6 GB of decoded overlays) and records them in `ready.tsv`.
- **Later launches.** It checks `ready.tsv` against each file's size and write time, then returns at once.
- **When something changes.** Damaged or missing files are verified, then reused or regenerated.
- **On success.** With exit 0, ProbeNative passes the folder to the Spider-Man loader as `XBOX_WIN32_PREPARED_ASSETS`. The loader then serves `asset_archive\toc` from `runtime-toc` and each `asset_archive\local_*.dsar` from the folder.
- **On failure.** Any other exit leaves the game on its stock files. The launch report records `steam_asset_preparation`, the exit code, the time taken and the last line of `prepare.log`.

Exit codes:

| Code | Meaning |
| --- | --- |
| 0 | Ready |
| 2 | Usage |
| 3 | The install is not build 23986256 |
| 4 | Not enough free space |
| 5 | Generation or verification failed |
| 6 | Output error |

`SpiderAssetPrepare.exe --check-row RECIPE ROW INPUT [HD-INPUT]` applies one recipe row to an asset saved as a file and reports whether the result matches.

## Build

`fetch_inputs.py DIRECTORY` downloads the checksum-pinned inputs into `DIRECTORY/src` and `DIRECTORY/recipes`:

- LZ4 1.10.0
- miniz 3.1.2
- DirectXTex `4feb3e11` (may2026, the reference's pin)
- DirectXMath feb2024
- The reference recipes and license

The [Xbox probe workflow](../../../.github/workflows/xbox-probe.yml) compiles the tool with MSVC (`/fp:fast`, like the reference's DirectXTex build) as an AppContainer executable. It stages the tool as `SpiderAssetPrepare.exe` and the recipes and licenses under `spider-man-assets\`.

## Licenses

- `prepare.cpp` and `sha256.h`: GPL-3.0-only, as derived from the reference's GPL-3.0 asset preparation. See `LICENSE.txt` in the recipes folder.
- `texture-convert.cpp`: MIT.
- DirectXTex and DirectXMath: MIT.
- LZ4: BSD-2-Clause.
- miniz: MIT.

The tool runs as its own process and shares no code with the rest of GabeBox.
