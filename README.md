<p align="center">
  <img src="app_icon.png" alt="Airflow Icon" width="128" />
</p>

# Airflow — Windows AirPlay 镜像接收器 & Mac 原生键鼠伴侣

把 MacBook / iPad 的屏幕无线投到 Windows 电脑上，**零 Mac 端录屏软件、100% 系统原生隔空播放**；配合极简原生 **Airflow Companion**，在 Windows 投屏窗口里直接用同一套鼠标键盘无缝操控 Mac，并自动双向同步剪贴板。

---

## v3.0.0 亮点

- **毫秒级极速启动**：从 270MB 单文件改为标准目录安装版（`--onedir` + Windows 安装器）+ 异步后台初始化，告别启动卡顿。
- **Mac 伴侣一键下载（`.dmg`）+ mDNS 零配置自动发现**：Mac 端通用二进制（Apple Silicon + Intel），双击拖入「应用程序」即可使用，自动发现局域网 Windows 主机，输入 6 位配对码一步连通（零终端操作）。
- **低延迟 Scheme A 键鼠接管 + 双向剪贴板**：接管期间锁定并隐藏 Windows 光标，250Hz 相对位移透传，支持 Mac 物理键位预设（`Alt→⌘ / Win→⌥ / Ctrl→⌃`）、滚轮自然滚动与灵敏度调节。
- **AirPlay 发现自愈与防误触保护**：启动后自动巡检 Bonjour mDNS 广播、休眠唤醒自动刷新，并默认限制“仅在投屏画面连接后允许接管键鼠”，避免未投屏时盲控 Mac。
- **内置网络排障与硬件优化**：自动剔除 FlClash / Tailscale 等虚拟网卡干扰、支持关闭网卡节能/中断节流（P50/P95/P99 测速）。

---

## 三步快速上手

### 1. 安装并运行 Windows 端

从 [Releases](https://github.com/tangf9791/Airflow/releases) 下载：
- 推荐：`Airflow-v*-win64-setup.exe`（标准安装向导）
- 或便携包：`Airflow-v*-win64-portable.zip`（解压运行 `Airflow.exe`）

首次运行会自动安装 Apple Bonjour（弹出 UAC 请点「是」），并将内置 `uxplay` 加入防火墙放行规则。

### 2. 开启隔空播放投屏

在 iPad 或 MacBook 控制中心点击 **「屏幕镜像」**，选择 **iPad-Screen**（可在设置中修改名称）。

### 3. （可选）Mac 键鼠无线控屏

1. 从 [Releases](https://github.com/tangf9791/Airflow/releases)（或 Windows 端按 **F3** 打开局域网下载页）下载 **`Airflow-Companion-universal.dmg`**；
2. 双击打开并将 **Airflow Companion** 拖入 **Applications（应用程序）**；
   > 首次打开若 macOS 提示“无法验证开发者”，前往「系统设置 → 隐私与安全性」底部点一次 **「仍要打开」** 即可。
3. 打开后会自动扫描同网段 Windows 主机，按提示输入 Windows 端显示的 **6 位配对口令**，并在系统设置中勾选「辅助功能」与「本地网络」权限；
4. 投屏连接后，点击画面或按 **F4** 即可在 Windows 上直接操控 Mac（再按 **F4** 或切换窗口自动释放回本机）。

---

## 快捷键

| 按键 | 作用 |
| --- | --- |
| **F1** | 打开设置面板（视频 / 显示 / Mac 控制 / 常规） |
| **F2** | 切换显示方式（全屏拉伸 ↔ 等比缩放 ↔ 1:1 扩展屏） |
| **F3** | 复制局域网下载链接（`.dmg` 下载与配对页） |
| **F4** | 接管 / 释放 Mac 键鼠（可在设置改为右 Ctrl / 右 Alt 等） |
| **F5** | 重启投屏服务 |
| **ESC / Q** | 安全退出 Airflow 并清理子进程与隐藏光标 |

---

## 常见问题

- **iPad / Mac 搜不到设备**：确认在同一局域网且代理软件（如 FlClash TUN）已绕行 `192.168.0.0/16`、`224.0.0.0/4` 与 `*.local`；可在系统托盘右键点击 **「刷新 AirPlay 广播（重启 Bonjour）」**。
- **Mac 端提示辅助功能已勾选但无法移动鼠标**：多为重签/升级后 TCC 缓存失效，在「系统设置 → 隐私与安全性 → 辅助功能」中用 `-` 移除再重新添加即可。
- **实时遥测 & 日志**：`%TEMP%\Airflow.log`（Mac 伴侣日志在 `/tmp/airflow-companion.log`）。

---

## 文档与许可

- 架构与 CI/CD 说明：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- 构建与开发指南：[DEVELOPING.md](DEVELOPING.md)
- 更新日志：[CHANGELOG.md](CHANGELOG.md)
- 开源许可：[MIT](LICENSE)
- 致谢：[UxPlay](https://github.com/FDH2/UxPlay)（GPL-3.0）、[yztshh/Uxplay-airplay](https://github.com/yztshh/Uxplay-airplay)、[Deskflow](https://github.com/deskflow/deskflow)（GPL-3.0）
