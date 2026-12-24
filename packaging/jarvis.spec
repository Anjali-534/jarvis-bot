# PyInstaller spec for Jarvis.exe (onedir, windowed). Build with scripts\build.ps1, or:
#     pyinstaller packaging\jarvis.spec --distpath packaging\dist --workpath packaging\build\pyi --noconfirm
# Bundled: the app, COMMANDS.md, example files, the icon, the openWakeWord ONNX models, a voice cache of common
# replies, the alarm sound, the chat window's page (jarvis/frontend/static) with pdfium for scanned PDFs, and only
# the Gmail, Calendar and People Google API documents. Left out: faster-whisper, CTranslate2, PyAV
# (the in-app "Download offline speech engine"), scipy, scikit-learn, torch and other heavy optional packages.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent  # noqa: F821 (PyInstaller provides SPECPATH)


def package_dir(name):
    import importlib.util

    return Path(importlib.util.find_spec(name).origin).parent


datas = [
    (str(ROOT / "COMMANDS.md"), "."),
    (str(ROOT / "routines.example.json"), "."),
    (str(ROOT / "projects.example.json"), "."),
    (str(ROOT / "contacts.example.json"), "."),
    (str(ROOT / "packaging" / "jarvis.ico"), "packaging"),
    (str(ROOT / "packaging" / "jarvis.png"), "packaging"),
    (str(ROOT / "packaging" / "offline_speech.json"), "packaging"),
    (str(ROOT / "jarvis" / "assets" / "alarm.wav"), "jarvis/assets"),
    # English words inside Hindi, by their sounds (jarvis/english_dev.py): CMU Pronouncing Dictionary, BSD licence
    (str(ROOT / "jarvis" / "assets" / "cmudict.dict.gz"), "jarvis/assets"),
    (str(ROOT / "jarvis" / "assets" / "CMUDICT-LICENSE.txt"), "jarvis/assets"),
    (str(ROOT / "jarvis" / "personality.txt"), "jarvis"),  # Jarvis's personality prompt (jarvis/personality.py)
    (str(ROOT / "jarvis" / "frontend" / "static"), "jarvis/frontend/static"),  # the chat window's page and font
]
tts_cache = ROOT / "packaging" / "build" / "tts_cache"
if tts_cache.is_dir():
    datas.append((str(tts_cache), "tts_cache"))
# openWakeWord: only the ONNX models ("hey jarvis", embeddings, mel spectrogram, VAD)
wake = package_dir("openwakeword") / "resources" / "models"
datas += [(str(p), "openwakeword/resources/models") for p in wake.glob("*.onnx")]
# Google API: only Gmail, Calendar and People (Contacts); the full set of discovery documents is ~100 MB
docs = package_dir("googleapiclient") / "discovery_cache" / "documents"
datas += [(str(docs / name), "googleapiclient/discovery_cache/documents")
          for name in ("gmail.v1.json", "calendar.v3.json", "people.v1.json")]
# speech_recognition: the FLAC encoder Google speech needs (not the 40 MB of pocketsphinx data)
sr_dir = package_dir("speech_recognition")
datas += [(str(p), "speech_recognition") for p in sr_dir.glob("flac-win32.exe")]
# the chat window: pdfium for scanned PDF pages; python-docx / python-pptx need their default templates
binaries = [(str(package_dir("pypdfium2_raw") / "pdfium.dll"), "pypdfium2_raw")]
datas += [(str(package_dir("pypdfium2_raw") / "version.json"), "pypdfium2_raw"),
          (str(package_dir("pypdfium2") / "version.json"), "pypdfium2")]
for name in ("docx", "pptx", "customtkinter", "trafilatura", "justext", "htmldate", "courlan", "certifi", "edge_tts",
             "pystray", "win11toast", "dateparser", "livekit"):  # livekit: livekit_ffi.dll (echo cancellation)
    try:
        datas += collect_data_files(name)
    except Exception:
        pass

hiddenimports = (
    collect_submodules("jarvis")
    + collect_submodules("winrt.windows.media.control") + collect_submodules("winrt.windows.devices.radios")
    + collect_submodules("winrt.windows.foundation") + collect_submodules("keyring.backends")
    + collect_submodules("winrt.windows.media.ocr") + collect_submodules("winrt.windows.graphics.imaging")
    + collect_submodules("winrt.windows.storage.streams") + collect_submodules("winrt.windows.globalization")
    + collect_submodules("pypdfium2") + ["pypdfium2_raw", "pypdf", "docx", "pptx", "openpyxl"]
    + ["pyttsx3.drivers", "pyttsx3.drivers.sapi5", "win32timezone", "pystray._win32", "pynput.keyboard._win32",
       "pynput.mouse._win32", "comtypes.stream", "pycaw.pycaw", "pywinauto", "send2trash", "telegram.ext",
       "googleapiclient.discovery", "google_auth_oauthlib.flow", "spotipy", "ddgs", "tavily", "edge_tts",
       "pygame", "pyaudio", "openwakeword.model", "onnxruntime", "PIL.ImageGrab", "dotenv"]
)

excludes = [
    "faster_whisper", "ctranslate2", "av", "torch", "tensorflow", "tflite_runtime", "scipy", "sklearn",
    "matplotlib", "pandas", "IPython", "jupyter", "notebook", "pytest", "_pytest", "sympy", "grpc", "grpcio",
    "google.cloud", "pocketsphinx", "speech_recognition.pocketsphinx-data", "numba", "llvmlite", "cv2",
    "tokenizers", "huggingface_hub", "transformers", "PyQt5", "PyQt6", "PySide2", "PySide6", "wx",
    "nltk", "langchain", "langchain_core", "langchain_text_splitters", "networkx", "numpy.f2py", "numpy.testing",
    "pydoc_data", "lib2to3",
]

a = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "jarvis_app.py")],
    pathex=[str(ROOT)],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz, a.scripts, [], exclude_binaries=True, name="Jarvis", icon=str(ROOT / "packaging" / "jarvis.ico"),
    console=False, upx=False, version=str(ROOT / "packaging" / "build" / "version_info.txt")
    if (ROOT / "packaging" / "build" / "version_info.txt").exists() else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Jarvis", upx=False)  # noqa: F821
