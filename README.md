<p align="center">
  <img src="app_icon.png" alt="Airflow Icon" width="128" />
</p>

<h1 align="center">Airflow</h1>

<p align="center">
  <b>Turn your Windows PC into a native AirPlay display + wireless Mac KVM.</b><br/>
  Zero Mac screen-capture agent required · Built-in low-latency keyboard/mouse &amp; clipboard sync · Free &amp; Open Source (MIT)
</p>

<p align="center">
  <a href="README.md">English</a> | <a href="README.zh-CN.md">简体中文</a>
</p>

---

## Why Airflow?

Many people work across both a **Windows desktop** and a **MacBook / iPad**, yet end up either buying extra capture cards/dongles or dedicating their main Windows monitor solely to a separate input source.

Airflow opens macOS/iPadOS **native AirPlay mirroring** right inside a clean Windows window (or fullscreen monitor) and pairs it with **Airflow Companion** — a tiny native Swift menu-bar helper on macOS — so you can seamlessly control Mac with your Windows keyboard & mouse and share clipboards, while switching back to Windows with a single hotkey.

| Feature | Airflow (v3.1) | Generic AirPlay Receivers | Parsec / Sunshine | Standalone Software KVM |
| --- | --- | --- | --- | --- |
| **Mac Screen Capture App** | Not needed (100% Native AirPlay) | Not needed | Requires host server | Does not mirror video |
| **Keyboard & Mouse Back-Control** | Built-in (`F4` toggle, 250Hz delta) | None | Built-in | Requires separate setup |
| **Two-Way Clipboard Sync** | Automatic | None | Partial | Supported |
| **Keymap Presets (Windows → Mac)** | `Alt→⌘ / Win→⌥ / Ctrl→⌃` + more | N/A | Manual | Manual |
| **Hyper-V / WSL Port Conflict Guard** | Automatic pre-flight + recovery | Often black-screens | N/A | N/A |
| **Price & License** | **Free & Open Source (MIT)** | Usually Paid ($15–$40) | Freemium / Closed | Varies |

---

## v3.1.0 Highlights

- **Smart Hyper-V / WSL Port Avoidance**: Probes TCP `7000/7001/7100` & UDP `6000/6001/7011` at startup and auto-switches away from Windows `excludedportrange` reservations (fixing post-reboot black screens on Hyper-V/WSL machines).
- **Full ZH / EN Bilingual Experience**: Follows OS language automatically (`Auto` / `简体中文` / `English`) across Windows UI, tray menu, status overlay, LAN sharing web page, and `Airflow Companion.app`.
- **Clean Architecture (Deskflow Removed)**: Dropped legacy third-party KVM bundles for a smaller footprint and zero-confusion setup powered natively by `Airflow Companion`.
- **Lower-Latency D3D11 Default & Sub-Second Startup**: `--onedir` distribution with async Bonjour/firewall initialization and `d3d11videosink` by default.
- **Safety & Reliability Guards**: Real-time macOS Accessibility (`AXIsProcessTrusted`) status handshake, matched-only hook key releases + `release_all` on exit (zero stuck keys), stream-gated capture protection, and mDNS sleep/wake recovery.

---

## 3-Step Quick Start

### 1. Install Airflow on Windows

Download from [Releases](https://github.com/tangf9791/Airflow/releases):
- **Recommended**: `Airflow-v*-win64-setup.exe` (Windows Installer)
- **Portable**: `Airflow-v*-win64-portable.zip` (extract and run `Airflow.exe`)

On first launch, Airflow silently installs Apple Bonjour (accept the UAC prompt) and adds Windows Firewall inbound rules for `uxplay` and `Airflow Link`.

### 2. Mirror from Mac or iPad

Open **Control Center → Screen Mirroring** on your MacBook or iPad and choose **`iPad-Screen`** (customizable in Settings `F1`).

### 3. *(Optional)* Control Mac with Your Windows Keyboard & Mouse

1. Download **`Airflow-Companion-universal.dmg`** from [Releases](https://github.com/tangf9791/Airflow/releases) — or press **F3** in Airflow to open the LAN download & pairing page.
2. Drag **Airflow Companion** into **Applications** and launch it.
   > First launch note: if macOS warns about an unidentified developer (ad-hoc signed), go to **System Settings → Privacy & Security** and click **Open Anyway** once.
3. It auto-discovers your Windows PC via Bonjour (`_airflow-link._tcp`). Enter the **6-digit pairing code** shown in Airflow and grant **Accessibility** + **Local Network** permissions when prompted.
4. Once AirPlay is streaming, click the video window or press **F4** to control macOS (press **F4** again or `Alt+Tab` to return to Windows).

---

## Keyboard Shortcuts

| Shortcut | Action |
| --- | --- |
| **F1** | Open Settings (`Video` / `Display` / `Mac Control` / `General` & Language) |
| **F2** | Cycle presentation mode (`Fullscreen Stretch` ↔ `Aspect Fit` ↔ `Extended 1:1`) |
| **F3** | Copy LAN Companion download & pairing URL |
| **F4** | Toggle Mac keyboard & mouse control *(configurable: Right Ctrl / Right Alt / etc.)* |
| **F5** | Restart AirPlay receiver |
| **ESC / Q** | Quit Airflow cleanly and restore cursor / held keys |

---

## Troubleshooting

- **Mac/iPad cannot discover Airflow on LAN**:
  - Ensure both devices share the same subnet/Wi-Fi.
  - If you run proxy/VPN TUN software (e.g., FlClash, Clash Verge, Tailscale), bypass LAN CIDR (`192.168.0.0/16`, `10.0.0.0/8`), multicast (`224.0.0.0/4`), and `*.local`.
  - Right-click the tray icon → **Refresh AirPlay (Restart Bonjour)**.
- **Screen connects ("Streaming") but stays black after Windows reboot**:
  - Windows Hyper-V / WSL sometimes reserves TCP `7100`. Airflow v3.1.0 automatically detects excluded ports before launch and falls back to an available `-p <base>` range.
- **Accessibility checked on Mac but clicks/keys do nothing**:
  - After replacing `Airflow Companion.app`, macOS TCC can keep a stale signature grant. In **System Settings → Privacy & Security → Accessibility**, select `Airflow Companion`, click **`-`** to remove it, then click **`+`** to re-add it.
- **Logs**: Windows `%TEMP%\Airflow.log` · macOS `/tmp/airflow-companion.log`.

---

## Roadmap

- **v4.0 (Planned)**: Optional ultra-low-latency direct capture channel (`ScreenCaptureKit` + `VideoToolbox` hardware H.265/HEVC over UDP) directly inside `Airflow Companion` as an opt-in "Turbo Mode" alongside zero-install AirPlay.

---

## Documentation & Credits

- Architecture & CI/CD: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Building from source: [DEVELOPING.md](DEVELOPING.md)
- Changelog: [CHANGELOG.md](CHANGELOG.md)
- License: [MIT](LICENSE)
- Credits: [UxPlay](https://github.com/FDH2/UxPlay) (GPL-3.0), [yztshh/Uxplay-airplay](https://github.com/yztshh/Uxplay-airplay)
