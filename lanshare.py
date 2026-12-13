# -*- coding: utf-8 -*-
"""局域网分享：向同网段 Mac 提供一键 .dmg 下载页（及终端源码安装兜底）。"""

from __future__ import annotations

import html
import io
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import kvm

_DEFAULT_PORT = 8123
_MAX_TRIES = 20
RELEASE_DMG_URL = "https://github.com/tangf9791/Airflow/releases/latest/download/Airflow-Companion-universal.dmg"

_PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Airflow · Mac 伴侣下载与配对</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    background: radial-gradient(1200px 600px at 20% 0%, #1b2a4a 0%, #0d0f14 60%);
    color: #e8e8ec; font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; padding: 28px; }
  .card { width: min(680px, 100%); background: rgba(255,255,255,.04); border: 1px solid rgba(255,255,255,.09);
    border-radius: 18px; padding: 30px; }
  h1 { margin: 0 0 4px; font-size: 26px; }
  .sub { margin: 0 0 20px; color: #9aa3b2; font-size: 14px; }
  .pair-box { display: flex; align-items: center; justify-content: space-between; gap: 16px;
    background: rgba(56,189,248,.08); border: 1px solid rgba(56,189,248,.28); border-radius: 14px;
    padding: 16px 20px; margin-bottom: 18px; flex-wrap: wrap; }
  .pair-code { font-family: "SF Mono", Menlo, Consolas, monospace; font-size: 30px; font-weight: 800;
    letter-spacing: 4px; color: #7dd3fc; }
  .pair-meta { color: #cbd5e1; font-size: 13px; margin-top: 4px; }
  .mini-btn { padding: 8px 14px; border-radius: 8px; border: 1px solid #38bdf8; background: rgba(56,189,248,.16);
    color: #e0f2fe; cursor: pointer; font-size: 13px; font-weight: 600; }
  .big { display: block; width: 100%; text-align: center; text-decoration: none; padding: 15px 18px;
    border-radius: 12px; border: none; cursor: pointer; font-size: 16px; font-weight: 700;
    background: linear-gradient(135deg, #38bdf8, #6366f1); color: #fff; margin: 10px 0; }
  .big.alt { background: #1e293b; border: 1px solid #3b4a63; color: #dbeafe; font-weight: 600; font-size: 15px; }
  .big:active { transform: translateY(1px); }
  .step { color: #cbd5e1; font-size: 13.5px; line-height: 1.85; margin: 12px 0 0; padding-left: 18px; }
  .warn { margin-top: 12px; padding: 10px 14px; border-radius: 10px; background: rgba(245,158,11,.10);
    border: 1px solid rgba(245,158,11,.25); color: #fcd34d; font-size: 12.5px; line-height: 1.65; }
  .cmd { margin: 10px 0 4px; padding: 13px 15px; border-radius: 10px; background: #0a0d13; border: 1px solid #2a3444;
    font-family: "SF Mono", Menlo, Consolas, monospace; font-size: 12.5px; color: #7dd3fc;
    white-space: pre-wrap; word-break: break-all; user-select: text; -webkit-user-select: text; }
  .ok { color: #34d399; font-size: 13px; display: none; margin-left: 8px; }
  .meta { margin-top: 22px; color: #6f7889; font-size: 12px; }
  h2 { margin: 18px 0 4px; font-size: 15px; color: #c9d1e0; }
  details { margin-top: 18px; border-top: 1px solid rgba(255,255,255,.08); padding-top: 14px; }
  summary { cursor: pointer; color: #9aa3b2; font-size: 13px; }
</style>
</head>
<body>
  <div class="card">
    <h1>Airflow Mac 伴侣</h1>
    <p class="sub">原生菜单栏应用（Apple Silicon + Intel 通用）· 自动发现本机 + 键鼠无缝接管 + 剪贴板同步</p>

    <div class="pair-box">
      <div>
        <div style="font-size:12px;color:#94a3b8;">6 位配对口令</div>
        <div class="pair-code" id="pairToken">{{LINK_TOKEN}}</div>
        <div class="pair-meta">Windows 地址：{{IP}}:{{LINK_PORT}}（自动发现，也可手动填）</div>
      </div>
      <div>
        <button class="mini-btn" onclick="copyById('pairToken', 'okToken')">复制口令</button>
        <span class="ok" id="okToken">已复制 ✓</span>
      </div>
    </div>

    <a class="big" href="/Airflow-Companion.dmg">一键下载 Mac 伴侣 (.dmg)</a>
    <ol class="step">
      <li>双击打开下载的 <b>Airflow-Companion.dmg</b>，把 <b>Airflow Companion</b> 拖进 <b>Applications（应用程序）</b>；</li>
      <li>打开 App，它会自动发现这台 Windows 电脑，弹窗中输入上方 <b>6 位配对口令</b>；</li>
      <li>按提示在「系统设置 → 隐私与安全性」开启 <b>辅助功能</b> 与 <b>本地网络</b> 权限即可。</li>
    </ol>
    <div class="warn">
      首次打开如遇 macOS 提示“无法验证开发者”，只需到「系统设置 → 隐私与安全性」底部点一次 <b>「仍要打开」</b> 即可永久正常使用。
    </div>

    <details>
      <summary>开发者方式：终端一行源码编译安装（自动写入配对配置）</summary>
      <div class="cmd" id="cmdCompanion">curl -fsSL http://{{IP}}:{{PORT}}/companion.sh | bash</div>
      <button class="big alt" onclick="copyById('cmdCompanion', 'okCompanion')">复制终端安装命令</button>
      <span class="ok" id="okCompanion">已复制，去 Mac 终端粘贴回车即可</span>
    </details>

    <details>
      <summary>旧版兼容方案：Deskflow KVM 客户端</summary>
      <h2>方式一：下载后双击</h2>
      <a class="big alt" href="/client.zip">下载 Deskflow 客户端脚本（.zip）</a>
      <h2>方式二：终端一行命令</h2>
      <div class="cmd" id="cmdLegacy">curl -fsSL http://{{IP}}:{{PORT}}/install.sh | bash</div>
      <button class="big alt" onclick="copyById('cmdLegacy', 'okLegacy')">复制旧版命令</button>
      <span class="ok" id="okLegacy">已复制</span>
    </details>

    <p class="meta">Windows 端：{{IP}}:{{PORT}}（伴侣端口 {{LINK_PORT}}）· 仅限本局域网访问</p>
  </div>
  <script>
    function copyById(id, okId) {
      var t = document.getElementById(id).innerText;
      function done() { var ok = document.getElementById(okId); ok.style.display = 'inline';
        setTimeout(function () { ok.style.display = 'none'; }, 2500); }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(t).then(done, fallback);
      } else { fallback(); }
      function fallback() {
        var r = document.createRange(); r.selectNode(document.getElementById(id));
        var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);
        try { document.execCommand('copy'); done(); } catch (e) {}
      }
    }
  </script>
</body>
</html>
"""


def find_companion_dmg() -> Path | None:
    """查找随包或仓库本地预编译的 Mac Companion .dmg。"""
    app_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
    meipass = Path(getattr(sys, "_MEIPASS", app_dir))
    names = ("Airflow-Companion-universal.dmg", "Airflow-Companion.dmg")
    for base in (app_dir, meipass, Path.cwd()):
        for name in names:
            for p in (base / "mac" / name, base / name):
                if p.is_file():
                    return p
    return None


def build_client_zip() -> bytes | None:
    """把 .command 打包成 zip，并写入 Unix 执行权限（解压后可直接双击）。"""
    text = kvm.mac_client_text()
    if text is None:
        return None
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        info = zipfile.ZipInfo("Airflow-Mac-Client.command")
        info.create_system = 3
        info.external_attr = 0o100755 << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        info.date_time = time.localtime()[:6]
        zf.writestr(info, text.encode("utf-8"))
    return buf.getvalue()


def build_companion_script(share_port: int, link_port: int, link_token: str) -> str | None:
    """生成已注入 PC IP / 主机名 / 端口 / 口令的 Mac 伴侣一键编译脚本。"""
    tpl = kvm.mac_asset_text("setup-companion.sh")
    ip = kvm.local_ip()
    if tpl is None or not ip:
        return None
    try:
        import socket
        host = socket.gethostname().split(".")[0] + ".local"
    except OSError:
        host = ""
    out = tpl.replace('PC_IP="__AIRFLOW_PC_IP__"', f'PC_IP="{ip}"')
    if host:
        out = out.replace('PC_HOST="__AIRFLOW_PC_HOST__"', f'PC_HOST="{host}"')
    else:
        out = out.replace('PC_HOST="__AIRFLOW_PC_HOST__"', 'PC_HOST=""')
    out = out.replace('SHARE_PORT="__AIRFLOW_SHARE_PORT__"', f'SHARE_PORT="{share_port}"')
    out = out.replace('LINK_PORT="__AIRFLOW_LINK_PORT__"', f'LINK_PORT="{link_port}"')
    out = out.replace('LINK_TOKEN="__AIRFLOW_LINK_TOKEN__"', f'LINK_TOKEN="{link_token}"')
    return out


def render_share_page(ip: str, share_port: int, link_port: int, link_token: str) -> str:
    return (
        _PAGE.replace("{{IP}}", html.escape(ip))
             .replace("{{PORT}}", str(share_port))
             .replace("{{LINK_PORT}}", str(link_port))
             .replace("{{LINK_TOKEN}}", html.escape(link_token or "无需口令"))
    )


class _Handler(BaseHTTPRequestHandler):
    server_version = "AirflowLanShare/3.0"

    def log_message(self, fmt, *args):
        pass

    def _send_html(self, body: str) -> None:
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_dmg(self) -> None:
        dmg = find_companion_dmg()
        if dmg is None:
            self.send_response(302)
            self.send_header("Location", RELEASE_DMG_URL)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        try:
            data = dmg.read_bytes()
        except OSError:
            self.send_error(500, "dmg read failed")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/x-apple-diskimage")
        self.send_header("Content-Disposition",
                         'attachment; filename="Airflow-Companion-universal.dmg"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_client(self) -> None:
        text = kvm.mac_client_text()
        if text is None:
            self.send_error(500, "client template unavailable")
            return
        data = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition",
                         'attachment; filename="Airflow-Mac-Client.command"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_install(self) -> None:
        text = kvm.mac_install_text()
        if text is None:
            self.send_error(500, "install template unavailable")
            return
        data = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_zip(self) -> None:
        data = build_client_zip()
        if data is None:
            self.send_error(500, "client template unavailable")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition",
                         'attachment; filename="Airflow-Mac-Client.zip"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_companion_sh(self) -> None:
        share_port = int(getattr(self.server, "airflow_port", _DEFAULT_PORT))
        link_port = int(getattr(self.server, "link_port", 24810))
        link_token = str(getattr(self.server, "link_token", ""))
        text = build_companion_script(share_port, link_port, link_token)
        if text is None:
            self.send_error(500, "companion script unavailable")
            return
        data = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_companion_swift(self) -> None:
        text = kvm.mac_asset_text("AirflowCompanion.swift")
        if text is None:
            self.send_error(404, "AirflowCompanion.swift unavailable")
            return
        data = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/Airflow-Companion.dmg", "/Airflow-Companion-universal.dmg", "/companion.dmg"):
            self._send_dmg()
        elif path in ("/companion.sh", "/companion"):
            self._send_companion_sh()
        elif path == "/AirflowCompanion.swift":
            self._send_companion_swift()
        elif path in ("/client.zip", "/app.zip", "/Airflow-Mac-Client.zip"):
            self._send_zip()
        elif path in ("/install.sh", "/install"):
            self._send_install()
        elif path in ("/", "/index.html"):
            body = render_share_page(
                kvm.local_ip() or "127.0.0.1",
                int(getattr(self.server, "airflow_port", 0)),
                int(getattr(self.server, "link_port", 24810)),
                str(getattr(self.server, "link_token", "")),
            )
            self._send_html(body)
        elif path in ("/download", "/Airflow-Mac-Client.command"):
            self._send_client()
        else:
            self.send_error(404, "not found")


class LanShare:
    """局域网分享服务（只读，提供 .dmg 下载与配对页面）。"""

    def __init__(self):
        self._httpd = None
        self._thread = None
        self.port = 0

    @property
    def running(self) -> bool:
        return self._httpd is not None

    def url(self) -> str:
        return f"http://{kvm.local_ip()}:{self.port}/"

    def start(self, port: int = _DEFAULT_PORT, link_port: int = 24810,
              link_token: str = "") -> tuple[bool, str]:
        if self._httpd is not None:
            self._httpd.link_port = link_port
            self._httpd.link_token = link_token
            return True, self.url()
        if kvm.local_ip() == "":
            return False, "无法获取本机局域网 IP"
        if (find_companion_dmg() is None
                and kvm.mac_asset_text("setup-companion.sh") is None
                and kvm.mac_client_text() is None):
            return False, "未找到 Mac 客户端资源（安装包不完整）"
        for p in range(port, port + _MAX_TRIES):
            try:
                httpd = ThreadingHTTPServer(("0.0.0.0", p), _Handler)
            except OSError:
                continue
            httpd.daemon_threads = True
            httpd.airflow_port = p
            httpd.link_port = link_port
            httpd.link_token = link_token
            self._httpd = httpd
            self.port = p
            self._thread = threading.Thread(
                target=httpd.serve_forever, daemon=True, name="airflow-lan-share")
            self._thread.start()
            return True, self.url()
        return False, "没有可用端口（8123 起已被占用）"

    def stop(self) -> None:
        httpd = self._httpd
        self._httpd = None
        self._thread = None
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except OSError:
                pass
