# -*- coding: utf-8 -*-
"""Windows-side TCP server for Airflow Link (low-latency Mac companion input & clipboard bridge)."""

from __future__ import annotations

import math
import os
import queue
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal

from link_protocol import (
    DEFAULT_LINK_PORT, PROTOCOL_VERSION, decode_msg, encode_msg, map_vk_and_mods,
)


class AirflowLinkServer(QObject):
    """Background TCP JSON-line server bridging mouse/keyboard/clipboard to AirflowCompanion."""

    connected_changed = pyqtSignal(bool, str)
    clipboard_received = pyqtSignal(str)
    rtt_updated = pyqtSignal(float)
    ax_trusted_changed = pyqtSignal(bool)
    mac_airplay_names_changed = pyqtSignal(list)

    def __init__(self, parent=None, log_fn=None):
        super().__init__(parent)
        self._log_fn = log_fn or (lambda _m: None)
        self._lock = threading.Lock()
        self._srv_sock: socket.socket | None = None
        self._client_sock: socket.socket | None = None
        self._stop_event = threading.Event()
        self._out_q: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()
        self._accept_thread: threading.Thread | None = None
        self._send_thread: threading.Thread | None = None
        self._ping_thread: threading.Thread | None = None

        self.port: int = 0
        self._token: str = ""
        self._peer_label: str = ""
        self._connected: bool = False
        self._peer_ax_trusted: bool = True
        self._peer_airplay_names: list[str] | None = None
        self._last_move_ts: float = 0.0
        self._delta_lock = threading.Lock()
        self._pending_dx: float = 0.0
        self._pending_dy: float = 0.0
        self._last_delta_flush: float = 0.0
        self._last_remote_clip: str = ""
        self._last_sent_clip: str = ""
        self._dns_proc: subprocess.Popen | None = None
        self._device_name: str = "Airflow"
        self._advertise_mdns: bool = False

    @property
    def running(self) -> bool:
        return self._srv_sock is not None

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def peer_label(self) -> str:
        return self._peer_label

    @property
    def peer_ax_trusted(self) -> bool:
        return self._peer_ax_trusted

    @property
    def peer_airplay_names(self) -> list[str] | None:
        return self._peer_airplay_names

    def start(self, port: int = DEFAULT_LINK_PORT, token: str = "",
              device_name: str = "Airflow", advertise_mdns: bool = False) -> tuple[bool, str]:
        if self._srv_sock is not None:
            return True, f"port {self.port}"
        self._token = token.strip()
        self._device_name = (device_name or "Airflow").strip() or "Airflow"
        self._advertise_mdns = advertise_mdns
        self._stop_event.clear()

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind(("0.0.0.0", port))
            srv.listen(4)
            srv.settimeout(0.5)
        except OSError as exc:
            srv.close()
            return False, str(exc)

        self._srv_sock = srv
        self.port = srv.getsockname()[1]

        self._accept_thread = threading.Thread(
            target=self._accept_loop, daemon=True, name="airflow-link-accept"
        )
        self._send_thread = threading.Thread(
            target=self._sender_loop, daemon=True, name="airflow-link-send"
        )
        self._ping_thread = threading.Thread(
            target=self._ping_loop, daemon=True, name="airflow-link-ping"
        )
        self._accept_thread.start()
        self._send_thread.start()
        self._ping_thread.start()
        if advertise_mdns:
            self._start_mdns_advertiser()
        return True, f"port {self.port}"

    def _start_mdns_advertiser(self) -> None:
        self._stop_mdns_advertiser()
        exe = shutil.which("dns-sd.exe") or shutil.which("dns-sd")
        if not exe:
            sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "dns-sd.exe"
            if sys32.is_file():
                exe = str(sys32)
        if not exe or not self.port:
            return
        from netutil import cached_local_ip
        lan_ip = cached_local_ip()
        host = socket.gethostname().split(".")[0] + ".local"
        txt_args = [f"v=3", f"host={host}"]
        if lan_ip:
            txt_args.append(f"ip={lan_ip}")
        try:
            self._dns_proc = subprocess.Popen(
                [exe, "-R", self._device_name, "_airflow-link._tcp", "local", str(self.port), *txt_args],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self._log_fn(f"airflow link: mDNS advertised _airflow-link._tcp ({self._device_name}:{self.port} ip={lan_ip})")
        except OSError as exc:
            self._log_fn(f"airflow link: mDNS advertise skipped ({exc})")

    def _stop_mdns_advertiser(self) -> None:
        proc = self._dns_proc
        self._dns_proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=0.25)
            except (OSError, subprocess.SubprocessError):
                try:
                    proc.kill()
                except OSError:
                    pass

    def restart_mdns_advertiser(self, device_name: str | None = None) -> None:
        if device_name:
            self._device_name = device_name.strip() or self._device_name
        if self.running and self._advertise_mdns:
            self._start_mdns_advertiser()

    def stop(self) -> None:
        self._stop_mdns_advertiser()
        self._stop_event.set()
        self._out_q.put(None)
        with self._lock:
            srv = self._srv_sock
            self._srv_sock = None
            cli = self._client_sock
            self._client_sock = None
        for sock in (cli, srv):
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    sock.close()
                except OSError:
                    pass
        for t in (self._accept_thread, self._send_thread, self._ping_thread):
            if t is not None and t.is_alive():
                t.join(timeout=1.5)
        self._accept_thread = None
        self._send_thread = None
        self._ping_thread = None
        self.port = 0
        self._set_connected(False, "")

    def _set_connected(self, state: bool, label: str) -> None:
        changed = (state != self._connected) or (label != self._peer_label)
        self._connected = state
        self._peer_label = label if state else ""
        if not state:
            self._set_ax_trusted(True)
            self._peer_airplay_names = None
        if changed:
            self.connected_changed.emit(state, self._peer_label)

    def _set_ax_trusted(self, trusted: bool) -> None:
        trusted = bool(trusted)
        if trusted != self._peer_ax_trusted:
            self._peer_ax_trusted = trusted
            self.ax_trusted_changed.emit(trusted)

    def _enqueue(self, payload: dict) -> None:
        if not self._connected or self._stop_event.is_set():
            return
        self._out_q.put(encode_msg(payload))

    def _flush_delta(self) -> None:
        with self._delta_lock:
            ix = int(math.trunc(self._pending_dx))
            iy = int(math.trunc(self._pending_dy))
            if ix == 0 and iy == 0:
                return
            self._pending_dx -= ix
            self._pending_dy -= iy
            self._last_delta_flush = time.monotonic()
        self._enqueue({"type": "mouse_delta", "dx": ix, "dy": iy})

    def send_mouse_delta(self, dx: float, dy: float) -> None:
        if not self._connected or (dx == 0 and dy == 0):
            return
        flush_now = False
        with self._delta_lock:
            self._pending_dx += float(dx)
            self._pending_dy += float(dy)
            if time.monotonic() - self._last_delta_flush >= 0.003:
                flush_now = True
        if flush_now:
            self._flush_delta()

    def send_mouse_move(self, nx: float, ny: float) -> None:
        if not self._connected:
            return
        now = time.monotonic()
        if now - self._last_move_ts < 0.008:  # ~120Hz cap
            return
        self._last_move_ts = now
        self._enqueue({"type": "mouse_move", "x": round(nx, 5), "y": round(ny, 5)})

    def send_mouse_button_rel(self, button: str, down: bool) -> None:
        self._flush_delta()
        self._enqueue({
            "type": "mouse_btn",
            "btn": button,
            "down": down,
        })

    def send_mouse_button(self, button: str, down: bool, nx: float, ny: float) -> None:
        self._enqueue({
            "type": "mouse_btn",
            "btn": button,
            "down": down,
            "x": round(nx, 5),
            "y": round(ny, 5),
        })

    def send_mouse_scroll(self, dx: int, dy: int) -> None:
        if dx == 0 and dy == 0:
            return
        self._flush_delta()
        self._enqueue({"type": "mouse_scroll", "dx": int(dx), "dy": int(dy)})

    def send_key(self, vk: int, down: bool, mods: list[str],
                 swap_ctrl_cmd: bool = False, keymap_preset: str | None = None) -> None:
        preset = keymap_preset or ("win_habit" if swap_ctrl_cmd else "passthrough")
        code, mapped_mods = map_vk_and_mods(vk, mods, preset=preset)
        if code is None:
            return
        self._flush_delta()
        self._enqueue({
            "type": "key",
            "code": code,
            "down": down,
            "mods": mapped_mods,
        })

    def send_clipboard(self, text: str) -> None:
        if not self._connected or not text:
            return
        if text == self._last_remote_clip or text == self._last_sent_clip:
            return
        self._last_sent_clip = text
        self._enqueue({"type": "clipboard", "text": text})

    def send_release_all(self, sync: bool = False) -> None:
        """通知 Mac 立即释放全部已按下键位、修饰键与鼠标按键。"""
        if not self._connected:
            return
        payload = {"type": "release_all"}
        if sync:
            raw = encode_msg(payload)
            with self._lock:
                cli = self._client_sock
                if cli is not None:
                    try:
                        cli.sendall(raw)
                    except OSError:
                        pass
            return
        self._enqueue(payload)

    def _sender_loop(self) -> None:
        while not self._stop_event.is_set():
            timeout = 0.003 if self._connected else 0.5
            try:
                raw = self._out_q.get(timeout=timeout)
            except queue.Empty:
                if self._connected:
                    self._flush_delta()
                continue
            if raw is None or self._stop_event.is_set():
                break
            with self._lock:
                cli = self._client_sock
            if cli is None:
                continue
            try:
                cli.sendall(raw)
            except OSError:
                self._drop_client(cli)

    def _ping_loop(self) -> None:
        while not self._stop_event.wait(3.0):
            if self._connected:
                self._enqueue({"type": "ping", "ts": time.monotonic()})

    def _drop_client(self, sock: socket.socket) -> None:
        with self._delta_lock:
            self._pending_dx = 0.0
            self._pending_dy = 0.0
        with self._lock:
            if self._client_sock is sock:
                self._client_sock = None
                self._set_connected(False, "")
        try:
            sock.close()
        except OSError:
            pass

    def _accept_loop(self) -> None:
        while not self._stop_event.is_set():
            srv = self._srv_sock
            if srv is None:
                break
            try:
                conn, addr = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                if hasattr(socket, "IP_TOS"):
                    try:
                        conn.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, 0x10)
                    except OSError:
                        pass
                conn.settimeout(1.0)
            except OSError:
                conn.close()
                continue
            self._handle_client(conn, addr[0])

    def _handle_client(self, conn: socket.socket, peer_ip: str) -> None:
        self._log_fn(f"airflow link: accepted TCP from {peer_ip}")
        # Replace any previous client cleanly
        with self._lock:
            old = self._client_sock
            self._client_sock = conn
        if old is not None:
            try:
                old.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                old.close()
            except OSError:
                pass

        buf = b""
        authed = not bool(self._token)
        if authed:
            self._set_connected(True, peer_ip)

        try:
            while not self._stop_event.is_set():
                with self._lock:
                    if self._client_sock is not conn:
                        return
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    continue
                except OSError as exc:
                    self._log_fn(f"airflow link: recv error from {peer_ip}: {exc}")
                    break
                if not chunk:
                    break
                buf += chunk
                if len(buf) > 2 * 1024 * 1024:
                    break
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    msg = decode_msg(line)
                    if msg is None:
                        continue
                    mtype = msg.get("type")
                    if mtype == "hello":
                        tok = str(msg.get("token") or "").strip()
                        if self._token and tok != self._token:
                            self._log_fn(f"airflow link: rejected {peer_ip} (bad_token)")
                            try:
                                conn.sendall(encode_msg({"type": "error", "reason": "bad_token"}))
                            except OSError:
                                pass
                            return
                        authed = True
                        dev = str(msg.get("deviceName") or "Mac").strip()
                        ax = msg.get("axTrusted")
                        if isinstance(ax, bool):
                            self._set_ax_trusted(ax)
                        else:
                            self._set_ax_trusted(True)
                        label = f"{dev} ({peer_ip})"
                        self._log_fn(f"airflow link: authenticated {label} ax_trusted={self._peer_ax_trusted}")
                        self._set_connected(True, label)
                        try:
                            conn.sendall(encode_msg({
                                "type": "welcome",
                                "version": PROTOCOL_VERSION,
                            }))
                        except OSError:
                            return
                    elif not authed:
                        return
                    elif mtype == "status":
                        ax = msg.get("axTrusted")
                        if isinstance(ax, bool):
                            self._log_fn(f"airflow link: status ax_trusted={ax}")
                            self._set_ax_trusted(ax)
                    elif mtype == "airplay_scan":
                        raw_names = msg.get("names")
                        if isinstance(raw_names, list):
                            names = sorted({str(x).strip() for x in raw_names if str(x).strip()})
                            if names != self._peer_airplay_names:
                                self._peer_airplay_names = names
                                self._log_fn(f"airflow link: mac airplay_scan={names}")
                                self.mac_airplay_names_changed.emit(list(names))
                    elif mtype == "clipboard":
                        text = msg.get("text")
                        if isinstance(text, str) and text:
                            self._last_remote_clip = text
                            self._last_sent_clip = text
                            self.clipboard_received.emit(text)
                    elif mtype == "pong":
                        ts = msg.get("ts")
                        if isinstance(ts, (int, float)):
                            rtt_ms = max(0.0, (time.monotonic() - float(ts)) * 1000.0)
                            self.rtt_updated.emit(rtt_ms)
        finally:
            self._drop_client(conn)
