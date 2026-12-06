# Install GabeBox from a release

GabeBox installs like the other Developer Mode libraries on Xbox, such as [Moonlight](https://github.com/TheElixZammuto/moonlight-xbox) for games streamed from a PC and [RetroArch](https://docs.libretro.com/guides/install-xbox/) for emulated systems. GabeBox adds a third library: the Steam games you already own, installed and played on the console. Each app is one signed package from a GitHub release, installed with its dependencies through the Xbox Device Portal in a browser, with no build tools on your computer.

[Requirements](#requirements) · [Download](#download) · [Install with Device Portal](#install-with-device-portal) · [Set GabeBox to Game](#set-gabebox-to-game) · [First launch](#first-launch) · [Update](#update) · [Troubleshooting](#troubleshooting)

## Requirements

- **Xbox Series X or Series S in Developer Mode**, with Device Portal enabled in Dev Home and an Xbox profile signed in. [Activate Developer Mode](https://learn.microsoft.com/en-us/windows/uwp/xbox-apps/devkit-activation)
- **A Steam account** that owns the games you want to play, with Steam Guard in the Steam Mobile app to approve the QR sign-in.
- **Internet access and free Dev Mode storage.** First launch downloads about 150 MB of Steam's own files. Games need their full install size on **Xbox Development Storage** or a USB drive. [Provision Xbox development storage](../README.md#provision-xbox-development-storage)
- **A computer, phone or tablet with a browser** on the same network as the Xbox.

## Download

Open the [latest release](https://github.com/clankur/GabeBox/releases/latest). Download `GabeBox_<version>_x64.zip` and extract it, or download the files one by one:

| File | Purpose |
| --- | --- |
| `GabeBox_<version>_x64.appx` | The app |
| `Microsoft.VCLibs.x64.14.00.appx` | Visual C++ runtime for UWP apps, a Microsoft framework dependency |
| `Microsoft.VCLibs.x64.14.00.Desktop.appx` | Visual C++ runtime for Steam's Windows components, a Microsoft framework dependency |
| `GabeBox_<version>_x64.cer` | Signing certificate. Device Portal does not need it on Xbox. |
| `SHA256SUMS` | Checksums for every file above |

To check the download on macOS or Linux, run `shasum -a 256 -c SHA256SUMS` in the folder that holds the files.

The release contains no Valve files. GabeBox downloads Valve's Steam client from Valve's own servers the first time it opens. See [First launch](#first-launch).

## Install with Device Portal

1. On the Xbox, open **Dev Home**. Under **Remote Access**, turn on **Xbox Device Portal**. Set a username and password if Dev Home asks for them. Note the address it shows, such as `https://192.168.1.20:11443`.
2. On your computer, open that address in a browser. The Device Portal uses a self-signed certificate, so the browser warns about it. Continue to the site and sign in with the Remote Access username and password.
3. On the **Home** page, under **My games & apps**, select **Add**.
4. Choose `GabeBox_<version>_x64.appx` and select **Next**.
5. On the dependency step, select **Choose file** and add `Microsoft.VCLibs.x64.14.00.appx`. Repeat for `Microsoft.VCLibs.x64.14.00.Desktop.appx`. Select **Next**, then **Start**.
6. Wait for **Package successfully registered**, then select **Done**. GabeBox now appears in **My games & apps** and in Dev Home.

Device Portal can also be scripted. From a checkout of this repository, `python3 -m tools.xbox_deploy deploy GabeBox_<version>_x64.appx --dependency Microsoft.VCLibs.x64.14.00.appx --dependency Microsoft.VCLibs.x64.14.00.Desktop.appx` performs the same install. See [Deploy and sign in](BUILDING.md#deploy-a-package-you-built) for its one-time setup.

## Set GabeBox to Game

Xbox gives a foreground **Game** up to 5 GB of memory and the full GPU. An **App** gets 1 GB and a share of the GPU, which is too little for most Steam games. RetroArch and Moonlight ask for the same change. [Xbox resource allocation](https://learn.microsoft.com/en-us/windows/uwp/xbox-apps/system-resource-allocation)

1. In Dev Home, highlight **GabeBox** in the list of installed apps.
2. Press the controller's **View** button and choose **View details**.
3. Change **App type** from **App** to **Game**.

Check the setting after every install or update. An update can reset it to **App**.

## First launch

1. Open **GabeBox** from Dev Home, or pin it to Home from **My games & apps**.
2. GabeBox downloads Steam from Valve's servers and shows **Downloading Steam from Valve… N%**. It checks every download and every Steam library file against pinned SHA-256 digests before using them, and stores them in GabeBox's own app data. This happens once per Steam release that GabeBox supports.
3. Scan the QR code with the Steam Mobile app and approve the sign-in. Select **Remember me** to skip the QR code next time.
4. Big Picture opens on your library. Select a game, then **Install** or **Play**.

GabeBox is a library for the games you already own. Buy games on Steam from a PC, phone or [store.steampowered.com](https://store.steampowered.com), and they appear in the library after the next sign-in.

## Update

Download the newer release and repeat [Install with Device Portal](#install-with-device-portal). The new package replaces the old one and keeps your sign-in, installed games and saves. Downloaded Steam files are kept unless the new release pins a different Steam build, in which case GabeBox downloads that build on its next launch.

Uninstalling GabeBox from Dev Home deletes its app data, including the Steam sign-in and the downloaded Steam files. Games and saves on **Xbox Development Storage** (`D:\DevelopmentFiles\SteamLibrary`) or a USB drive are separate from the app data.

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| Device Portal reports a missing dependency | Add both `Microsoft.VCLibs` packages on the dependency step. Use the copies from the same release. |
| **Steam could not be downloaded from Valve** | Check the Xbox's network connection and select **Try again**. A partial download is discarded and restarts cleanly. If it keeps failing, open an issue with the `steam_client_setup=` line from the report described in [Xbox diagnostics](XBOX-DIAGNOSTICS.md). |
| The app closes or a game runs out of memory | Check that **App type** is **Game**. See [Set GabeBox to Game](#set-gabebox-to-game). |
| A game will not start or shows a black screen | Compatibility is per game and per Steam build. Check [What works](../README.md#what-works) and the [game launch guide](GAME-LAUNCH.md). |
| Xbox One | GabeBox is built for Series X and Series S. Xbox One consoles may work but are untested. |

For build instructions, see [Build from source](BUILDING.md#build-from-source). For maintainers, [Publish a release](BUILDING.md#3-publish-a-release) describes how release assets are produced.
