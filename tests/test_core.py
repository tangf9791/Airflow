# -*- coding: utf-8 -*-
"""Core unit & smoke tests for Airseam."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import socket  # noqa: E402
import time  # noqa: E402

import pytest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

import airseam_link  # noqa: E402
import config  # noqa: E402
import i18n  # noqa: E402
import lanshare  # noqa: E402
import link_protocol  # noqa: E402
import main as airseam_main  # noqa: E402
import netopt  # noqa: E402
import netutil  # noqa: E402
import runtime_ops  # noqa: E402
from settings_dialog import SettingsDialog  # noqa: E402
from tools import stream_stats  # noqa: E402


@pytest.fixture(autouse=True)
def _default_test_lang():
    prev = i18n.current_lang()
    i18n.set_language("zh")
    try:
        yield
    finally:
        i18n.set_language(prev)


_APP: QApplication | None = None


def _qapp() -> QApplication:
    global _APP
    if _APP is None:
        _APP = QApplication.instance() or QApplication([])
    return _APP


def test_is_lan_ipv4():
    assert netutil.is_lan_ipv4("192.168.10.40") is True
    assert netutil.is_lan_ipv4("10.0.0.5") is True
    assert netutil.is_lan_ipv4("172.16.1.2") is True

    for bad in (
        "198.18.0.1",
        "198.19.255.1",
        "100.84.49.77",
        "169.254.160.18",
        "127.0.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "",
        "invalid",
    ):
        assert netutil.is_lan_ipv4(bad) is False


def test_virtual_adapter_and_pick_best_adapter():
    assert netutil._is_virtual_adapter("FlClash", "Meta Tunnel") is True
    assert netutil._is_virtual_adapter("Tailscale", "Tailscale Tunnel") is True
    assert netutil._is_virtual_adapter("vEthernet (WSL (Hyper-V firewall))", "Hyper-V") is True
    assert netutil._is_virtual_adapter("Ethernet", "Realtek Gaming 2.5GbE Family Controller") is False

    rows = [
        {
            "Name": "FlClash",
            "InterfaceDescription": "Meta Tunnel",
            "Physical": False,
            "IPv4": "198.18.0.1",
            "Gateway": "",
            "Metric": 5,
        },
        {
            "Name": "Tailscale",
            "InterfaceDescription": "Tailscale Tunnel",
            "Physical": False,
            "IPv4": "100.84.49.77",
            "Gateway": "",
            "Metric": 10,
        },
        {
            "Name": "vEthernet (Default Switch)",
            "InterfaceDescription": "Hyper-V Virtual Ethernet Adapter",
            "Physical": False,
            "IPv4": "172.18.128.1",
            "Gateway": "",
            "Metric": 5000,
        },
        {
            "Name": "Ethernet",
            "InterfaceDescription": "Realtek Gaming 2.5GbE Family Controller",
            "Physical": True,
            "IPv4": "192.168.10.40",
            "Gateway": "192.168.10.1",
            "Metric": 281,
        },
    ]
    best = netutil._pick_best_adapter(rows)
    assert best == {
        "adapter": "Ethernet",
        "ip": "192.168.10.40",
        "gateway": "192.168.10.1",
    }


def test_config_sanitize_and_load(tmp_path, monkeypatch):
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(
        json.dumps(
            {
                "device_name": "   ",
                "video_sink": "invalid_sink",
                "fps": True,
                "monitor_index": True,
                "last_ip": "198.18.0.1",
                "video_size": "2560x1440",
                "video_quality": "high",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", cfg_file)
    monkeypatch.setattr(config, "is_autostart_enabled", lambda: False)
    monkeypatch.setattr(config, "_migrate_old_config", lambda: None)
    monkeypatch.setattr(config, "_cleanup_old_autostart", lambda: None)

    s = config.load_settings()
    assert s.device_name == "iPad-Screen"
    assert s.video_sink == "d3d11videosink"
    assert s.fps == 60
    assert s.monitor_index == 0
    assert s.last_ip == ""
    assert s.video_size == "2560x1440"
    assert s.video_quality == "high"


def test_settings_dialog_preserves_metadata():
    _qapp()
    s = config.Settings(
        language="en",
        last_ip="192.168.10.40",
        last_client_ip="192.168.10.68",
        last_client_mac="22:51:05:E8:DA:6E",
        window_rect=[120, 90, 1600, 900],
        video_size="2560x1440",
        video_quality="high",
        fps=120,
    )
    dlg = SettingsDialog(s, is_streaming=False)
    try:
        assert dlg.lang_combo.currentData() == "en"
        res = dlg.result_settings()
        assert res.language == "en"
        assert res.last_ip == "192.168.10.40"
        assert res.last_client_ip == "192.168.10.68"
        assert res.last_client_mac == "22:51:05:E8:DA:6E"
        assert res.window_rect == [120, 90, 1600, 900]
        assert res.video_size == "2560x1440"
        assert res.fps == 120
    finally:
        dlg.close()


def test_parse_firewall_rule_ok():
    exe = r"C:\Users\admin\AppData\Local\Airseam\uxplay\uxplay.exe"
    en_verbose = f"""
Rule Name:                            Airseam uxplay
Enabled:                              Yes
Direction:                            In
Program:                              {exe}
Action:                               Allow
"""
    zh_verbose = f"""
规则名称:                             Airseam uxplay
已启用:                               是
方向:                                 入
程序:                                 {exe}
操作:                                 允许
"""
    non_verbose = """
Rule Name:                            Airseam uxplay
Enabled:                              Yes
Action:                               Allow
"""
    disabled_rule = en_verbose.replace("Yes", "No")
    wrong_path = en_verbose.replace(exe, r"C:\Temp\_MEI1234\uxplay.exe")

    assert airseam_main._parse_firewall_rule_ok(en_verbose, exe) is True
    assert airseam_main._parse_firewall_rule_ok(zh_verbose, exe) is True
    assert airseam_main._parse_firewall_rule_ok(non_verbose, exe) is False
    assert airseam_main._parse_firewall_rule_ok(disabled_rule, exe) is False
    assert airseam_main._parse_firewall_rule_ok(wrong_path, exe) is False


def test_compute_video_rect():
    calc = airseam_main.ReceiverWindow._compute_video_rect
    assert calc(2560, 1440, "fullscreen", (1920, 1080)) == (0, 0, 2560, 1440)
    assert calc(2560, 1440, "fit", (1920, 1200)) == (128, 0, 2304, 1440)
    assert calc(2560, 1440, "native", (1920, 1080)) == (320, 180, 1920, 1080)
    assert calc(2560, 1440, "native", (2560, 1440)) == (0, 0, 2560, 1440)


def test_uxplay_output_connect_disconnect_and_dnssd(tmp_path, monkeypatch):
    _qapp()
    monkeypatch.setattr(airseam_main, "save_settings", lambda _s: None)
    s = config.Settings(connect_sound=False, tray_enabled=False, status_overlay=False)
    win = airseam_main.ReceiverWindow(s, no_uxplay=True)
    try:
        class FakeProc:
            def __init__(self, text: str):
                self._data = text.encode("utf-8")

            def readAllStandardOutput(self):
                return self._data

        win._on_uxplay_output(
            FakeProc(
                "connection request from MT's MacBook Air (Mac16,12) "
                "with deviceID = 22:51:05:e8:da:6e\n"
                "Remote: 192.168.10.241\n"
                "Begin streaming to GStreamer video pipeline"
            )
        )
        assert win._connected is True
        assert win._client_type == "mac"
        assert win._settings.last_client_mac == "22:51:05:E8:DA:6E"
        assert win._settings.last_client_ip == "192.168.10.241"

        win._on_uxplay_output(FakeProc("Connection closed on socket 2064"))
        assert win._connected is False
        assert win._child_hwnd == 0
        assert "等待 iPad 投屏连接" in win._status.text()

        win._on_uxplay_output(
            FakeProc("*** ERROR: dnssd_register_raop failed with error code -65563")
        )
        assert win._bonjour_ok is False
        assert "AirPlay 广播注册失败" in win._status.text()
    finally:
        win._shutting_down = True
        win._overlay.close()
        win.close()


def test_diagnose_link_streaming_flag(monkeypatch):
    monkeypatch.setattr(netopt, "default_gateway", lambda: "192.168.10.1")
    monkeypatch.setattr(netopt, "detect_vpn_conflicts", lambda: [])
    monkeypatch.setattr(
        netopt,
        "ping_quality",
        lambda ip, count=20: {
            "ok": True,
            "ip": ip,
            "min": 1.0,
            "avg": 2.0,
            "p50": 2.0,
            "p95": 3.0,
            "p99": 3.0,
            "max": 3.0,
            "jitter_p95": 1.0,
            "sent": count,
            "lost": 0,
            "loss": 0.0,
        },
    )
    idle = netopt.diagnose_link("192.168.10.241", streaming=False)
    assert idle["streaming"] is False
    assert "投屏过程中测量" not in netopt.format_link(idle)
    assert "P95 3.0" in netopt.format_link(idle)

    busy = netopt.diagnose_link("192.168.10.241", streaming=True)
    assert busy["streaming"] is True
    assert "投屏过程中测量" in netopt.format_link(busy)


def test_uxplay_args_negotiation_and_telemetry():
    s120 = config.Settings(
        video_size="2560x1440",
        video_quality="high",
        fps=120,
        fps_telemetry=True,
    )
    args120 = s120.uxplay_args()
    assert "-s" in args120
    assert args120[args120.index("-s") + 1] == "2560x1440@120"
    assert "-fps" in args120
    assert args120[args120.index("-fps") + 1] == "120"
    assert "-nofreeze" in args120
    assert "-FPSdata" in args120

    s30 = config.Settings(
        video_size="2560x1440",
        fps=30,
        fps_telemetry=False,
    )
    args30 = s30.uxplay_args()
    assert args30[args30.index("-s") + 1] == "2560x1440"
    assert "-fps" not in args30
    assert "-FPSdata" not in args30
    assert "-nofreeze" in args30


def test_classify_uxplay_fps_telemetry():
    e1 = airseam_main._classify_uxplay_event("video stream rate: 119.8 fps")
    assert e1["fps"] == 119.8
    assert e1["is_fps_only"] is True

    e2 = airseam_main._classify_uxplay_event("FPS: 60.0")
    assert e2["fps"] == 60.0
    assert e2["is_fps_only"] is True

    e3 = airseam_main._classify_uxplay_event(
        "Begin streaming to GStreamer video pipeline\nFPS: 120.0"
    )
    assert e3["fps"] == 120.0
    assert e3["connected"] is True
    assert e3["is_fps_only"] is False


def test_percentile_and_vpn_hint():
    vals = [1.0, 2.0, 3.0, 4.0, 10.0]
    assert netopt._percentile(vals, 50.0) == 3.0
    assert netopt._percentile(vals, 95.0) == pytest.approx(8.8)
    assert netopt._percentile([], 95.0) == 0.0

    text = netopt.format_link(
        {
            "gateway": {"ok": True, "min": 1.0, "avg": 1.5, "p95": 2.0, "max": 2.5, "jitter_p95": 0.5, "loss": 0.0},
            "mac_ip": "192.168.10.241",
            "mac": {"ok": True, "min": 1.5, "avg": 2.5, "p95": 5.0, "max": 8.0, "jitter_p95": 2.5, "loss": 0.0},
            "vpn_conflicts": ["FlClash（Meta Tunnel）持有组播路由 224.0.0.0/4"],
            "streaming": False,
        }
    )
    assert "FlClash" in text
    assert "224.0.0.0/4" in text


def test_log_rotation(tmp_path, monkeypatch):
    log_path = tmp_path / "Airseam.log"
    old_path = tmp_path / "Airseam.log.old"
    log_path.write_bytes(b"x" * (airseam_main._MAX_LOG_BYTES + 10))
    monkeypatch.setattr(airseam_main, "LOG_FILE", log_path)

    airseam_main.log("rotated check")
    assert old_path.is_file()
    assert log_path.is_file()
    assert "rotated check" in log_path.read_text(encoding="utf-8")


_SAMPLE_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
\t<key>encoderCurrentFPS</key>
\t<integer>60</integer>
\t<key>sentFramesAvg</key>
\t<integer>58</integer>
\t<key>submitSurfaceFPS</key>
\t<integer>54</integer>
\t<key>rttAvg</key>
\t<integer>22</integer>
\t<key>lossAvg</key>
\t<real>0.0011647345</real>
\t<key>txUsageAvg</key>
\t<real>1345389.0</real>
\t<key>txCapacityAvg</key>
\t<real>22767792.0</real>
\t<key>encoderDropFPS</key>
\t<integer>0</integer>
</dict>
</plist>"""


def test_parse_fps_plist_and_chunked_uxplay_output(monkeypatch):
    parsed = airseam_main._parse_fps_plist(_SAMPLE_PLIST)
    assert parsed is not None
    assert parsed["encoder_fps"] == 60.0
    assert parsed["sent_fps"] == 58.0
    assert parsed["rtt_ms"] == 22
    assert parsed["tx_mbps"] == pytest.approx(10.763112, rel=1e-3)

    _qapp()
    logged: list[str] = []
    monkeypatch.setattr(airseam_main, "log", lambda msg: logged.append(msg))
    monkeypatch.setattr(airseam_main, "save_settings", lambda _s: None)

    s = config.Settings(connect_sound=False, tray_enabled=False, status_overlay=False, link_enabled=False)
    win = airseam_main.ReceiverWindow(s, no_uxplay=True)
    try:
        class FakeProc:
            def __init__(self, text: str):
                self._data = text.encode("utf-8")

            def readAllStandardOutput(self):
                return self._data

        half = len(_SAMPLE_PLIST) // 2
        win._on_uxplay_output(FakeProc(_SAMPLE_PLIST[:half]))
        win._on_uxplay_output(FakeProc(_SAMPLE_PLIST[half:]))
        assert win._live_fps == 58.0
        assert win._live_rtt_ms == 22
        assert any("telemetry: sent=58/60fps rtt=22ms" in m for m in logged)
        assert not any("<?xml" in m or "<plist" in m for m in logged)
    finally:
        win._shutting_down = True
        win._link.stop()
        win._overlay.close()
        win.close()


def test_link_protocol_mapping_and_normalize():
    # A -> 0x00, C -> 0x08
    assert link_protocol.map_vk_to_mac(0x41) == 0x00
    assert link_protocol.map_vk_to_mac(0x43) == 0x08
    # Ctrl -> Control (0x3B), Win -> Command (0x37)
    assert link_protocol.map_vk_to_mac(0x11, swap_ctrl_cmd=False) == 0x3B
    assert link_protocol.map_vk_to_mac(0x5B, swap_ctrl_cmd=False) == 0x37
    # Swapped
    assert link_protocol.map_vk_to_mac(0x11, swap_ctrl_cmd=True) == 0x37
    assert link_protocol.map_vk_to_mac(0x5B, swap_ctrl_cmd=True) == 0x3B

    assert link_protocol.normalize_point(320, 180, 320, 180, 1920, 1080) == (0.0, 0.0)
    pt = link_protocol.normalize_point(1280, 720, 320, 180, 1920, 1080)
    assert pt == pytest.approx((0.5, 0.5))
    assert link_protocol.normalize_point(100, 100, 320, 180, 1920, 1080) is None


def test_airseam_link_server_roundtrip():
    app = _qapp()
    srv = airseam_link.AirseamLinkServer()
    connected_events: list[tuple[bool, str]] = []
    clips: list[str] = []
    rtts: list[float] = []
    srv.connected_changed.connect(lambda c, p: connected_events.append((c, p)))
    srv.clipboard_received.connect(lambda t: clips.append(t))
    srv.rtt_updated.connect(lambda r: rtts.append(r))

    ok, _ = srv.start(port=0, token="123456")
    assert ok and srv.port > 0

    cli = socket.create_connection(("127.0.0.1", srv.port), timeout=3.0)
    try:
        cli.settimeout(3.0)
        cli.sendall(link_protocol.encode_msg({
            "type": "hello",
            "version": 1,
            "token": "123456",
            "deviceName": "TestMac",
        }))
        welcome_line = cli.makefile("rb").readline()
        welcome = link_protocol.decode_msg(welcome_line)
        assert welcome is not None and welcome["type"] == "welcome"

        deadline = time.monotonic() + 2.0
        while not srv.is_connected and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)
        assert srv.is_connected is True

        srv._last_move_ts = 0.0
        srv.send_mouse_move(0.25, 0.75)
        srv.send_mouse_button("left", True, 0.25, 0.75)
        srv.send_mouse_scroll(0, -40)
        srv.send_key(0x43, True, ["ctrl"], swap_ctrl_cmd=True)
        srv.send_clipboard("from-win")

        received: list[dict] = []
        f = cli.makefile("rb")
        while len(received) < 5:
            msg = link_protocol.decode_msg(f.readline())
            if msg:
                received.append(msg)
        types = [m["type"] for m in received]
        assert types == ["mouse_move", "mouse_btn", "mouse_scroll", "key", "clipboard"]
        assert received[3]["code"] == 0x08 and received[3]["mods"] == ["cmd"]
        assert received[4]["text"] == "from-win"

        # Mac -> Win clipboard + ping/pong RTT
        cli.sendall(link_protocol.encode_msg({"type": "clipboard", "text": "from-mac"}))
        cli.sendall(link_protocol.encode_msg({"type": "pong", "ts": time.monotonic() - 0.005}))
        deadline = time.monotonic() + 2.0
        while (not clips or not rtts) and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)
        assert clips == ["from-mac"]
        assert len(rtts) >= 1 and rtts[0] >= 0.0
    finally:
        cli.close()
        srv.stop()


def test_companion_script_and_stream_stats(monkeypatch):
    monkeypatch.setattr(lanshare, "cached_local_ip", lambda: "192.168.10.40")
    sh = lanshare.build_companion_script(share_port=8123, link_port=24810, link_token="654321")
    assert sh is not None
    assert 'PC_IP="192.168.10.40"' in sh
    assert 'SHARE_PORT="8123"' in sh
    assert 'LINK_PORT="24810"' in sh
    assert 'LINK_TOKEN="654321"' in sh
    assert "__AIRSEAM_SHARE_PORT__" not in sh
    assert "__AIRSEAM_LINK_PORT__" not in sh
    assert "__AIRSEAM_LINK_TOKEN__" not in sh
    assert "__AIRSEAM_PC_HOST__" not in sh
    assert "NSLocalNetworkUsageDescription" in sh
    assert "codesign --force --deep --sign -" in sh

    swift_src = runtime_ops.mac_asset_text("AirseamCompanion.swift")
    assert swift_src is not None and "AirseamCompanionApp" in swift_src

    log_blob = "[2026-12-12 18:02:11] uxplay: " + _SAMPLE_PLIST + "\n[2026-12-12 18:05:00] telemetry: sent=118/120fps rtt=12ms loss=0.000% tx=18.2/190Mbps\n"
    samples = stream_stats.extract_telemetry_samples(log_blob)
    assert len(samples) == 2
    summary = stream_stats.summarize_samples(samples)
    assert "样本数：2 条" in summary
    assert "120.0" in summary


def test_f4_toggle_sets_toast_when_disconnected(monkeypatch):
    _qapp()
    monkeypatch.setattr(airseam_main, "log", lambda _m: None)
    s = config.Settings(connect_sound=False, tray_enabled=False, status_overlay=False, link_enabled=False)
    win = airseam_main.ReceiverWindow(s, no_uxplay=True)
    try:
        win._toggle_mac_capture()
        assert "Mac 伴侣未连接" in win._toast_text
        assert win._mac_input_active is False
    finally:
        win._shutting_down = True
        win._link.stop()
        win._overlay.close()
        win.close()


def test_config_trigger_and_alt_tab_validation():
    s = config.Settings(link_capture_trigger="bogus", link_alt_tab_mode="bogus")
    config._sanitize(s)
    assert s.link_capture_trigger == "click_and_hotkey"
    assert s.link_alt_tab_mode == "windows"


def test_airseam_link_relative_delta_coalescing():
    app = _qapp()
    srv = airseam_link.AirseamLinkServer()
    ok, _ = srv.start(port=0, token="112233")
    assert ok

    cli = socket.create_connection(("127.0.0.1", srv.port), timeout=3.0)
    try:
        cli.settimeout(3.0)
        cli.sendall(link_protocol.encode_msg({
            "type": "hello", "version": 1, "token": "112233", "deviceName": "Mac",
        }))
        f = cli.makefile("rb")
        assert link_protocol.decode_msg(f.readline())["type"] == "welcome"
        deadline = time.monotonic() + 2.0
        while not srv.is_connected and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)

        srv._last_delta_flush = time.monotonic()  # force coalescing window
        srv.send_mouse_delta(3, -2)
        srv.send_mouse_delta(7, 5)
        srv.send_mouse_button_rel("left", True)

        m1 = link_protocol.decode_msg(f.readline())
        m2 = link_protocol.decode_msg(f.readline())
        assert m1 == {"type": "mouse_delta", "dx": 10, "dy": 3}
        assert m2 == {"type": "mouse_btn", "btn": "left", "down": True}
    finally:
        cli.close()
        srv.stop()


def test_swift_and_setup_script_v2110_guards(monkeypatch):
    monkeypatch.setattr(lanshare, "cached_local_ip", lambda: "192.168.10.40")
    sh = lanshare.build_companion_script(share_port=8123, link_port=24810, link_token="999999")
    assert sh is not None
    assert "tccutil reset Accessibility com.airseam.companion" in sh

    swift = runtime_ops.mac_asset_text("AirseamCompanion.swift")
    assert swift is not None
    assert "CGWarpMouseCursorPosition" not in swift
    assert "localEventsSuppressionInterval = 0.0" in swift
    assert "mouse_delta" in swift


def test_quick_chooser_remember_disables_ask_on_connect(monkeypatch):
    _qapp()
    monkeypatch.setattr(airseam_main, "save_settings", lambda _s: None)
    s = config.Settings(
        ask_on_connect=True,
        mac_mode="native",
        connect_sound=False,
        tray_enabled=False,
        status_overlay=False,
        link_enabled=False,
    )
    win = airseam_main.ReceiverWindow(s, no_uxplay=True)
    try:
        win._client_type = "mac"
        win._apply_chooser_choice("fullscreen", remember=True)
        assert win._settings.mac_mode == "fullscreen"
        assert win._settings.ask_on_connect is False
    finally:
        win._shutting_down = True
        win._link.stop()
        win._overlay.close()
        win.close()


def test_keymap_presets_and_hook_held_tracking():
    # mac_physical: Alt->Command, Win->Option, Ctrl->Control
    assert link_protocol.map_vk_and_mods(0xA4, ["alt"], "mac_physical") == (0x37, ["cmd"])
    assert link_protocol.map_vk_and_mods(0x5B, ["cmd"], "mac_physical") == (0x3A, ["alt"])
    assert link_protocol.map_vk_and_mods(0x09, ["ctrl", "alt"], "mac_physical") == (0x30, ["ctrl", "cmd"])

    # win_habit: Ctrl->Command, Win->Control, Alt->Option
    assert link_protocol.map_vk_and_mods(0xA2, ["ctrl"], "win_habit") == (0x37, ["cmd"])
    assert link_protocol.map_vk_and_mods(0x43, ["ctrl"], "win_habit") == (0x08, ["cmd"])

    # passthrough: Win->Command, Alt->Option, Ctrl->Control
    assert link_protocol.map_vk_and_mods(0x5B, ["cmd"], "passthrough") == (0x37, ["cmd"])
    assert link_protocol.map_vk_and_mods(0xA4, ["alt"], "passthrough") == (0x3A, ["alt"])

    released: list[tuple[int, bool, list[str]]] = []
    hook = airseam_main.GlobalHotkeyHook(
        0,
        key_forward_callback=lambda vk, down, mods: released.append((vk, down, mods)),
    )
    hook._held_vks.update({0xA2, 0xA4, 0x09})
    assert hook._held_mods() == ["ctrl", "alt"]
    hook.release_all_held()
    assert hook._held_vks == set()
    assert {vk for vk, down, _ in released if not down} == {0xA2, 0xA4, 0x09}


def test_fractional_delta_and_v2120_config_validation():
    app = _qapp()
    srv = airseam_link.AirseamLinkServer()
    ok, _ = srv.start(port=0, token="445566")
    assert ok

    cli = socket.create_connection(("127.0.0.1", srv.port), timeout=3.0)
    try:
        cli.settimeout(3.0)
        cli.sendall(link_protocol.encode_msg({
            "type": "hello", "version": 1, "token": "445566", "deviceName": "Mac",
        }))
        f = cli.makefile("rb")
        assert link_protocol.decode_msg(f.readline())["type"] == "welcome"
        deadline = time.monotonic() + 2.0
        while not srv.is_connected and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)

        srv._last_delta_flush = time.monotonic()
        for _ in range(4):
            srv.send_mouse_delta(0.75, -0.5)
        srv.send_mouse_button_rel("left", True)
        m1 = link_protocol.decode_msg(f.readline())
        assert m1 == {"type": "mouse_delta", "dx": 3, "dy": -2}
    finally:
        cli.close()
        srv.stop()

    s = config.Settings(
        link_keymap_preset="bad",
        link_toggle_key="bad",
        link_mouse_speed=99.0,
        link_natural_scroll=False,
        link_require_stream=False,
    )
    config._sanitize(s)
    assert s.link_keymap_preset == "mac_physical"
    assert s.link_toggle_key == "F4"
    assert s.link_mouse_speed == 1.0
    assert s.link_natural_scroll is False
    assert s.link_require_stream is False


def test_win32_is_window_owned_by_us(monkeypatch):
    import win32_hooks

    class _FakeUser32:
        def GetAncestor(self, hwnd, _ga):
            return 100 if hwnd == 101 else 999

        def GetWindowThreadProcessId(self, hwnd, pid_ptr):
            import ctypes
            pid = ctypes.cast(pid_ptr, ctypes.POINTER(ctypes.c_ulong))
            pid[0] = 4242 if hwnd == 202 else 7777
            return 1

    monkeypatch.setattr(win32_hooks, "user32", _FakeUser32())
    assert win32_hooks.is_window_owned_by_us(0, 100, 4242) is False
    assert win32_hooks.is_window_owned_by_us(100, 100, 4242) is True
    assert win32_hooks.is_window_owned_by_us(101, 100, 4242) is True
    assert win32_hooks.is_window_owned_by_us(202, 100, 4242) is True
    assert win32_hooks.is_window_owned_by_us(303, 100, 4242) is False


def test_stream_gated_capture_and_settings_preservation(monkeypatch):
    _qapp()
    monkeypatch.setattr(airseam_main, "log", lambda _m: None)
    monkeypatch.setattr(airseam_main, "save_settings", lambda _s: None)
    s = config.Settings(
        connect_sound=False,
        tray_enabled=False,
        status_overlay=False,
        link_enabled=False,
        link_require_stream=True,
    )
    dlg = SettingsDialog(s, is_streaming=False)
    try:
        assert dlg.require_stream_check.isChecked() is True
        dlg.require_stream_check.setChecked(False)
        assert dlg.result_settings().link_require_stream is False
    finally:
        dlg.close()

    win = airseam_main.ReceiverWindow(s, no_uxplay=True)
    try:
        win._link._connected = True
        win._connected = False
        win._toggle_mac_capture()
        assert win._mac_input_active is False
        assert "未在投屏" in win._toast_text
    finally:
        win._link._connected = False
        win._shutting_down = True
        win._link.stop()
        win._overlay.close()
        win.close()


def test_lanshare_dmg_and_pairing_page():
    page = lanshare.render_share_page("192.168.10.40", 8123, 24810, "918273")
    assert "918273" in page
    assert "/Airseam-Companion.dmg" in page
    assert "companion.sh" in page
    assert "192.168.10.40:24810" in page


def test_mac_companion_v300_autodiscovery_and_guards():
    swift = runtime_ops.mac_asset_text("AirseamCompanion.swift")
    assert swift is not None
    assert "NWBrowser" in swift
    assert "_airseam-link._tcp" in swift
    assert "LaunchAgents" in swift
    assert "NSAlert" in swift
    assert "CGWarpMouseCursorPosition" not in swift
    assert "localEventsSuppressionInterval = 0.0" in swift
    assert "mouse_delta" in swift

    sh = runtime_ops.mac_asset_text("setup-companion.sh")
    assert sh is not None
    assert "NSBonjourServices" in sh
    assert "3.2.0" in sh


def test_runtime_ops_onedir_and_mdns_helpers(tmp_path, monkeypatch):
    app_dir = tmp_path / "Airseam"
    internal = app_dir / "_internal"
    ux_exe = internal / "uxplay" / "uxplay.exe"
    ux_exe.parent.mkdir(parents=True)
    ux_exe.write_bytes(b"mz")

    assert runtime_ops._is_onedir_meipass(app_dir, internal) is True
    assert runtime_ops._is_onedir_meipass(app_dir, tmp_path / "_MEI12345") is False

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(app_dir / "Airseam.exe"), raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(internal), raising=False)
    assert runtime_ops.ensure_uxplay_runtime("3.2.0") == ux_exe
    assert runtime_ops.resolve_uxplay() == ux_exe


def test_hook_does_not_swallow_unmatched_keyup_or_buttonup(monkeypatch):
    import ctypes
    import win32_hooks

    next_calls: list[tuple[int, int]] = []

    class _FakeUser32:
        def GetForegroundWindow(self):
            return 100

        def GetAncestor(self, hwnd, _ga):
            return 100 if hwnd == 100 else 0

        def GetWindowThreadProcessId(self, hwnd, pid_ptr):
            return 1

        def GetAsyncKeyState(self, vk):
            return 0

        def CallNextHookEx(self, handle, n_code, w_param, l_param):
            next_calls.append((int(n_code), int(w_param)))
            return 0

    monkeypatch.setattr(win32_hooks, "user32", _FakeUser32())

    forwarded: list[tuple[int, bool]] = []
    hk = win32_hooks.GlobalHotkeyHook(
        100,
        capture_active_fn=lambda: True,
        key_forward_callback=lambda vk, down, _mods: forwarded.append((vk, down)),
    )
    kstruct = win32_hooks._KBDLLHOOKSTRUCT(vkCode=0xA4)  # Alt keyup without prior keydown
    res_up = hk._callback(0, win32_hooks.WM_KEYUP, ctypes.addressof(kstruct))
    assert res_up == 0
    assert len(next_calls) == 1
    assert forwarded == []

    # Matching down then up MUST forward & swallow
    res_down = hk._callback(0, win32_hooks.WM_KEYDOWN, ctypes.addressof(kstruct))
    assert res_down == 1
    res_up2 = hk._callback(0, win32_hooks.WM_KEYUP, ctypes.addressof(kstruct))
    assert res_up2 == 1
    assert forwarded == [(0xA4, True), (0xA4, False)]

    btn_events: list[tuple[str, bool]] = []

    class _FakeLink:
        def send_mouse_button_rel(self, btn, down):
            btn_events.append((btn, down))

    mh = win32_hooks.GlobalMouseHook(
        100,
        dialog_check=lambda: False,
        capture_active_fn=lambda: True,
        uxplay_pid_fn=lambda: 0,
        video_rect_fn=lambda: (0, 0, 1920, 1080),
        link_server=_FakeLink(),
        anchor_fn=lambda: (500, 500),
        click_capture_fn=lambda: False,
        enter_capture_callback=lambda: None,
    )
    mstruct = win32_hooks._MSLLHOOKSTRUCT()
    # Unmatched left button up MUST pass through
    next_calls.clear()
    assert mh._callback(0, win32_hooks.WM_LBUTTONUP, ctypes.addressof(mstruct)) == 0
    assert len(next_calls) == 1
    assert btn_events == []

    # Matched press then release_all_buttons()
    assert mh._callback(0, win32_hooks.WM_RBUTTONDOWN, ctypes.addressof(mstruct)) == 1
    assert btn_events == [("right", True)]
    mh.release_all_buttons()
    assert btn_events == [("right", True), ("right", False)]
    assert mh._held_buttons == set()


def test_ax_trusted_handshake_and_capture_gate(monkeypatch):
    app = _qapp()
    monkeypatch.setattr(airseam_main, "log", lambda _m: None)
    monkeypatch.setattr(airseam_main, "save_settings", lambda _s: None)

    srv = airseam_link.AirseamLinkServer()
    ok, _ = srv.start(port=0, token="654321")
    assert ok

    cli = socket.create_connection(("127.0.0.1", srv.port), timeout=3.0)
    try:
        cli.settimeout(3.0)
        cli.sendall(link_protocol.encode_msg({
            "type": "hello",
            "version": 1,
            "token": "654321",
            "deviceName": "TestMac",
            "axTrusted": False,
        }))
        f = cli.makefile("rb")
        assert link_protocol.decode_msg(f.readline())["type"] == "welcome"
        deadline = time.monotonic() + 2.0
        while not srv.is_connected and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)
        assert srv.is_connected is True
        assert srv.peer_ax_trusted is False

        # Gate inside ReceiverWindow refuses capture when axTrusted is False
        s = config.Settings(connect_sound=False, tray_enabled=False, status_overlay=False, link_enabled=False)
        win = airseam_main.ReceiverWindow(s, no_uxplay=True)
        try:
            win._link = srv
            win._connected = True
            win._toggle_mac_capture()
            assert win._mac_input_active is False
            assert "辅助功能" in win._toast_text
        finally:
            win._shutting_down = True
            win._overlay.close()
            win.close()

        # Live status update unlocks axTrusted
        cli.sendall(link_protocol.encode_msg({"type": "status", "axTrusted": True}))
        deadline = time.monotonic() + 2.0
        while not srv.peer_ax_trusted and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)
        assert srv.peer_ax_trusted is True

        # Synchronous release_all must transmit immediately before stop()
        srv.send_release_all(sync=True)
        msg = link_protocol.decode_msg(f.readline())
        assert msg == {"type": "release_all"}
    finally:
        cli.close()
        srv.stop()


def test_swift_v301_release_all_and_ax_status():
    swift = runtime_ops.mac_asset_text("AirseamCompanion.swift")
    assert swift is not None
    assert "release_all" in swift
    assert "releaseAllInputs" in swift
    assert "axTrusted" in swift
    assert "pressedKeycodes" in swift
    assert "CGWarpMouseCursorPosition" not in swift
    assert "localEventsSuppressionInterval = 0.0" in swift


def test_i18n_language_switching_and_settings_dialog():
    _qapp()
    i18n.set_language("en")
    en_sinks = config.localized_options("video_sink")
    assert any("Auto" in lbl for lbl, _ in en_sinks)
    dlg_en = SettingsDialog(config.Settings(language="en"), is_streaming=False)
    try:
        assert dlg_en.windowTitle() == "Airseam · Settings"
    finally:
        dlg_en.close()

    i18n.set_language("zh")
    zh_sinks = config.localized_options("video_sink")
    assert any("自动" in lbl for lbl, _ in zh_sinks)
    dlg_zh = SettingsDialog(config.Settings(language="zh"), is_streaming=False)
    try:
        assert dlg_zh.windowTitle() == "Airseam · 设置"
    finally:
        dlg_zh.close()


def test_choose_uxplay_port_base_avoids_blocked_7100(monkeypatch):
    monkeypatch.setattr(runtime_ops, "can_bind_port", lambda _p, _proto="tcp": True)
    assert runtime_ops.choose_uxplay_port_base(prefer_legacy=True) == 0

    def _blocked_7100(port: int, _proto: str = "tcp") -> bool:
        return int(port) != 7100

    monkeypatch.setattr(runtime_ops, "can_bind_port", _blocked_7100)
    assert runtime_ops.choose_uxplay_port_base(prefer_legacy=True) == 17000


def test_socket_failed_event_triggers_port_recovery(monkeypatch):
    evt = airseam_main._classify_uxplay_event("*** ERROR: raop_rtp_mirror initializing socket failed")
    assert evt["socket_failed"] is True

    _qapp()
    monkeypatch.setattr(airseam_main, "log", lambda _m: None)
    monkeypatch.setattr(airseam_main, "save_settings", lambda _s: None)
    scheduled: list[int] = []
    monkeypatch.setattr(airseam_main.QTimer, "singleShot", lambda ms, _fn: scheduled.append(ms))

    s = config.Settings(connect_sound=False, tray_enabled=False, status_overlay=False, link_enabled=False)
    win = airseam_main.ReceiverWindow(s, no_uxplay=True)
    try:
        class FakeProc:
            def __init__(self, text: str):
                self._data = text.encode("utf-8")

            def readAllStandardOutput(self):
                return self._data

        win._on_uxplay_output(FakeProc("*** ERROR: raop_rtp_mirror initializing socket failed"))
        assert win._port_retry_count == 1
        assert win._port_retry_offset == 100
        assert scheduled == [500]
    finally:
        win._shutting_down = True
        win._link.stop()
        win._overlay.close()
        win.close()


def test_lanshare_bilingual_and_zero_deskflow():
    zh_page = lanshare.render_share_page("192.168.10.40", 8123, 24810, "918273", lang="zh")
    assert "一键下载 Mac 伴侣" in zh_page
    assert "deskflow" not in zh_page.lower()

    en_page = lanshare.render_share_page("192.168.10.40", 8123, 24810, "918273", lang="en")
    assert "Download Mac Companion" in en_page
    assert "deskflow" not in en_page.lower()


def test_swift_v310_bilingual_and_guards():
    swift = runtime_ops.mac_asset_text("AirseamCompanion.swift")
    assert swift is not None
    assert "Locale.preferredLanguages" in swift
    assert "launched v3.2.0" in swift
    assert "release_all" in swift
    assert "releaseAllInputs" in swift
    assert "axTrusted" in swift
    assert "NWBrowser" in swift
    assert "CGWarpMouseCursorPosition" not in swift


def test_choose_uxplay_ports_surgical_relocation(monkeypatch):
    monkeypatch.setattr(runtime_ops, "can_bind_port", lambda _p, _proto="tcp": True)
    legacy = runtime_ops.choose_uxplay_ports(prefer_legacy=True)
    assert legacy["mode"] == "legacy"
    assert legacy["args"] == ["-p"]
    assert legacy["control_port"] == 7000
    assert legacy["relocated"] == []

    def _only_7100_blocked(port: int, proto: str = "tcp") -> bool:
        return not (proto == "tcp" and int(port) == 7100)

    monkeypatch.setattr(runtime_ops, "can_bind_port", _only_7100_blocked)
    hybrid = runtime_ops.choose_uxplay_ports(prefer_legacy=True, start_base=17100)
    assert hybrid["mode"] == "hybrid"
    assert hybrid["tcp"] == (7000, 7001, 17100)
    assert hybrid["udp"] == (6000, 6001, 7011)
    assert hybrid["control_port"] == 7001
    assert hybrid["relocated"] == [7100]
    assert hybrid["args"] == ["-p", "tcp", "7000,7001,17100", "-p", "udp", "6000,6001,7011"]


def test_parse_multicast_routes_detects_vpn_hijack():
    sample = """
IPv4 Route Table
===========================================================================
Active Routes:
Network Destination        Netmask          Gateway       Interface  Metric
        224.0.0.0        240.0.0.0         On-link         127.0.0.1    331
        224.0.0.0        240.0.0.0         On-link     192.168.10.40    281
        224.0.0.0        240.0.0.0         On-link      172.26.144.1   5256
        224.0.0.0        240.0.0.0         On-link        198.18.0.1    256
===========================================================================
"""
    res = runtime_ops._parse_multicast_routes(sample, lan_ip="192.168.10.40")
    assert res["conflict"] is True
    assert res["lan_metric"] == 281
    assert res["hijacker_ip"] == "198.18.0.1"
    assert res["hijacker_metric"] == 256

    ok_sample = """
        224.0.0.0        240.0.0.0         On-link     192.168.10.40     50
        224.0.0.0        240.0.0.0         On-link        198.18.0.1    256
"""
    ok_res = runtime_ops._parse_multicast_routes(ok_sample, lan_ip="192.168.10.40")
    assert ok_res["conflict"] is False


def test_tcp_port_reachable_and_uxplay_ready_event():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        assert runtime_ops.tcp_port_reachable(port) is True
    finally:
        srv.close()
    assert runtime_ops.tcp_port_reachable(port, timeout=0.15) is False

    evt = airseam_main._classify_uxplay_event("Initialized server socket(s)")
    assert evt["ready"] is True
    assert evt["is_fps_only"] is False


def test_airseam_link_airplay_scan_signal():
    app = _qapp()
    srv = airseam_link.AirseamLinkServer()
    scans: list[list[str]] = []
    srv.mac_airplay_names_changed.connect(lambda names: scans.append(names))
    ok, _ = srv.start(port=0, token="123456")
    assert ok

    cli = socket.create_connection(("127.0.0.1", srv.port), timeout=3.0)
    try:
        cli.settimeout(3.0)
        cli.sendall(link_protocol.encode_msg({
            "type": "hello", "version": 1, "token": "123456", "deviceName": "TestMac",
        }))
        assert link_protocol.decode_msg(cli.makefile("rb").readline())["type"] == "welcome"
        cli.sendall(link_protocol.encode_msg({
            "type": "airplay_scan", "names": ["MT’s MacBook Air", "iPad-Screen"],
        }))
        deadline = time.monotonic() + 2.0
        while not scans and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)
        assert scans == [["MT’s MacBook Air", "iPad-Screen"]]
        assert srv.peer_airplay_names == ["MT’s MacBook Air", "iPad-Screen"]
    finally:
        cli.close()
        srv.stop()


def test_swift_v310_airplay_browser_and_guards():
    swift = runtime_ops.mac_asset_text("AirseamCompanion.swift")
    assert swift is not None
    assert "airplayBrowser" in swift
    assert "airplay_scan" in swift
    assert "_airplay._tcp" in swift
    assert "CGWarpMouseCursorPosition" not in swift
    assert "localEventsSuppressionInterval = 0.0" in swift
    assert "releaseAllInputs" in swift


def test_uxplay_args_includes_nh():
    args = config.Settings(device_name="Airseam-PC").uxplay_args()
    assert "-nh" in args
    assert args[args.index("-n") + 1] == "Airseam-PC"


def test_swift_virtual_cursor_tracking_guards():
    swift = runtime_ops.mac_asset_text("AirseamCompanion.swift")
    assert swift is not None
    assert "virtualCursor" in swift
    assert "lastInjectTime" in swift
    assert "if leftButtonDown || rightButtonDown" in swift
    assert "handleMainEvent" in swift
    assert "CGWarpMouseCursorPosition" not in swift


def test_is_tcp_port_listening_and_loopback_ip_ignored(monkeypatch):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        assert runtime_ops.is_tcp_port_listening(port, pid=os.getpid()) is True
    finally:
        srv.close()
    assert runtime_ops.is_tcp_port_listening(port) is False

    _qapp()
    monkeypatch.setattr(airseam_main, "log", lambda _m: None)
    monkeypatch.setattr(airseam_main, "save_settings", lambda _s: None)
    s = config.Settings(
        last_client_ip="192.168.10.241",
        connect_sound=False,
        tray_enabled=False,
        status_overlay=False,
        link_enabled=False,
    )
    win = airseam_main.ReceiverWindow(s, no_uxplay=True)
    try:
        class FakeProc:
            def __init__(self, text: str):
                self._data = text.encode("utf-8")

            def readAllStandardOutput(self):
                return self._data

        win._on_uxplay_output(FakeProc("Remote: 127.0.0.1\nConnection closed on socket 100"))
        assert win._settings.last_client_ip == "192.168.10.241"
    finally:
        win._shutting_down = True
        win._link.stop()
        win._overlay.close()
        win.close()


def test_mouse_hook_fg_cache(monkeypatch):
    import ctypes
    import win32_hooks

    calls = {"fg": 0, "anc": 0}

    class _FakeUser32:
        def GetForegroundWindow(self):
            calls["fg"] += 1
            return 556

        def GetAncestor(self, hwnd, _ga):
            calls["anc"] += 1
            return 555 if hwnd == 556 else 0

        def GetWindowThreadProcessId(self, hwnd, pid_ptr):
            return 1

    monkeypatch.setattr(win32_hooks, "user32", _FakeUser32())
    mh = win32_hooks.GlobalMouseHook(
        555,
        dialog_check=lambda: False,
        capture_active_fn=lambda: False,
        uxplay_pid_fn=lambda: 0,
        video_rect_fn=lambda: (0, 0, 1920, 1080),
        link_server=None,
        anchor_fn=lambda: (0, 0),
        click_capture_fn=lambda: False,
        enter_capture_callback=lambda: None,
    )
    assert mh._is_foreground_ours() is True
    assert mh._is_foreground_ours() is True
    assert mh._is_foreground_ours() is True
    assert calls["fg"] == 3
    assert calls["anc"] == 1


def test_bonjour_query_info_parses_1067_crash(monkeypatch):
    sample = """
SERVICE_NAME: Bonjour Service
        TYPE               : 10  WIN32_OWN_PROCESS
        STATE              : 1  STOPPED
        WIN32_EXIT_CODE    : 1067  (0x42b)
        SERVICE_EXIT_CODE  : 0  (0x0)
"""
    monkeypatch.setattr(
        runtime_ops.subprocess,
        "run",
        lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout=sample),
    )
    info = runtime_ops._bonjour_query_info()
    assert info == {"state": "STOPPED", "win32_exit_code": 1067}


def test_find_listening_tcp_port_multi():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        assert runtime_ops.find_listening_tcp_port((1, port, 2), pid=os.getpid()) == port
    finally:
        srv.close()
    assert runtime_ops.find_listening_tcp_port((1, port, 2)) == 0


def test_cached_local_ip_never_spawns_powershell(monkeypatch):
    import netutil

    netutil.clear_cache()
    called = {"ps": 0}

    def _boom():
        called["ps"] += 1
        raise AssertionError("PowerShell must not be invoked by cached_local_ip")

    monkeypatch.setattr(netutil, "_query_ps_adapters", _boom)
    monkeypatch.setattr(netutil, "_fallback_lan_ip", lambda: "192.168.10.40")
    assert netutil.cached_local_ip() == "192.168.10.40"
    assert called["ps"] == 0

    # Even with an empty cache fallback, repeated calls do not hit PowerShell.
    netutil.clear_cache()
    monkeypatch.setattr(netutil, "_cache_info", {"adapter": "Ethernet", "ip": "192.168.10.88", "gateway": "192.168.10.1"})
    monkeypatch.setattr(netutil, "_cache_time", 1.0)  # stale vs monotonic(), still non-blocking
    assert netutil.cached_local_ip() == "192.168.10.88"
    assert called["ps"] == 0
    netutil.clear_cache()


def test_parse_multicast_routes_recognizes_pinned_mdns():
    pinned_sample = """
        224.0.0.0        240.0.0.0         On-link     192.168.10.40    281
        224.0.0.0        240.0.0.0         On-link        198.18.0.1    256
      224.0.0.251  255.255.255.255         On-link     192.168.10.40     26
"""
    res = runtime_ops._parse_multicast_routes(pinned_sample, lan_ip="192.168.10.40")
    assert res["conflict"] is False
    assert res["mdns_pinned"] is True
    assert res["hijacker_ip"] == ""


def test_mouse_hook_installed_only_on_demand(monkeypatch):
    _qapp()
    monkeypatch.setattr(airseam_main, "log", lambda _m: None)
    monkeypatch.setattr(airseam_main, "save_settings", lambda _s: None)

    events: list[str] = []

    class _FakeMouseHook:
        def install(self):
            events.append("install")
            return True

        def uninstall(self):
            events.append("uninstall")

        def release_all_buttons(self):
            events.append("release")

    s = config.Settings(
        connect_sound=False,
        tray_enabled=False,
        status_overlay=False,
        link_enabled=True,
        link_capture_trigger="click_and_hotkey",
        link_require_stream=False,
    )
    win = airseam_main.ReceiverWindow(s, no_uxplay=True)
    try:
        win._mouse_hook = _FakeMouseHook()
        # Idle: must uninstall / never stay installed while idle
        win._sync_mouse_hook()
        assert events[-1] == "uninstall"

        # Streaming + link connected + ax_trusted + click_and_hotkey -> installs
        win._connected = True
        win._link._connected = True
        win._link._peer_ax_trusted = True
        win._sync_mouse_hook()
        assert events[-1] == "install"

        # Opening settings or disconnecting -> uninstalls
        win._dialog_open = True
        win._sync_mouse_hook()
        assert events[-1] == "uninstall"

        win._dialog_open = False
        win._connected = False
        win._mac_input_active = True
        win._sync_mouse_hook()
        assert events[-1] == "install"
    finally:
        win._link._connected = False
        win._shutting_down = True
        win._link.stop()
        win._overlay.close()
        win.close()


def test_concealed_clipboard_formats_and_swift_guard():
    assert link_protocol.is_concealed_clipboard_formats([]) is False
    assert link_protocol.is_concealed_clipboard_formats(["text/plain", "text/html"]) is False
    assert link_protocol.is_concealed_clipboard_formats(["ExcludeClipboardContentFromMonitorProcessing"]) is True
    assert link_protocol.is_concealed_clipboard_formats(["Clipboard Viewer Ignore"]) is True
    assert link_protocol.is_concealed_clipboard_formats(["org.nspasteboard.ConcealedType"]) is True

    swift = runtime_ops.mac_asset_text("AirseamCompanion.swift")
    assert swift is not None
    assert "org.nspasteboard.ConcealedType" in swift
    assert "isSensitivePasteboard" in swift


def test_repair_bonjour_pins_mdns_before_start_and_netopt_quick_ack():
    import netopt

    ps_repair = runtime_ops._REPAIR_BONJOUR_PS
    pin_pos = ps_repair.index("224.0.0.251/32")
    start_pos = ps_repair.index('sc.exe start "Bonjour Service"')
    assert pin_pos < start_pos

    ps_netopt = netopt._TUNING_PS
    assert "TcpAckFrequency" in ps_netopt
    assert "TCPNoDelay" in ps_netopt


def test_1088_hevc_args_legacy_migration_and_gpl_license():
    high_1080 = config.Settings(video_size="1920x1080", video_quality="high", fps=60).uxplay_args()
    assert "1920x1088@60" in high_1080
    assert "-h265" in high_1080

    std_1080 = config.Settings(video_size="1920x1080", video_quality="standard", fps=60).uxplay_args()
    assert "1920x1080@60" in std_1080

    assert "Airflow" in config._OLD_APP_NAMES
    assert config.APP_NAME == "Airseam"

    lic = (ROOT / "LICENSE").read_text(encoding="utf-8", errors="ignore")
    assert "GNU GENERAL PUBLIC LICENSE" in lic
    assert "Version 3" in lic







