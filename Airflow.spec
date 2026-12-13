# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 目录模式打包配置（Airflow v3.0+，极速启动）
# 用法: pyinstaller --clean --noconfirm Airflow.spec
# 产物: dist\Airflow\Airflow.exe

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    # --onedir 模式直接将 uxplay、图标与 Mac 伴侣资源留在 _internal/ 下，启动零解压开销
    datas=[
        ('uxplay', 'uxplay'),
        ('app_icon.ico', '.'),
        ('app_icon.png', '.'),
        ('deskflow-portable.zip', '.'),
        ('mac', 'mac'),
    ],
    hiddenimports=['PyQt6.QtCore', 'PyQt6.QtGui', 'PyQt6.QtWidgets'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'unittest', 'pydoc'],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Airflow',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='app_icon.ico',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Airflow',
)
