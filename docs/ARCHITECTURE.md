# Airseam Architecture

Airseam bridges **system-native AirPlay screen mirroring** with a **lightweight macOS input/clipboard companion** (`Airseam Link`) so Windows becomes a wireless display + KVM control surface for MacBooks and iPads without installing any screen-capture daemon or Screen Recording permission on macOS.

## Dual-Channel Design

```text
  macOS / iPad                           Windows PC (Airseam.exe)
  ────────────                           ────────────────────────
  Native AirPlay Sender  ──(mDNS _airplay._tcp + RTP H.264/H.265)──▶  uxplay.exe (embedded GstD3D11/12)
                                                                             ▲
  Airseam Companion.app  ◀─(TCP 24810 JSON-line + _airseam-link._tcp)──────┤ AirseamLinkServer
  (NWBrowser + CGEvent)    mouse_delta / key / clipboard / 3s RTT ping      └─ GlobalHotkeyHook / GlobalMouseHook
```

- **Video Channel**: Delegates 100% to Apple AirPlay received by bundled `uxplay.exe`, embedded into Airseam's frameless Qt host via `SetParent` + `GetClientRect` sizing (`fullscreen` / `fit` / `native`). Requesting `1080p` high quality emits `1920x1088` so Apple devices prefer lower-latency H.265 over H.264.
- **Control & Clipboard Channel**: Custom low-latency JSON-line TCP bridge (`link_protocol.py` / `airseam_link.py`) with 6-digit pairing authentication, mDNS auto-discovery (`_airseam-link._tcp`), coalesced relative mouse forwarding (`mouse_delta`), stateful modifier tracking (`_held_vks`), and password-manager-safe bidirectional clipboard sync.

## Module Map

| File | Responsibility |
| --- | --- |
| `main.py` | Qt GUI host (`ReceiverWindow`), async startup orchestration (`_StartupWorker`), on-demand `WH_MOUSE_LL` gating, self-diagnosing live health dashboard, sleep/wake recovery, port auto-recovery, overlay & tray |
| `i18n.py` | Lightweight bilingual localization (`auto` / `zh` / `en`) across Qt UI, tray, overlay, and status messages |
| `win32_hooks.py` | Win32 ctypes bindings, `is_window_owned_by_us`, `embed_sdl_window`, `_SystemCursorHider`, `GlobalHotkeyHook`, `GlobalMouseHook`, concealed clipboard format check |
| `runtime_ops.py` | `--onedir` fast `uxplay` resolution, persistent `GST_REGISTRY`, surgical per-port Hyper-V/WSL avoidance (`choose_uxplay_ports`), live `run_health_check()` (`dns-sd` + `netstat` + multicast route check), 1-click Bonjour `1067` / `224.0.0.251/32` pin repair |
| `config.py` | `Settings` dataclass, `%APPDATA%\Airseam\config.json` persistence (auto-migrating legacy `Airflow`), bilingual option tables, validation & autostart registry management |
| `settings_dialog.py` | Bilingual tabbed dark Qt settings UI + background thread helper `_BgTask` for network diagnostics/tuning |
| `airseam_link.py` | Multi-threaded `TCP_NODELAY` server, 333Hz relative delta coalescing, pairing auth, Mac AirPlay visibility telemetry (`airplay_scan`), and Bonjour `_airseam-link._tcp` advertiser |
| `link_protocol.py` | JSON-line framing, Windows `vkCode` to macOS `CGKeyCode` presets (`mac_physical`, `win_habit`, `passthrough`), concealed clipboard marker matcher |
| `lanshare.py` | Bilingual read-only LAN HTTP server serving `.dmg` one-click download, 6-digit pairing token card, and terminal fallback |
| `netutil.py` / `netopt.py` / `netdiag.py` | Non-blocking cached LAN IP selector (filtering FlClash/Tailscale/WSL/Hyper-V), P50/P95/P99 latency probe, TCP Quick-ACK (`TcpAckFrequency=1`) & NIC tuning, diagnostics |
| `mac/AirseamCompanion.swift` | Zero-dependency Swift/AppKit/Network/Quartz menu-bar app: `NWBrowser` discovery + `_airplay._tcp` visibility scan, GUI pairing dialog, LaunchAgent toggle, `org.nspasteboard.ConcealedType` filter, zero-suppression `CGEvent` injection |
| `installer/Airseam.iss` | Inno Setup 6 Windows installer packaging PyInstaller `--onedir` output |

## CI/CD Release Pipeline

- `.github/workflows/ci.yml`: Runs `py_compile` + `pytest -v` (`QT_QPA_PLATFORM=offscreen`) on `windows-latest` and compiles the Universal (`arm64` + `x86_64`) `Airseam Companion.app` + `Airseam-Companion-universal.dmg` on `macos-latest`.
- `.github/workflows/release.yml`: Triggered on `v*` git tags — builds the Universal `.dmg` first, bundles it inside the Windows `--onedir` PyInstaller build (both Inno Setup `-setup.exe` and `-portable.zip`), and publishes all artifacts to GitHub Releases under GPL-3.0.
