# Football Manager 27 on iPhone Duo

**This independent fork is for FM27 only.** All credit for the original [GLaDiOS](https://github.com/GeekerwanLab/GLaDiOS) goes to **Geekerwan and the GLaDiOS contributors**. Their Mac runtime, Steam integration and on-device JIT made this project possible.

I wanted to play most of my season on my iPhone, then pick up the same career on my Steam Deck. After working through launch errors, missing match data and Steam Cloud sync, I can now save on either device and continue on the other. If you want to try it, you're welcome to build this fork and share what you find.

> [!IMPORTANT]
> **Build and sign your own IPA.** You'll also need to own the full [Football Manager 27 on Steam](https://store.steampowered.com/app/4530370/) (App ID `4530370`). The IPA contains the launcher and runtime. You download FM27 separately through your Steam account.

[Build the IPA](#build-your-own-ipa) · [AI build prompt](#prompt-for-your-ai-agent) · [Set up FM27](#set-up-fm27) · [Sync your career](#sync-your-career) · [Troubleshooting](#troubleshooting)

## What works

GLaDiOS runs the **Mac edition of FM27** locally on your iPhone. Your Steam Deck can be switched off while you play.

| Feature | What to expect |
| --- | --- |
| Career and matches | Start a career, load saves and play through match day. |
| Steam Cloud | Two-way career sync confirmed on iPhone and Steam Deck with [Build 25](https://github.com/kaellau/GLaDiOS/pull/5). The same Cloud rules cover Windows and macOS, but those pairings are unverified here. |
| Steam playtime | Playing time from the iPhone appeared on the Deck. The launcher records foreground play during disconnects and attempts to report it after reconnecting. |
| Touch and display | Flick vertically to scroll with momentum. Hold briefly before dragging a player. FM27 requests a fixed 1028 × 720 game view. |
| App switching | Returning to the game restores focus and restarts display updates. Save before switching apps because iOS can still end the session. |
| Files | Access careers, logos, face packs and other FM27 user files directly in the iPhone Files app. |

My setup is an **iPhone Duo and a Steam Deck**. Compatibility can change with the device, iOS version or an FM27 update.

## Build your own IPA

### On an Apple silicon Mac

Use the full version of Xcode 27 with the iPhoneOS 27 SDK and Metal Toolchain, native ARM64 Python 3.9 or later, Git and an internet connection. Build 25 used Xcode 27.2. The build script downloads and verifies the upstream GLaDiOS package and pinned dependencies.

```sh
git clone https://github.com/kaellau/GLaDiOS.git GLaDiOS-FM27
cd GLaDiOS-FM27
xcodebuild -version
xcrun --sdk iphoneos --show-sdk-version
xcrun metal --version
python3 -B Tools/Build/fm27_host.py
(cd outputs/fm27mac && shasum -a 256 -c SHA256SUMS)
```

Look for `GLaDiOS-1023-fm27mac.ipa: OK`. The [FM27 build script](Tools/Build/fm27_host.py) places the IPA in `outputs/fm27mac/` on your Mac. Sign it for your device before installation.

- **Missing Metal compiler?** Run `xcodebuild -downloadComponent MetalToolchain` and repeat the compiler check.
- **Building again?** Move the previous `outputs/fm27mac` folder somewhere safe first. The script refuses to overwrite it.
- **Using GitHub Actions?** In your own fork, edit [the FM27 workflow](.github/workflows/fm27-mac.yml). Change the `jobs.package.if` repository check from `kaellau/GLaDiOS` to your fork's exact `owner/repository`. Enable Actions and run **FM27 Mac Steam IPA** with an available Apple silicon runner that has Xcode 27.2. Make sure the runner label and `DEVELOPER_DIR` match your environment. Download the artifact and verify its checksum. Keep personal signing materials off the runner.

> [!TIP]
> If you choose an SDK 26 runner, select `rebuild_launcher` to include the FM27 Steam changes. The runtime-only option keeps the original launcher. An SDK 26 launcher may use a smaller compatibility window on iPhone Duo.

### Prompt for your AI agent

Copy this into a coding agent with terminal access to your Mac.

```text
Build the FM27 edition of GLaDiOS from https://github.com/kaellau/GLaDiOS
on my Apple silicon Mac. Use a clean checkout of main and report the commit.
Read README.md, AGENTS.md, Tools/Build/fm27_host.py and .github/workflows/fm27-mac.yml.

Check for full Xcode 27, iPhoneOS SDK 27, Metal, native ARM64 Python 3.9+
and Git. If outputs/fm27mac already exists, use a fresh checkout.
Build both the launcher and the Mac runtime from the repository root with
python3 -B Tools/Build/fm27_host.py

Keep dependency and certificate verification enabled. Verify the result
with shasum -a 256 -c SHA256SUMS inside outputs/fm27mac.

Give me the IPA path, SHA-256, SDK version and any failed checks.
Stop before personal signing, installation or publication. Do not request
passwords, signing keys, Steam credentials or device pairing files.
```

## Set up FM27

1. Sign and install your locally built IPA. Keep the JIT and memory helpers when signing. Follow the [deployment guide](Docs/部署.md) and [on-device JIT guide](Tools/Deploy/gladios-deploy/references/jit.md) for pairing and setup. Both guides are in Chinese.
2. In GLaDiOS, sign in to the Steam account that owns FM27. Refresh your library and open **Football Manager 27**.
3. Choose the **Mac** edition before installing. Let Steam finish the download and verification. Launch the game once to create the user folders.
4. Make a test save and quit FM27 normally. Back up any existing careers before enabling sync or changing your signing setup.

## Sync your career

In **GLaDiOS → Settings → Accounts**, enable **Steam Cloud saves**, then **Sync FM27 local careers**. The second switch defaults to off for each Steam account. It includes eligible `.fm` saves already in your local `games` folder.

**There is no separate Cloud tab to find on the iPhone.** GLaDiOS checks Steam Cloud before launch and after a normal exit. Downloaded careers appear in FM27's ordinary **Load Game → FM27** list.

### Check sync progress on Home

Select FM27 on the Home screen. Beside **Last played**, the cloud indicator shows **Checking cloud…**, **Uploading** or **Downloading** with the number of files completed during a transfer. **Cloud synced** shows the time GLaDiOS last verified that your saves matched. Wait for a new check after a session before switching devices.

If you see **Saves skipped**, look for names that differ only by capitalization. **Save conflict** means you should compare both copies before continuing. **Career sync off** means you should check both switches under Settings → Accounts.

### iPhone → Steam Deck

1. On iPhone, use **Save As** and give the career a distinct name such as `United-Round-01`.
2. Quit FM27 normally. Keep GLaDiOS open and connected while the upload finishes. You can [check your FM27 files on Steam](https://store.steampowered.com/account/remotestorageapp/?appid=4530370).
3. On the Deck, enable Steam Cloud for FM27 and wait for **Up to date**. Launch FM27 and load the career from Cloud.

### Steam Deck → iPhone

1. On the Deck, choose **Save As → Cloud**. For the first round trip, use a new name such as `United-Round-02`.
2. Exit FM27 and wait for Steam Cloud to show **Up to date**.
3. On the iPhone, launch FM27 from GLaDiOS while online. Open **Load Game → FM27** and check the in-game date before continuing.

> [!WARNING]
> Play on one device at a time. If both devices changed the same save, keep both copies and compare them before overwriting anything. Names that differ only by capitalization can collide on Windows. The launcher skips ambiguous pairs, so give each career a distinct name.

## Saves, logos and faces

Open **Files → On My iPhone → GLaDiOS → Sports Interactive → Football Manager 27**.

| Folder | Use |
| --- | --- |
| `games/` | Live career saves. Copy your important `.fm` files somewhere safe before updating or reinstalling. |
| `graphics/logos/` | Club and competition logo packs. |
| `graphics/faces/` | Player and staff face packs. |

Create the graphics subfolders if needed. Extract each pack with its folder structure and `config.xml` intact, then restart FM27. Graphics packs stay local. Install them separately on each device.

## What changed in this fork

| Problem | FM27 changes |
| --- | --- |
| Launch stopped at `BacktraceMacUnity` or JIT allocation | [The loader](Runtime/MacLab/DeckMacInspect.m) verifies the optional crash reporter without forcing it to preload. JIT sizing accounts for the libraries the game actually loads. |
| Missing skeletons, `pack.cat` or `locomotion.amd` | [Resource lookup](Runtime/MacLab/DeckFM27Data.h) finds simulation and animation data inside the verified Mac plug-in bundle. |
| Crash entering a match | [Match startup](Runtime/MacLab/DeckFM27Match.h) uses direct rendering by default, disables GPU skinning and resolves Unity plug-in aliases. Metal heap sizing and allocation now agree. |
| Hidden saves and graphics | [File handling](Runtime/MacLab/DeckFM27Files.h) exposes the live FM27 folder in Documents, backs up existing private data during migration and preserves conflicting folders. |
| Abrupt scrolling or a frozen screen after switching apps | [Touch handling](Runtime/MacLab/Adapters/DeckViewport.inc) adds momentum while retaining player dragging. The runtime restores focus and display updates on return. |
| Missing Steam time or saves | [Playtime reporting](App/Integration/DeckFM27Steam.swift) tracks foreground sessions. [Cloud routing](Tools/Build/fm27_steam.py) maps local Mac careers to Steam's shared `cloud/games` path. |
| HTTPS certificate errors | [Runtime packaging](Tools/MacLab/product.py) includes the missing certificate list. iOS still decides which certificates to trust. |

## Troubleshooting

- **Steam initialization warning inside FM27** — The game may look for the desktop Steam client. GLaDiOS uses its own signed-in Steam session for saves and playtime. Check the actual Cloud files before assuming sync failed.
- **A save is missing** — Confirm the Steam account, both switches and the filename on [Steam Remote Storage](https://store.steampowered.com/account/remotestorageapp/?appid=4530370). Check `games/` in Files and relaunch FM27 online. Keep your original save.
- **The game won't launch** — Check the JIT helper and pairing first. For missing resources, verify the Mac installation in GLaDiOS.
- **Need help?** Include your device, iOS version, build commit and steps to reproduce. Relevant logs are `bcd-log.txt`, `fm27-data.txt` and `FM27-Player-*.log`. Remove personal paths, account details, tokens and pairing information before sharing excerpts publicly.

## Credits and license

Thank you to **[Geekerwan and the GLaDiOS contributors](https://github.com/GeekerwanLab/GLaDiOS)** for the original project. This community fork focuses exclusively on FM27. Contributions, fixes and reports from other setups are welcome.

Includes work from BCD by thebcd69 (https://github.com/thebcd69/bcd-games)

[GLaDiOS license (GPLv3)](LICENSE) · [Additional terms and exceptions](legal/README.md) · [Third-party notices](THIRD-PARTY-NOTICES.md) · [Modification history](MODIFICATIONS.md)
