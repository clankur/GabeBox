# Building and contributing

How to build GabeBox from source, publish a release, and work on the code. Most people only need a [release](https://github.com/clankur/GabeBox/releases) and the [install guide](INSTALL.md).

## Deploy a package you built

To install a release, follow the [install guide](INSTALL.md). The steps below deploy a package you built from source with the scripted Device Portal client. Run the commands from the repository root. Use `python3 -m tools.xbox_deploy --help` to list the [Device Portal CLI](../tools/xbox_deploy.py) commands.

1. Set `XBOX_PORTAL_URL` to the HTTPS address shown in Dev Home, usually `https://<xbox-ip>:11443`. [Microsoft’s Xbox Device Portal example](https://learn.microsoft.com/en-us/microsoft-edge/webview2/how-to/remote-debugging-xbox#attach-devtools-remotely-to-an-xbox-webview2-winui-2-uwp-app)
2. Run `python3 -m tools.xbox_deploy fingerprint`. Compare the SHA-256 fingerprint with the Portal certificate, then set `XBOX_PORTAL_CERT_SHA256` to the verified fingerprint.
3. If your Portal uses authentication, set `XBOX_PORTAL_USERNAME`. The CLI prompts for the password unless you supply `XBOX_PORTAL_PASSWORD`. For a Portal that accepts unauthenticated connections, leave both credential variables unset.
4. Deploy the signed APPX with its matching certificate. Open the installed app in Dev Home, approve the QR code with Steam Guard, and select **Install** or **Play** in your library.

```sh
python3 -m tools.xbox_deploy deploy ./gabe-signed/PackagedProcessProbe-x64.appx \
  --certificate ./gabe-signed/PackagedProcessProbe.cer
```

If the package requires Visual C++ UWP or UWP Desktop frameworks, pass each matching x64 APPX with a separate `--dependency` argument. The standalone [process probe](../probe/README.md) can verify Dev Mode deployment before you assemble the Steam package.

## Build from source

The GitHub Actions workflows compile the x64 native components with the Windows SDK. Local assembly uses **Python 3.9+**, **Bash**, **`makemsix`**, **OpenSSL**, **`osslsigncode`**, and **`shasum`**. Use fresh output directories.

### 1. Collect the build inputs

| Input | Where it comes from |
| --- | --- |
| Verified Steam Core FHD base APPX | The integrated builder accepts the exact regular `1.0.230.0` package, its signed `1.0.231.0` recovery package, or the reassembled `1.0.232.60` base. The builder brands the result as GabeBox with the icons in `ui/big-picture/Assets` and keeps the package identity, so sign-in and local state carry over. Compare the file hash with the [accepted base pins](../build_tools/prepare_big_picture_library.py). |
| `xbox-steam-core-template` | Checksum-pinned source for the native Steam DLL, WinRT metadata, and Win32 adapters required by the selected profiles. [Build Xbox probe](https://github.com/clankur/GabeBox/actions/workflows/xbox-probe.yml) |
| `xbox-big-picture-webview-x64` | Big Picture WebView2 host. [WebView2 host workflow](https://github.com/clankur/GabeBox/actions/workflows/xbox-big-picture-webview.yml) |
| `xbox-big-picture-primary-x64` and `xbox-fhd-present-x64` | Primary XAML window and native game presenter for the single-window build. [Primary host workflow](https://github.com/clankur/GabeBox/actions/workflows/xbox-big-picture-primary.yml) · [Presenter workflow](https://github.com/clankur/GabeBox/actions/workflows/xbox-fhd-present.yml) |
| Title-specific runtimes and profiles | Match the game’s installed Steam build. The [SDL workflow](https://github.com/clankur/GabeBox/actions/workflows/xbox-sdl.yml) publishes versioned SDL builds. The [game launch guide](GAME-LAUNCH.md) lists per-title inputs. |

Use workflow artifacts from the same source revision where possible and verify their `SHA256SUMS` with `python3 -m tools.artifacts verify DIR`. It also accepts the CRLF line endings of artifacts from older workflow runs, which `shasum -a 256 -c` rejects. The base APPX is a separate input from the release source archive and the Steam Core CI template. If you’re starting without the pinned base, you can build the [packaged process probe](../probe/DEVELOPMENT.md) or assemble the [Steam Core prototype](STEAM-CORE.md#run-the-on-console-sign-in) using the CI template.

### 2. Assemble and sign

Set `FHD_BASE` to the verified base APPX and `WEBVIEW`, `SESSION`, `PRIMARY`, and `PRESENTER` to the extracted artifact directories. Set the three `*_PIN` variables to the independently recorded SHA-256 digests of their respective `SHA256SUMS` files. Set `PACKAGE_VERSION` to a four-part version higher than the base and the installed build under the same package identity.

```sh
python3 -m build_tools.prepare_big_picture_library \
  "$FHD_BASE" "$WEBVIEW" ./gabe-layout --version "$PACKAGE_VERSION" \
  --session-artifact "$SESSION" --session-checksum "$SESSION_PIN" \
  --primary-xaml "$PRIMARY" --primary-checksum "$PRIMARY_PIN" \
  --presenter-artifact "$PRESENTER" --presenter-checksum "$PRESENTER_PIN"

bash build_tools/package.sh --layout ./gabe-layout ./gabe-signed
(cd ./gabe-signed && shasum -a 256 -c SHA256SUMS)
```

The builder verifies Valve’s [pinned client manifest](../runtime/steam/pins/steam_client_win64.manifest) and the archive bytes it stages. Pass `--archive-cache /path/to/cache` to use a local copy. Add the title’s runtime flags before signing. For exact input hashes and examples, see the [single-window build recipe](../analysis/big-picture.md#reproduce-the-single-window-series-x-build) and the [Hades build-matched profile](../analysis/hades-compatibility.md#prepare-the-build-matched-profile).

### 3. Publish a release

#### Build a release on GitHub

Run the [GabeBox release build](../.github/workflows/gabebox-build.yml) from the Actions tab, or with `gh workflow run gabebox-build.yml -f version=1.2.0.0`. Choose a four-part version higher than every earlier release. No local inputs are needed:

1. The workflow builds the Steam Core template, presenter, WebView2 host and primary XAML host from the selected commit.
2. It assembles them over the published GabeBox release pinned as the base (`BASE_TAG` in the workflow, and its SHA-256 in `VERIFIED_BASES`), stages Valve’s pinned UI from Valve’s CDN, and strips Valve’s files again before the layout leaves the Linux runner.
3. A Windows runner packs the layout with MakeAppx, signs it with a new certificate for the package publisher, and adds the `Microsoft.VCLibs` frameworks, a single zip and `SHA256SUMS`.
4. It creates a draft release `gabebox-v<version>` with those files, the build inputs and generated notes.

Install the draft’s files on a console and verify them before you publish. To build a later release on a newer base, pin that release’s APPX hash in `VERIFIED_BASES` and update `BASE_TAG` and `BASE_ASSET`. A push that changes the workflow runs it as a dry run and keeps the files as the `gabebox-release` artifact.

#### Build a release locally

A development layout carries Valve’s client so it can be tested without the first-run download. A public release must not. `build_tools/release.sh` removes Valve’s files from the layout, checks the result, and packs and signs it as `GabeBox_<version>_x64.appx` with its `.cer`. The check fails if the package still holds a Valve library or client file, or if its native component predates the on-console download.

```sh
bash build_tools/release.sh ./gabe-layout ./gabe-release
gh release create "v$PACKAGE_VERSION" --draft ./gabe-release/GabeBox_*_x64.appx ./gabe-release/GabeBox_*_x64.cer
```

Publishing the release starts the [release assets workflow](../.github/workflows/gabebox-release.yml), which runs on a Windows runner like Moonlight’s build. It checks the uploaded package again, adds the `Microsoft.VCLibs` x64 framework packages the manifest declares from the runner’s Visual Studio SDK, and attaches them with a single zip and `SHA256SUMS`. To finish a draft without publishing it, run the workflow manually with the release tag. Check that the zip and both framework packages are attached before announcing the release.

## Development and contributing

GabeBox follows Proton’s component-based structure. `runtime/` contains the reusable Steam host, Win32 adapters, SDL integration, and native presenter. `profiles/` selects compatibility behavior for specific Steam builds. `ui/` contains sign-in and Big Picture, `build_tools/` assembles packages, `probe/` checks individual capabilities on Xbox, and `tools/` handles deployment and runtime observation. [Proton source tree](https://github.com/ValveSoftware/Proton/tree/1f089f5610a882c8bfcb4b58a3c86ee88bb4b9f1) · [Probe catalog](../probe/README.md) · [Contributor guidance](../AGENTS.md)

Use uv to run the same locked Python lint and test tools as CI. [Install uv](https://docs.astral.sh/uv/getting-started/installation/)

```sh
uv run --locked ruff check
uv run --locked python -m pytest
node --test tests/*.test.js tests/big-picture-webview/*.test.js
```

The Python commands for deploying and building use only the standard library. You can also run the Python tests with `python3 -m unittest discover -s tests`.

When reporting a game issue, include the Steam AppID and build, GabeBox package version, Xbox model and OS build, and the first visible or logged failure. The [diagnostic guide](XBOX-DIAGNOSTICS.md) covers launch, input, render, and frame traces. The [research archive](../analysis/steam-client-audit.md) records how the original Steam client was inspected and adapted.

The standalone [Steam client emulation experiment](../analysis/leaf-test/REPORT.md#reproduction) uses uv with its own dependency lockfile.
