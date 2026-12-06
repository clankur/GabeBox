# GabeBox

<p align="center"><img src="ui/big-picture/Assets/Splash.png" alt="GabeBox: a black Steam Machine with a green light strip" width="620"></p>

**Turn your Xbox into a GabeCube.**

GabeBox aims to bring Valve's SteamOS experience to Xbox Series X, Series S and Xbox One in Developer Mode, wherever UWP apps run.

GabeBox adapts desktop windowing, graphics, audio and controller input so supported Windows games can run on the Xbox. It is a library for the games you already own. Buy games with the Steam app on your phone, Steam on a PC, or [store.steampowered.com](https://store.steampowered.com/), and they appear in your GabeBox library, ready to install.

GabeBox sits next to [Moonlight](https://github.com/TheElixZammuto/moonlight-xbox) (games streamed from your PC) and [RetroArch](https://docs.libretro.com/guides/install-xbox/) (emulated systems) as another Developer Mode app, and it installs the same way.

**Compatibility is experimental.** Whether a game works depends on its Steam build and the compatibility profile GabeBox has for it. See [Compatibility](#compatibility) and [Limitations](#limitations) before you install.

## Features

- **Steam sign-in.** Approve a QR code with Steam Guard in the Steam Mobile app. Later launches reach the Big Picture library in about 15 seconds.
- **Install and Play.** Big Picture's **Install** button uses Steam's authenticated download queue. The page switches to **Play** when the download finishes. Downloads and Storage pages show the queue and free space.
- **Steam Cloud saves.** **Manage → Cloud backups** creates and restores backups.
- **Controller-first.** Navigate Big Picture and play with an Xbox controller.
- **Native 1080p presentation.** Games render to a 1920 × 1080 window using shared GPU textures where possible, aiming for 60 FPS.
- **Your files stay intact.** On first launch GabeBox downloads Valve's client from Valve's own CDN and verifies it. Game adaptations are applied to a temporary copy, so your installed games and saves stay as they are.

## Requirements

- **Xbox Series X, Series S or Xbox One** in Developer Mode with Device Portal enabled and an Xbox profile signed in. Series X is the tested console. [Activate Developer Mode](https://learn.microsoft.com/en-us/previous-versions/windows/uwp/xbox-apps/devkit-activation)
- **A Steam account** that owns the games you want to play, with Steam Guard in the Steam Mobile app.
- **Internet access and storage.** First launch downloads about 150 MB of Steam files, and each game needs its full install size on Xbox Development Storage or a USB drive. See [Storage](#storage).
- **A browser** on a computer, phone or tablet that can reach the Xbox's Device Portal.

## Install

1. Download the latest package from [Releases](https://github.com/clankur/GabeBox/releases). Each release has `GabeBox_<version>_x64.appx`, its two Microsoft Visual C++ framework packages, the signing certificate, a single zip of all of them, and `SHA256SUMS`.
2. Open Device Portal on your Xbox and add the package and its dependencies.
3. Open GabeBox from Dev Home, approve the QR code with Steam Guard, then choose **Install** or **Play** on a game.

Step-by-step instructions, including troubleshooting, are in the [install guide](docs/INSTALL.md).

## Storage

`D:` is the Xbox's internal Developer Mode storage. It appears as **Xbox Development Storage** in Big Picture, and GabeBox creates `D:\DevelopmentFiles\SteamLibrary` when it opens that library. USB drives can also hold a Steam library.

**Back up your Dev Mode data before resizing.** Changing the allocation can erase sideloaded apps, installed games and saves on the developer partition. If your current allocation has enough space, keep it.

1. In **Dev Home**, press the controller's **Menu** button and choose **Manage Dev Storage**.
2. Set an allocation large enough for your games plus Steam's temporary download and unpacking files. Select **Save** and follow the restart prompts. [Dev Mode setup guide](https://github.com/XboxEmulationHub/devmodewiki/blob/master/docs/xbox-setup/xbox-developer-mode-setup.mdx#configuration)
3. In GabeBox, open **Settings → Storage**, confirm **Xbox Development Storage** has enough free space, and select it as the default install location.

## Compatibility

GabeBox is tested on Xbox Series X (OS `26100.9691`). Games are covered one title and one Steam build at a time, so a game not listed here may not work yet. Dev Mode limits games to about 5 GB of memory (see [Limitations](#limitations)). Every release includes profiles for Slay the Spire 2, Spider-Man, Factorio and Hades.

| Game | Status on Xbox Series X |
| --- | --- |
| **Slay the Spire 2** | Playable. Menus, combat, controller input, save and reload, and return to the library work. Active combat averaged 59.97 FPS at 1920 × 1080. First-use stalls remain, and co-op multiplayer is untested. [Details](analysis/slay-the-spire-2-compatibility.md#coverage-status) |
| **Slay the Spire** | Stock **Play** continued a Cloud-restored run to floor 34 at 59.90 FPS (1920 × 1080). Combat and audio need a recheck on the current build. [Details](analysis/steam-ui-cloud-performance.md#xbox-acceptance) |
| **Marvel's Spider-Man Remastered** | Release builds prepare the game's world files on the console. A new game reaches the opening swing and rooftop tutorial, and a 4-minute open-world swing averaged 58.6 FPS (1280 × 720 internal, 1920 × 1080 output) with occasional pipeline-compile hitches. Some textures are low resolution. [Details](analysis/spider-man-compatibility.md#release-builds-prepare-the-world-overlays-on-the-xbox-december-5) |
| **Factorio** | Reaches gameplay at the crash site with the build-matched profile, averaging 58.97 FPS. Physical mouse input is unavailable, so play is limited to the controller. [Details](analysis/steam-compatibility.md#factorio-input-and-loader-trial) |
| **Hades** | Controller gameplay works with its build-matched profile, averaging 56.03 FPS with visible hitches. Not rechecked since a runtime reorganization. [Details](analysis/hades-compatibility.md) |
| **Stardew Valley** | Reached the title menu and averaged 59.97 FPS during outdoor movement on earlier builds. Not rechecked on current builds. [Details](analysis/big-picture-reliability.md#game-launches-and-returns) |

Progress on other titles is tracked in the [compatibility investigations](analysis/steam-compatibility.md). A title counts as supported only after gameplay, controller input, audio, save and reload, and return to the library are verified on a recorded game and runtime build.

## Limitations

**The 5 GB memory limit is the main constraint.** Xbox Developer Mode caps a game at about 5 GB of memory, shared between CPU and GPU, while the same console gives retail games far more. Large modern titles must fit inside that budget, so they need reduced texture and model detail, lower internal resolution or trimmed audio pools. Spider-Man, for example, renders at 1280 × 720 internally and runs with about 220 MiB of headroom. Titles that need more than 5 GB cannot run at full quality, whatever the compatibility layer does.

- **Experimental and per-game.** Coverage grows one title at a time; many Windows games do not launch yet. Unity titles and the DOS runtime for X-COM still need work, and 32-bit x86 titles such as Terraria need a shared 32-bit runtime.
- **Performance.** The goal is a sustained 60 FPS at 1080p. Hades, Spider-Man and Factorio currently fall short, and Slay the Spire 2 has first-use stalls. Games with their own frame caps or fixed resolutions keep them.
- **Series S and Xbox One.** Series S is unverified. Xbox One runs UWP apps in Developer Mode, so GabeBox can install there, but it is untested and its older CPU and GPU would lower game performance.
- **Mouse.** Dev Mode apps cannot read a physical Xbox mouse, so games are played with a controller. [Mouse input finding](analysis/xbox-mouse-input.md)
- **Steam Input and overlay.** Steam-owned controller remapping is untested, and the Play → overlay → Resume → Exit cycle is unverified on a physical controller.
- **Downloads.** Downloads run in the order queued, and each runs to completion.
- **Saves.** Steam Cloud backup and restore are verified for Slay the Spire, and Slay the Spire 2 saves persist locally. Upload to Steam Cloud is unchecked for other games, so test them before relying on them.
- **Store.** Purchases happen on Steam's phone app, PC client or website.
- **Developer Mode.** The console must stay in Developer Mode.

See all [open issues](https://github.com/clankur/GabeBox/issues?q=is%3Aissue+is%3Aopen) or the [Series X test ledger](analysis/big-picture-reliability.md).

## Support

To report a problem, open an [issue](https://github.com/clankur/GabeBox/issues). Please include the game's Steam AppID and build, your GabeBox package version, your Xbox model and OS build, and the first visible failure. The [diagnostic guide](docs/XBOX-DIAGNOSTICS.md) explains how to collect launch, input, render and frame-rate traces.

## Documentation

- [Install guide](docs/INSTALL.md)
- [Game launch guide](docs/GAME-LAUNCH.md)
- [Diagnostics](docs/XBOX-DIAGNOSTICS.md)
- [Steam client on Xbox](docs/STEAM-CORE.md)
- [Research and analysis](analysis/steam-client-audit.md)

## Building and contributing

GabeBox follows Proton's component-based approach: reusable runtime adapters in `runtime/`, per-game compatibility profiles in `profiles/`, Big Picture and sign-in UI in `ui/`, packaging in `build_tools/`, and console checks in `probe/` and `tools/`. To build from source, publish a release or contribute, see [Building and contributing](docs/BUILDING.md) and the [contributor guidance](AGENTS.md).

GabeBox is an independent community project built on Valve's Steam client and Microsoft's Xbox Developer Mode.
