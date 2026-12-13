<p align="center">
  <img src="app_icon.png" alt="Airflow Icon" width="128" />
</p>

<h1 align="center">Airflow</h1>

<p align="center">
  <b>把你的 Windows 电脑变成 Mac / iPad 的低延迟无线显示器 + 无线 KVM 键鼠控制器</b><br/>
  Mac 端零录屏依赖（100% 原生隔空播放）· 内置低延迟键鼠回控与双向剪贴板 · 免费开源 (MIT)
</p>

<p align="center">
  <a href="README.md">English</a> | <a href="README.zh-CN.md">简体中文</a>
</p>

---

## 为什么做 Airflow？

很多开发者与创作者同时主力使用 **Windows 台式机** 和 **MacBook / iPad**：如果用传统采集卡或单显示器切输入源，主桌面的 Windows 性能与多任务优势会被浪费。

Airflow 把系统原生的 **AirPlay 屏幕镜像** 直接内嵌进 Windows 窗口（或独占显示器），并搭配轻量原生 Swift 菜单栏应用 **Airflow Companion**，让你在投屏窗口里直接用同一套鼠标键盘无缝操控 Mac、自动双向同步剪贴板，一个快捷键瞬间切回 Windows 工作流。

| 特性 | Airflow (v3.1) | 传统 AirPlay 接收器 | Parsec / Sunshine | 纯软件 KVM |
| --- | --- | --- | --- | --- |
| **Mac 端视频依赖** | 无需额外录屏端（原生隔空播放） | 无需 | 需安装主控服务 | 不传输画面 |
| **键鼠回控 Mac** | 内置（`F4` 切换，250Hz 相对位移） | 无 | 内置 | 需单独配置 |
| **双向剪贴板同步** | 自动同步 | 无 | 部分支持 | 支持 |
| **Windows → Mac 键位预设** | `Alt→⌘ / Win→⌥ / Ctrl→⌃` 等 | 无 | 手动调整 | 手动调整 |
| **Hyper-V / WSL 端口冲突自愈** | 启动前探测 + 故障自动切端口 | 常出现连接黑屏 | 不适用 | 不适用 |
| **价格与许可** | **免费开源 (MIT)** | 多数收费 | 商业/闭源 | 不等 |

---

## v3.1.0 核心亮点

- **智能避让 Hyper-V / WSL 保留端口（根治重启黑屏）**：启动前自动探测 TCP `7000/7001/7100` 与 UDP `6000/6001/7011`，遇到系统保留端口段时自动切换空闲端口段 `-p <base>`，并在运行中捕获 `socket failed` 自动重连恢复。
- **完整中英双语体验**：支持「跟随系统 / 简体中文 / English」，完整覆盖 Windows 设置界面、托盘菜单、状态角标、局域网下载页及 Mac 端 `Airflow Companion.app`。
- **彻底移除第三方 Deskflow 残留**：精简安装包体积与后台进程，统一由轻量原生的 `Airflow Companion` 提供键鼠回控与剪贴板同步。
- **默认 D3D11 低延迟渲染 + 秒开体验**：标准 `--onedir` 目录安装 + 后台异步初始化 Bonjour 与防火墙，启动即时显示界面；全新默认启用 `d3d11videosink`。
- **防卡键与防盲控保护**：Windows ↔ Mac 实时同步辅助功能授权状态（`AXIsProcessTrusted`），退出接管严格配对补发 `KeyUp` / `ButtonUp` 并发送 `release_all`，默认仅在投屏画面连接后才允许接管键鼠。

---

## 三步快速上手

### 1. 安装并运行 Windows 端

从 [Releases](https://github.com/tangf9791/Airflow/releases) 下载：
- **推荐**：`Airflow-v*-win64-setup.exe`（标准 Windows 安装包）
- **便携版**：`Airflow-v*-win64-portable.zip`（解压后运行 `Airflow.exe`）

首次运行会自动静默安装 Apple Bonjour（弹出 UAC 请点「是」），并将 `uxplay` 与 `Airflow Link` 写入防火墙放行规则。

### 2. 开启原生隔空播放投屏

在 MacBook 或 iPad 的 **控制中心 → 屏幕镜像** 中选择 **`iPad-Screen`**（可在 `F1` 设置中修改设备名）。

### 3. （可选）用 Windows 键鼠直接操控 Mac

1. 从 [Releases](https://github.com/tangf9791/Airflow/releases) 下载 **`Airflow-Companion-universal.dmg`**（或在 Airflow 中按 **F3** 直接打开局域网下载与配对页）。
2. 双击打开并将 **Airflow Companion** 拖入 **Applications（应用程序）**。
   > 首次打开若 macOS 提示“无法验证开发者”，前往 **系统设置 → 隐私与安全性** 底部点一次 **「仍要打开」** 即可。
3. 打开后通过 Bonjour（`_airflow-link._tcp`）自动发现同网段 Windows 主机，输入 Windows 端显示的 **6 位配对口令**，并按提示开启「辅助功能」与「本地网络」权限。
4. 投屏连接后，点击画面或按 **F4** 即可控制 Mac（再按 **F4** 或切窗自动切回 Windows）。

---

## 快捷键

| 按键 | 作用 |
| --- | --- |
| **F1** | 打开设置面板（视频 / 显示 / Mac 控制 / 常规与语言） |
| **F2** | 切换显示方式（全屏拉伸 ↔ 等比缩放 ↔ 1:1 扩展屏） |
| **F3** | 复制局域网下载链接（`.dmg` 下载与配对页） |
| **F4** | 接管 / 释放 Mac 键鼠（可在设置修改为右 Ctrl / 右 Alt 等） |
| **F5** | 重启投屏服务 |
| **ESC / Q** | 安全退出 Airflow 并清理隐藏光标与按键状态 |

---

## 常见问题排查

- **iPad / Mac 搜不到投屏设备**：
  - 确认处于同一局域网子网；
  - 若开启了代理/VPN（如 FlClash TUN、Tailscale），需绕行局域网段（`192.168.0.0/16`、`10.0.0.0/8`）、组播 `224.0.0.0/4` 与 `*.local`；
  - 可右键系统托盘 → **「刷新 AirPlay 广播（重启 Bonjour）」**。
- **Windows 重启后显示“投屏中”但画面黑屏**：
  - 常见原因为 Hyper-V / WSL 保留了 TCP `7100` 端口。Airflow v3.1.0 会在启动前主动探测并自动切换无冲突的高端口段。
- **Mac 已勾选辅助功能但点击/打字无反应**：
  - 升级替换 `.app` 后旧 TCC 授权可能失效；在 **系统设置 → 隐私与安全性 → 辅助功能** 中选中 `Airflow Companion` 点 **`-`** 移除，再点 **`+`** 重新添加即可。
- **日志路径**：Windows `%TEMP%\Airflow.log` · macOS `/tmp/airflow-companion.log`。

---

## 后续路线图

- **v4.0（规划中）**：在保留零安装 AirPlay 模式的基础上，于 `Airflow Companion` 内增加可选的 **极速直连模式**（`ScreenCaptureKit` + `VideoToolbox` 硬件 H.265 + UDP 低延迟视频流）。

---

## 文档与致谢

- 架构与 CI/CD 说明：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- 从源码构建：[DEVELOPING.md](DEVELOPING.md)
- 更新日志：[CHANGELOG.md](CHANGELOG.md)
- 开源许可：[MIT](LICENSE)
- 致谢：[UxPlay](https://github.com/FDH2/UxPlay)（GPL-3.0）、[yztshh/Uxplay-airplay](https://github.com/yztshh/Uxplay-airplay)
