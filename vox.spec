# -*- mode: python ; coding: utf-8 -*-
"""Spec PyInstaller di Vox: un solo file, dist/Vox.exe, senza console.

    .\\.venv\\Scripts\\python.exe -m pip install -e ".[build]"
    .\\.venv\\Scripts\\python.exe scripts\\generate_icon.py          # solo se serve rifare l'icona
    .\\.venv\\Scripts\\python.exe -m PyInstaller vox.spec --noconfirm --clean

NiceGUI, pywebview, PyAV, sounddevice e onnxruntime hanno già i loro hook (pyinstaller-hooks-contrib):
qui si aggiunge solo quello che gli hook non coprono. I modelli Whisper non si includono: si scaricano
al primo avvio.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

project_dir = Path(SPECPATH)  # noqa: F821 - lo definisce PyInstaller

a = Analysis(  # noqa: F821
    ["vox_exe.py"],
    # `vox` è installato in modo editabile: si indica src/ per non dipendere da come lo risolve PyInstaller.
    pathex=[str(project_dir / "src")],
    binaries=collect_dynamic_libs("ctranslate2"),
    # Il modello VAD (assets/silero_vad_v6.onnx) è un dato, non codice: `get_vad_model()` lo cerca lì.
    datas=collect_data_files("faster_whisper"),
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Vox",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX rompe le DLL di ctranslate2 e onnxruntime.
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    icon=str(project_dir / "app_icon.ico"),
)
