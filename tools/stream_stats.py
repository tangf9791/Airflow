# -*- coding: utf-8 -*-
"""Read-only AirPlay stream telemetry & link latency analyzer for Airseam.log."""

from __future__ import annotations

import argparse
import plistlib
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_COMPACT_RE = re.compile(
    r"telemetry:\s+sent=(?P<sent>[\d.]+)/(?P<enc>[\d.]+)fps\s+"
    r"rtt=(?P<rtt>\d+)ms\s+loss=(?P<loss>[\d.]+)%?"
    r"(?:\s+tx=(?P<tx>[\d.]+)/(?P<cap>[\d.]+)Mbps)?"
)


def parse_fps_plist(xml_text: str) -> dict | None:
    """Parse an Apple -FPSdata XML plist block into normalized metrics."""
    if not xml_text or "<plist" not in xml_text:
        return None
    try:
        data = plistlib.loads(xml_text.encode("utf-8", errors="ignore"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    tx_bps = float(data.get("txUsageAvg", 0) or 0) * 8.0
    cap_bps = float(data.get("txCapacityAvg", 0) or 0) * 8.0
    return {
        "encoder_fps": float(data.get("encoderCurrentFPS", 0) or 0),
        "sent_fps": float(data.get("sentFramesAvg", 0) or 0),
        "submit_fps": float(data.get("submitSurfaceFPS", 0) or 0),
        "rtt_ms": int(round(float(data.get("rttAvg", 0) or 0))),
        "loss": float(data.get("lossAvg", 0) or 0),
        "tx_mbps": tx_bps / 1_000_000.0,
        "cap_mbps": cap_bps / 1_000_000.0,
        "drop_fps": float(data.get("encoderDropFPS", 0) or 0)
        + float(data.get("encoderQueueDropFPS", 0) or 0)
        + float(data.get("sinkOverflowDropFPS", 0) or 0),
    }


def extract_telemetry_samples(log_text: str) -> list[dict]:
    """Extract both legacy XML -FPSdata blocks and compact telemetry lines from Airseam.log."""
    samples: list[dict] = []
    in_xml = False
    buf: list[str] = []

    for raw_line in log_text.splitlines():
        line = raw_line
        if "uxplay: " in line:
            _, line = line.split("uxplay: ", 1)

        m_compact = _COMPACT_RE.search(raw_line)
        if m_compact:
            samples.append(
                {
                    "encoder_fps": float(m_compact.group("enc")),
                    "sent_fps": float(m_compact.group("sent")),
                    "submit_fps": float(m_compact.group("sent")),
                    "rtt_ms": int(m_compact.group("rtt")),
                    "loss": float(m_compact.group("loss")),
                    "tx_mbps": float(m_compact.group("tx") or 0.0),
                    "cap_mbps": float(m_compact.group("cap") or 0.0),
                    "drop_fps": 0.0,
                }
            )
            continue

        stripped = line.strip()
        if not in_xml and ("<?xml" in stripped or "<plist" in stripped):
            in_xml = True
            start_idx = stripped.find("<?xml")
            if start_idx < 0:
                start_idx = stripped.find("<plist")
            buf = [stripped[start_idx:]]
            if "</plist>" in stripped:
                parsed = parse_fps_plist("\n".join(buf))
                if parsed:
                    samples.append(parsed)
                in_xml = False
                buf = []
        elif in_xml:
            buf.append(stripped)
            if "</plist>" in stripped:
                parsed = parse_fps_plist("\n".join(buf))
                if parsed:
                    samples.append(parsed)
                in_xml = False
                buf = []
            elif len(buf) > 120:
                in_xml = False
                buf = []
    return samples


def summarize_samples(samples: list[dict]) -> str:
    """Format aggregate stream telemetry report."""
    if not samples:
        return "Airseam.log 中暂无 -FPSdata 遥测样本（需客户端正在投屏且开启实时帧率遥测）。"

    def _stats(key: str) -> tuple[float, float, float]:
        vals = [float(s[key]) for s in samples]
        return min(vals), sum(vals) / len(vals), max(vals)

    enc = _stats("encoder_fps")
    sent = _stats("sent_fps")
    rtt = _stats("rtt_ms")
    loss = _stats("loss")
    tx = _stats("tx_mbps")
    cap = _stats("cap_mbps")
    drop = _stats("drop_fps")
    last = samples[-1]

    lines = [
        f"样本数：{len(samples)} 条",
        f"编码帧率 (encoderCurrentFPS)：min {enc[0]:.1f} / avg {enc[1]:.1f} / max {enc[2]:.1f} fps",
        f"发送帧率 (sentFramesAvg)    ：min {sent[0]:.1f} / avg {sent[1]:.1f} / max {sent[2]:.1f} fps",
        f"AirPlay RTT (rttAvg)        ：min {rtt[0]:.0f} / avg {rtt[1]:.1f} / max {rtt[2]:.0f} ms",
        f"平均丢包 (lossAvg)          ：avg {loss[1]:.4f}% (max {loss[2]:.4f}%)",
        f"丢帧 (DropFPS)              ：avg {drop[1]:.1f} / max {drop[2]:.1f} fps",
        f"发送码率 / 链路容量         ：avg {tx[1]:.1f} Mbps / cap {cap[1]:.1f} Mbps",
        (
            f"最新样本：sent={last['sent_fps']:.0f}/{last['encoder_fps']:.0f}fps, "
            f"rtt={last['rtt_ms']}ms, tx={last['tx_mbps']:.1f}/{last['cap_mbps']:.0f}Mbps"
        ),
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze Airseam AirPlay stream telemetry.")
    parser.add_argument(
        "--log",
        type=Path,
        default=Path(tempfile.gettempdir()) / "Airseam.log",
        help="Path to Airseam.log",
    )
    parser.add_argument(
        "--ping",
        action="store_true",
        help="Also run 10-ping wired-vs-Mac latency check.",
    )
    args = parser.parse_args(argv)

    if not args.log.is_file():
        print(f"Log file not found: {args.log}")
        return 1

    text = args.log.read_text(encoding="utf-8", errors="replace")
    samples = extract_telemetry_samples(text)
    print("=== AirPlay -FPSdata 遥测汇总 ===")
    print(summarize_samples(samples))

    if args.ping:
        import config
        import netopt

        s = config.load_settings()
        if s.last_client_ip:
            print("\n=== 链路对照测速 (10 pings) ===")
            d = netopt.diagnose_link(s.last_client_ip, s.last_client_mac, count=10, streaming=True)
            print(netopt.format_link(d))
        else:
            print("\n未记录 last_client_ip，跳过 ping 测速。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
