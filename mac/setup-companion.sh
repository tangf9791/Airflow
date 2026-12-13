#!/bin/bash
# Airflow Mac 伴侣一键编译安装脚本（原生 Swift，无第三方依赖）
# 用法：在 Mac 终端执行  curl -fsSL http://<PC-IP>:8123/companion.sh | bash

PC_IP="__AIRFLOW_PC_IP__"
PC_HOST="__AIRFLOW_PC_HOST__"
SHARE_PORT="__AIRFLOW_SHARE_PORT__"
LINK_PORT="__AIRFLOW_LINK_PORT__"
LINK_TOKEN="__AIRFLOW_LINK_TOKEN__"

APP_DIR="/Applications/Airflow Companion.app"
BIN_DIR="$APP_DIR/Contents/MacOS"
BIN_PATH="$BIN_DIR/AirflowCompanion"
PLIST_PATH="$APP_DIR/Contents/Info.plist"
CONF_DIR="$HOME/.config"
CONF_PATH="$CONF_DIR/airflow-companion.json"
TMP_SWIFT="/tmp/AirflowCompanion-$$.swift"

say() { printf "\033[1;36m[Airflow]\033[0m %s\n" "$1"; }
die() { printf "\033[1;31m[Airflow]\033[0m %s\n" "$1" >&2; exit 1; }

if [ -z "$PC_IP" ] || [ "$PC_IP" = "__AIRFLOW_PC_IP__" ]; then
  die "链接未携带 Windows IP，请在 Airflow 设置 → Mac 控制 重新复制命令。"
fi

if ! command -v swiftc >/dev/null 2>&1; then
  say "未检测到 Swift 编译器，正在唤起 Xcode Command Line Tools 安装…"
  xcode-select --install >/dev/null 2>&1 || true
  die "请先完成 Command Line Tools 安装后，重新执行此命令。"
fi

BASE_URL="http://${PC_IP}:${SHARE_PORT}"
say "正在从 ${BASE_URL} 下载 AirflowCompanion.swift…"
curl -fsSL "${BASE_URL}/AirflowCompanion.swift" -o "$TMP_SWIFT" \
  || die "下载失败，请确认 Windows 端 Airflow 正在运行且处于同一局域网。"

say "正在原生编译 Airflow Companion.app（约 3~5 秒）…"
mkdir -p "$BIN_DIR" "$CONF_DIR" || die "创建目录失败。"

swiftc -O "$TMP_SWIFT" \
  -framework AppKit -framework CoreGraphics -framework Network -framework ApplicationServices \
  -o "$BIN_PATH" || die "编译失败。"
rm -f "$TMP_SWIFT"

cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key>
  <string>AirflowCompanion</string>
  <key>CFBundleIdentifier</key>
  <string>com.airflow.companion</string>
  <key>CFBundleName</key>
  <string>Airflow Companion</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>3.1.0</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSBonjourServices</key>
  <array>
    <string>_airflow-link._tcp</string>
  </array>
  <key>NSLocalNetworkUsageDescription</key>
  <string>Airflow Companion needs local network access to discover and connect to Airflow on your Windows PC.</string>
</dict>
</plist>
EOF

cat > "$CONF_PATH" <<EOF
{
  "host": "$PC_IP",
  "backupHost": "$PC_HOST",
  "port": $LINK_PORT,
  "token": "$LINK_TOKEN"
}
EOF

pkill -x AirflowCompanion >/dev/null 2>&1 || true
xattr -dr com.apple.quarantine "$APP_DIR" >/dev/null 2>&1 || true
codesign --force --deep --sign - "$APP_DIR" >/dev/null 2>&1 || true
tccutil reset Accessibility com.airflow.companion >/dev/null 2>&1 || true
open "$APP_DIR"

say "安装完成！右上角菜单栏已出现 Airflow 图标。"
say "首次使用请注意以下两项权限（系统设置 → 隐私与安全性）："
say "  1. 「辅助功能」中勾选 Airflow Companion（用于控制鼠标键盘）"
say "  2. 「本地网络」中允许 Airflow Companion（macOS 15+ 必需，否则无法连上 Windows）"
say "在 Windows 端按 F4 即可接管/释放 Mac 键鼠，剪贴板已自动双向同步。"
