# PyInstaller-Bauplan: erzeugt dist/Bildsucher/ (portabler Ordner, keine Installation nötig)
from PyInstaller.utils.hooks import collect_all, copy_metadata
import os
datas, binaries, hidden = [("index.html", ".")], [], []
if os.path.isfile("version.txt"):  # vom GitHub-Build geschrieben
    datas.append(("version.txt", "."))
if os.path.isdir("gesichtsmodelle"):  # vom GitHub-Build heruntergeladen
    datas.append(("gesichtsmodelle", "gesichtsmodelle"))
if os.path.isdir("static"):  # Oberfläche: Skripte, Schriften, Bilder
    datas.append(("static", "static"))
for pkg in ["imageio_ffmpeg", "send2trash", "sentence_transformers", "transformers", "tokenizers", "safetensors", "huggingface_hub", "pillow_heif", "kernels"]:
    try:
        d, b, h = collect_all(pkg); datas += d; binaries += b; hidden += h
    except Exception:
        pass
for pkg in ["torch", "transformers", "tokenizers", "tqdm", "regex", "requests", "packaging", "filelock",
            "numpy", "imageio-ffmpeg", "send2trash", "huggingface_hub", "safetensors", "pyyaml", "sentence_transformers", "scipy", "scikit-learn"]:
    try:
        datas += copy_metadata(pkg)
    except Exception:
        pass
a = Analysis(["app.py"], datas=datas, binaries=binaries, hiddenimports=hidden + ["meta", "autostart", "send2trash"],
             excludes=["tkinter", "matplotlib", "IPython", "pytest", "tensorboard", "torchvision", "torchaudio"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Bildsucher", console=True, icon=None)
coll = COLLECT(exe, a.binaries, a.datas, name="Bildsucher")
