# -*- coding: utf-8 -*-
"""局域网分享：向同网段 Mac 提供中英双语 .dmg 下载与配对页。"""

from __future__ import annotations

import html
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from i18n import current_lang
from netutil import cached_local_ip
from runtime_ops import mac_asset_text

_DEFAULT_PORT = 8123
_MAX_TRIES = 20
RELEASE_DMG_URL = "https://github.com/tangf9791/Airflow/releases/latest/download/Airflow-Companion-universal.dmg"

_COPY = {
    "zh": {
        "title": "Airflow · Mac 伴侣下载与配对",
        "h1": "Airflow Mac 伴侣",
        "sub": "原生菜单栏应用（Apple Silicon + Intel 通用）· 自动发现本机 · 键鼠接管与剪贴板同步",
        "code_label": "6 位配对口令",
        "addr": "Windows 地址：{ip}:{link_port}（支持局域网自动发现）",
        "copy_btn": "复制口令",
        "copied": "已复制 ✓",
        "dl_btn": "一键下载 Mac 伴侣 (.dmg)",
        "s1": "双击打开 <b>Airflow-Companion.dmg</b>，把 <b>Airflow Companion</b> 拖进 <b>Applications（应用程序）</b>；",
        "s2": "打开后会自动发现这台 Windows 电脑，在弹窗中输入上方 <b>6 位配对口令</b>；",
        "s3": "按提示在「系统设置 → 隐私与安全性」开启 <b>辅助功能</b> 与 <b>本地网络</b> 权限即可使用。",
        "warn": "首次打开如遇 macOS 提示“无法验证开发者”，前往「系统设置 → 隐私与安全性」底部点击一次 <b>「仍要打开」</b> 即可永久放行。",
        "dev_summary": "开发者选项：通过终端编译源码安装",
        "dev_copy": "复制终端命令",
        "dev_copied": "已复制，去 Mac 终端粘贴回车即可",
        "meta": "Windows 端：{ip}:{port}（伴侣端口 {link_port}）· 仅限本局域网访问",
        "switch_label": "English",
        "switch_href": "?lang=en",
    },
    "en": {
        "title": "Airflow · Mac Companion Download & Pairing",
        "h1": "Airflow Mac Companion",
        "sub": "Universal macOS Menu-Bar App (Apple Silicon + Intel) · Auto-Discovery · Keyboard, Mouse & Clipboard",
        "code_label": "6-Digit Pairing Code",
        "addr": "Windows Host: {ip}:{link_port} (auto-discovered via Bonjour)",
        "copy_btn": "Copy Code",
        "copied": "Copied ✓",
        "dl_btn": "Download Mac Companion (.dmg)",
        "s1": "Open <b>Airflow-Companion.dmg</b> and drag <b>Airflow Companion</b> into <b>Applications</b>;",
        "s2": "Launch the app — it auto-discovers this Windows PC; enter the <b>6-digit code</b> above;",
        "s3": "Grant <b>Accessibility</b> &amp; <b>Local Network</b> permissions when prompted.",
        "warn": "First launch note: if macOS blocks the ad-hoc signed app, open <b>System Settings → Privacy &amp; Security</b> and click <b>Open Anyway</b> once.",
        "dev_summary": "Developer fallback: build from Swift source via Terminal",
        "dev_copy": "Copy Terminal Command",
        "dev_copied": "Copied — paste into Mac Terminal",
        "meta": "Windows Host: {ip}:{port} (Link Port {link_port}) · LAN only",
        "switch_label": "简体中文",
        "switch_href": "?lang=zh",
    },
}

_PAGE = """<!doctype html>
<html lang="{{HTML_LANG}}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{TITLE}}</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    background: radial-gradient(1200px 600px at 20% 0%, #1b2a4a 0%, #0d0f14 60%);
    color: #e8e8ec; font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; padding: 28px; }
  .card { width: min(680px, 100%); background: rgba(255,255,255,.04); border: 1px solid rgba(255,255,255,.09);
    border-radius: 18px; padding: 30px; position: relative; }
  .top-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
  .lang-btn { text-decoration: none; font-size: 12.5px; color: #93c5fd; border: 1px solid rgba(147,197,253,.35);
    padding: 5px 11px; border-radius: 8px; }
  h1 { margin: 0 0 4px; font-size: 26px; }
  .sub { margin: 4px 0 20px; color: #9aa3b2; font-size: 14px; }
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
  .big.alt { background: #1e293b; border: 1px solid #3b4a63; color: #dbeafe; font-weight: 600; font-size: 14.5px; }
  .big:active { transform: translateY(1px); }
  .step { color: #cbd5e1; font-size: 13.5px; line-height: 1.85; margin: 12px 0 0; padding-left: 18px; }
  .warn { margin-top: 12px; padding: 10px 14px; border-radius: 10px; background: rgba(245,158,11,.10);
    border: 1px solid rgba(245,158,11,.25); color: #fcd34d; font-size: 12.5px; line-height: 1.65; }
  .cmd { margin: 10px 0 4px; padding: 13px 15px; border-radius: 10px; background: #0a0d13; border: 1px solid #2a3444;
    font-family: "SF Mono", Menlo, Consolas, monospace; font-size: 12.5px; color: #7dd3fc;
    white-space: pre-wrap; word-break: break-all; user-select: text; -webkit-user-select: text; }
  .ok { color: #34d399; font-size: 13px; display: none; margin-left: 8px; }
  .meta { margin-top: 22px; color: #6f7889; font-size: 12px; }
  details { margin-top: 18px; border-top: 1px solid rgba(255,255,255,.08); padding-top: 14px; }
  summary { cursor: pointer; color: #9aa3b2; font-size: 13px; }
</style>
</head>
<body>
  <div class="card">
    <div class="top-row">
      <h1>{{H1}}</h1>
      <a class="lang-btn" href="{{SWITCH_HREF}}">{{SWITCH_LABEL}}</a>
    </div>
    <p class="sub">{{SUB}}</p>

    <div class="pair-box">
      <div>
        <div style="font-size:12px;color:#94a3b8;">{{CODE_LABEL}}</div>
        <div class="pair-code" id="pairToken">{{LINK_TOKEN}}</div>
        <div class="pair-meta">{{ADDR}}</div>
      </div>
      <div>
        <button class="mini-btn" onclick="copyById('pairToken', 'okToken')">{{COPY_BTN}}</button>
        <span class="ok" id="okToken">{{COPIED}}</span>
      </div>
    </div>

    <a class="big" href="/Airflow-Companion.dmg">{{DL_BTN}}</a>
    <ol class="step">
      <li>{{S1}}</li>
      <li>{{S2}}</li>
      <li>{{S3}}</li>
    </ol>
    <div class="warn">{{WARN}}</div>

    <details>
      <summary>{{DEV_SUMMARY}}</summary>
      <div class="cmd" id="cmdCompanion">curl -fsSL http://{{IP}}:{{PORT}}/companion.sh | bash</div>
      <button class="big alt" onclick="copyById('cmdCompanion', 'okCompanion')">{{DEV_COPY}}</button>
      <span class="ok" id="okCompanion">{{DEV_COPIED}}</span>
    </details>

    <p class="meta">{{META}}</p>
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


def build_companion_script(share_port: int, link_port: int, link_token: str) -> str | None:
    """生成已注入 PC IP / 主机名 / 端口 / 口令的 Mac 伴侣一键编译脚本。"""
    tpl = mac_asset_text("setup-companion.sh")
    ip = cached_local_ip()
    if tpl is None or not ip:
        return None
    try:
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


def render_share_page(ip: str, share_port: int, link_port: int, link_token: str,
                      lang: str | None = None) -> str:
    lcode = "en" if (lang or current_lang()).lower().startswith("en") else "zh"
    t = _COPY[lcode]
    eip = html.escape(ip)
    etoken = html.escape(link_token or ("None" if lcode == "en" else "无需口令"))
    out = _PAGE
    replacements = {
        "{{HTML_LANG}}": "zh-CN" if lcode == "zh" else "en",
        "{{TITLE}}": t["title"],
        "{{H1}}": t["h1"],
        "{{SUB}}": t["sub"],
        "{{CODE_LABEL}}": t["code_label"],
        "{{ADDR}}": t["addr"].format(ip=eip, link_port=link_port),
        "{{COPY_BTN}}": t["copy_btn"],
        "{{COPIED}}": t["copied"],
        "{{DL_BTN}}": t["dl_btn"],
        "{{S1}}": t["s1"],
        "{{S2}}": t["s2"],
        "{{S3}}": t["s3"],
        "{{WARN}}": t["warn"],
        "{{DEV_SUMMARY}}": t["dev_summary"],
        "{{DEV_COPY}}": t["dev_copy"],
        "{{DEV_COPIED}}": t["dev_copied"],
        "{{META}}": t["meta"].format(ip=eip, port=share_port, link_port=link_port),
        "{{SWITCH_LABEL}}": t["switch_label"],
        "{{SWITCH_HREF}}": t["switch_href"],
        "{{IP}}": eip,
        "{{PORT}}": str(share_port),
        "{{LINK_PORT}}": str(link_port),
        "{{LINK_TOKEN}}": etoken,
    }
    for k, v in replacements.items():
        out = out.replace(k, v)
    return out


class _Handler(BaseHTTPRequestHandler):
    server_version = "AirflowLanShare/3.1"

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
        text = mac_asset_text("AirflowCompanion.swift")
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

    def _detect_req_lang(self, query: str) -> str:
        for part in query.split("&"):
            if part.startswith("lang="):
                val = part.split("=", 1)[1].lower()
                if val in ("zh", "en"):
                    return val
        accept = (self.headers.get("Accept-Language") or "").lower()
        if accept:
            return "zh" if accept.startswith("zh") or ",zh" in accept else "en"
        return current_lang()

    def do_GET(self):
        if "?" in self.path:
            path, query = self.path.split("?", 1)
        else:
            path, query = self.path, ""
        if path in ("/Airflow-Companion.dmg", "/Airflow-Companion-universal.dmg", "/companion.dmg"):
            self._send_dmg()
        elif path in ("/companion.sh", "/companion"):
            self._send_companion_sh()
        elif path == "/AirflowCompanion.swift":
            self._send_companion_swift()
        elif path in ("/", "/index.html"):
            body = render_share_page(
                cached_local_ip() or "127.0.0.1",
                int(getattr(self.server, "airflow_port", 0)),
                int(getattr(self.server, "link_port", 24810)),
                str(getattr(self.server, "link_token", "")),
                lang=self._detect_req_lang(query),
            )
            self._send_html(body)
        else:
            self.send_error(404, "not found")


class LanShare:
    """局域网分享服务（只读，提供双语 .dmg 下载与配对页面）。"""

    def __init__(self):
        self._httpd = None
        self._thread = None
        self.port = 0

    @property
    def running(self) -> bool:
        return self._httpd is not None

    def url(self) -> str:
        return f"http://{cached_local_ip()}:{self.port}/"

    def start(self, port: int = _DEFAULT_PORT, link_port: int = 24810,
              link_token: str = "") -> tuple[bool, str]:
        if self._httpd is not None:
            self._httpd.link_port = link_port
            self._httpd.link_token = link_token
            return True, self.url()
        if cached_local_ip() == "":
            return False, "无法获取本机局域网 IP"
        if find_companion_dmg() is None and mac_asset_text("setup-companion.sh") is None:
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
