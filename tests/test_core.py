# -*- coding: utf-8 -*-
"""Core unit & smoke tests for Airflow."""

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

import pytest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

import config  # noqa: E402
import main as airflow_main  # noqa: E402
import netopt  # noqa: E402
import netutil  # noqa: E402
from settings_dialog import SettingsDialog  # noqa: E402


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
    assert s.video_sink == "auto"
    assert s.fps == 60
    assert s.monitor_index == 0
    assert s.last_ip == ""
    assert s.video_size == "2560x1440"
    assert s.video_quality == "high"


def test_settings_dialog_preserves_metadata(tmp_path):
    _qapp()
    fake_exe = tmp_path / "deskflow.exe"
    fake_exe.write_text("", encoding="utf-8")

    s = config.Settings(
        last_ip="192.168.10.40",
        last_client_ip="192.168.10.68",
        last_client_mac="22:51:05:E8:DA:6E",
        window_rect=[120, 90, 1600, 900],
        deskflow_path=str(fake_exe),
        video_size="2560x1440",
        video_quality="high",
        fps=120,
    )
    dlg = SettingsDialog(s, is_streaming=False)
    try:
        assert "自定义路径" in SettingsDialog._deskflow_status(s)
        res = dlg.result_settings()
        assert res.last_ip == "192.168.10.40"
        assert res.last_client_ip == "192.168.10.68"
        assert res.last_client_mac == "22:51:05:E8:DA:6E"
        assert res.window_rect == [120, 90, 1600, 900]
        assert res.video_size == "2560x1440"
        assert res.fps == 120
    finally:
        dlg.close()


def test_parse_firewall_rule_ok():
    exe = r"C:\Users\admin\AppData\Local\Airflow\uxplay\uxplay.exe"
    en_verbose = f"""
Rule Name:                            Airflow uxplay
Enabled:                              Yes
Direction:                            In
Program:                              {exe}
Action:                               Allow
"""
    zh_verbose = f"""
规则名称:                             Airflow uxplay
已启用:                               是
方向:                                 入
程序:                                 {exe}
操作:                                 允许
"""
    non_verbose = """
Rule Name:                            Airflow uxplay
Enabled:                              Yes
Action:                               Allow
"""
    disabled_rule = en_verbose.replace("Yes", "No")
    wrong_path = en_verbose.replace(exe, r"C:\Temp\_MEI1234\uxplay.exe")

    assert airflow_main._parse_firewall_rule_ok(en_verbose, exe) is True
    assert airflow_main._parse_firewall_rule_ok(zh_verbose, exe) is True
    assert airflow_main._parse_firewall_rule_ok(non_verbose, exe) is False
    assert airflow_main._parse_firewall_rule_ok(disabled_rule, exe) is False
    assert airflow_main._parse_firewall_rule_ok(wrong_path, exe) is False


def test_compute_video_rect():
    calc = airflow_main.ReceiverWindow._compute_video_rect
    assert calc(2560, 1440, "fullscreen", (1920, 1080)) == (0, 0, 2560, 1440)
    assert calc(2560, 1440, "fit", (1920, 1200)) == (128, 0, 2304, 1440)
    assert calc(2560, 1440, "native", (1920, 1080)) == (320, 180, 1920, 1080)
    assert calc(2560, 1440, "native", (2560, 1440)) == (0, 0, 2560, 1440)


def test_uxplay_output_connect_disconnect_and_dnssd(tmp_path, monkeypatch):
    _qapp()
    monkeypatch.setattr(airflow_main, "save_settings", lambda _s: None)
    s = config.Settings(connect_sound=False, tray_enabled=False, status_overlay=False)
    win = airflow_main.ReceiverWindow(s, no_uxplay=True)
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
    e1 = airflow_main._classify_uxplay_event("video stream rate: 119.8 fps")
    assert e1["fps"] == 119.8
    assert e1["is_fps_only"] is True

    e2 = airflow_main._classify_uxplay_event("FPS: 60.0")
    assert e2["fps"] == 60.0
    assert e2["is_fps_only"] is True

    e3 = airflow_main._classify_uxplay_event(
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
    log_path = tmp_path / "Airflow.log"
    old_path = tmp_path / "Airflow.log.old"
    log_path.write_bytes(b"x" * (airflow_main._MAX_LOG_BYTES + 10))
    monkeypatch.setattr(airflow_main, "LOG_FILE", log_path)

    airflow_main.log("rotated check")
    assert old_path.is_file()
    assert log_path.is_file()
    assert "rotated check" in log_path.read_text(encoding="utf-8")

