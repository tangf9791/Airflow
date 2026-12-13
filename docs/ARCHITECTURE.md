# Airflow Architecture

Airflow bridges **system-native AirPlay screen mirroring** with a **lightweight macOS input/clipboard companion** (`Airflow Link`) so Windows becomes a low-latency wireless display + KVM surface for MacBooks and iPads without installing any screen-capture agent on Apple devices.

## Dual-Channel Design

```text
  macOS / iPad                           Windows PC (Airflow.exe)
  ────────────                           ────────────────────────
  Native AirPlay Sender  ──(mDNS _airplay._tcp + RTP H.264/H.265)──▶  uxplay.exe (embedded GstD3D11/12)
                                                                            ▲
  Airflow Companion.app  ◀─(TCP 24810 JSON-line + _airflow-link._tcp)──────┤ AirflowLinkServer
  (NWBrowser + CGEvent)    mouse_delta / key / clipboard / 3s RTT ping      └─ GlobalHotkeyHook / GlobalMouseHook
```

- **Video Channel**: Delegates 100% to Apple AirPlay received by bundled `uxplay.exe`, embedded into Airflow's frameless Qt host via `SetParent` + `GetClientRect` sizing (`fullscreen` / `fit` / `native`).
- **Control & Clipboard Channel**: Custom low-latency JSON-line TCP bridge (`link_protocol.py` / `airflow_link.py`) with 6-digit pairing authentication, mDNS auto-discovery (`_airflow-link._tcp`), fractional-accumulator relative mouse forwarding (`mouse_delta`), stateful modifier tracking (`_held_vks`), and bidirectional clipboard sync.

## Module Map

| File | Responsibility |
| --- | --- |
| `main.py` | Qt GUI host (`ReceiverWindow`), async startup orchestration (`_StartupWorker`), self-diagnosing live health dashboard, sleep/wake recovery, port auto-recovery, overlay & tray |
| `i18n.py` | Lightweight bilingual localization (`auto` / `zh` / `en`) across Qt UI, tray, overlay, and status messages |
| `win32_hooks.py` | Win32 ctypes bindings, `is_window_owned_by_us`, `embed_sdl_window`, `_SystemCursorHider`, `GlobalHotkeyHook`, `GlobalMouseHook` |
| `runtime_ops.py` | `--onedir` fast `uxplay` resolution, persistent `GST_REGISTRY`, surgical per-port Hyper-V/WSL avoidance (`choose_uxplay_ports`), live `run_health_check()` (`dns-sd` + TCP probe + multicast route check), Windows Firewall & Bonjour guards |
| `config.py` | `Settings` dataclass, `%APPDATA%\Airflow\config.json` persistence, bilingual option tables, validation & autostart registry management |
| `settings_dialog.py` | Bilingual tabbed dark Qt settings UI + background thread helper `_BgTask` for network diagnostics/tuning |
| `airflow_link.py` | Multi-threaded `TCP_NODELAY` server, 250Hz relative delta coalescing, pairing auth, Mac AirPlay visibility telemetry (`airplay_scan`), and Bonjour `_airflow-link._tcp` advertiser |
| `link_protocol.py` | JSON-line framing + Windows `vkCode` to macOS `CGKeyCode` presets (`mac_physical`, `win_habit`, `passthrough`) |
| `lanshare.py` | Bilingual read-only LAN HTTP server serving `.dmg` one-click download, 6-digit pairing token card, and terminal fallback |
| `netutil.py` / `netopt.py` / `netdiag.py` | Physical LAN interface selector (filtering FlClash/Tailscale/WSL/Hyper-V), P50/P95/P99 latency probe, NIC/AFD UDP tuning, diagnostics |
| `mac/AirflowCompanion.swift` | Zero-dependency Swift/AppKit/Network/Quartz menu-bar app: `NWBrowser` discovery + `_airplay._tcp` visibility scan, GUI pairing dialog, LaunchAgent toggle, zero-suppression `CGEvent` injection |
| `installer/Airflow.iss` | Inno Setup 6 Windows installer packaging PyInstaller `--onedir` output |

## CI/CD Release Pipeline

- `.github/workflows/ci.yml`: Runs `py_compile` + `pytest -v` (`QT_QPA_PLATFORM=offscreen`) on `windows-latest` and compiles the Universal (`arm64` + `x86_64`) `Airflow Companion.app` + `Airflow-Companion-universal.dmg` on `macos-latest`.
- `.github/workflows/release.yml`: Triggered on `v*` git tags — builds the signed ad-hoc Universal `.dmg` first, bundles it inside the Windows `--onedir` PyInstaller build (both Inno Setup `-setup.exe` and `-portable.zip`), and publishes all artifacts to GitHub Releases.
