# 开发与构建

面向想从源码运行或自行打包的开发者。普通用户请直接下载 [Releases](https://github.com/tangf9791/Airseam/releases) 里的安装包或便携 ZIP。

## 环境

- Windows 10/11 x64，Python 3.10+
- [PyQt6](https://pypi.org/project/PyQt6/)、[PyInstaller](https://pyinstaller.org/)
- uxplay 运行环境（Windows 预编译包，GPL-3.0）：
  - 自动：运行 `download_uxplay.ps1`
  - 手动：从 [yztshh/Uxplay-airplay releases](https://github.com/yztshh/Uxplay-airplay/releases)
    下载 `UxPlay-Windows-1.73.6-final.zip`，解压到本目录的 `uxplay\` 子目录
- Apple Bonjour（首次运行 exe 会自动安装；源码运行可手动运行 `uxplay\1-安装Bonjour.bat`）

## 从源码运行

```bat
python -m pip install -r requirements.txt
python main.py
```

## 打包（PyInstaller `--onedir` + 便携包 + 安装向导）

```bat
python -m pip install -r requirements-build.txt
pyinstaller --clean --noconfirm Airseam.spec
```

或直接运行 `build.bat`，产出：
- `dist\Airseam\Airseam.exe`（`--onedir` 秒开目录）
- `dist\Airseam-v3.2.0-win64-portable.zip`（绿色便携包）
- `dist\Airseam-v3.2.0-win64-setup.exe`（若安装 Inno Setup 6）

## 项目结构

| 文件 | 说明 |
| --- | --- |
| `main.py` | Qt 主窗口、热键、uxplay 生命周期、自检仪表盘、Bonjour 自动安装 |
| `win32_hooks.py` | Win32 句柄内嵌、防休眠、全局低层键鼠钩子、隐藏剪贴板探测 |
| `runtime_ops.py` | 端口避让、Bonjour 1067 自愈、`224.0.0.251/32` 路由锁定、健康诊断 |
| `config.py` | 设置定义、持久化、开机自启注册表、历史配置迁移 |
| `settings_dialog.py` | 双语设置面板（视频 / 显示 / Mac 控制 / 常规与网络诊断） |
| `airseam_link.py` | TCP JSON-line 伴侣通信服务与 mDNS `_airseam-link._tcp` 广播 |
| `mac/AirseamCompanion.swift` | 原生 Swift Mac 菜单栏伴侣（`NWBrowser` + `CGEvent` + 剪贴板防泄漏） |
| `Airseam.spec` / `installer/Airseam.iss` | PyInstaller 与 Inno Setup 6 打包配置 |
| `app_icon.ico` / `app_icon.png` | 应用图标 |

## 配置

设置保存在 `%APPDATA%\Airseam\config.json`（旧版 `Airflow` / `iPadScreenReceiver` / `AirMirror` 的配置会自动迁移）。

常用环境变量（临时覆盖，调试用）：

| 变量 | 说明 |
| --- | --- |
| `UXPLAY_EXE` | uxplay.exe 完整路径 |
| `UXPLAY_ARGS` | 完全自定义 uxplay 参数 |
| `UXPLAY_EMBED` | `0` = 独立模式（uxplay 自带全屏窗口） |

## 测试开关

```bat
python -m pytest -v                # 运行全部单元测试
python main.py --smoke 6           # 6 秒后自动退出
python main.py --no-uxplay         # 不启动投屏服务
python main.py --screenshot a.png  # 启动 2 秒后截图
python main.py --standalone        # uxplay 自带全屏窗口模式
```
