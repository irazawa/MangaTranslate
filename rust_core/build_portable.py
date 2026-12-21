"""Build a Windows portable folder using the project's installed dependencies."""

import hashlib
import runpy
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VERSION = runpy.run_path(str(ROOT / "src/core/app_info.py"))["APP_VERSION"]
OUTPUT = ROOT / "dist" / f"MangaTranslate-Portable-{VERSION}"
# Place the original python.org embeddable ZIP here before building.
PYTHON_ARCHIVE = ROOT / "dist" / "python-3.11.9-embed-amd64.zip"
PYTHON_SHA256 = "009d6bf7e3b2ddca3d784fa09f90fe54336d5b60f0e0f305c37f400bf83cfd3b"
OCR_CACHE = Path.home() / ".cache" / "huggingface" / "hub" / "models--kha-white--manga-ocr-base"


def main():
    if OUTPUT.exists():
        raise SystemExit(f"Output already exists: {OUTPUT}")
    if hashlib.sha256(PYTHON_ARCHIVE.read_bytes()).hexdigest() != PYTHON_SHA256:
        raise SystemExit("Python embedded archive checksum mismatch")
    OUTPUT.mkdir(parents=True)
    runtime = OUTPUT / "runtime"
    with zipfile.ZipFile(PYTHON_ARCHIVE) as archive:
        archive.extractall(runtime)
    (runtime / "python311._pth").write_text(
        "python311.zip\n.\nLib/site-packages\n..\nimport site\n", encoding="utf-8"
    )
    subprocess.run([sys.executable, "rust_core/build_package.py", "--skip-wheel",
                    "--out-dir", str(OUTPUT / "build")], cwd=ROOT, check=True)
    shutil.move(OUTPUT / "build" / "MangaTranslate.exe", OUTPUT / "MangaTranslate.exe")
    shutil.rmtree(OUTPUT / "build")
    files = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    for name in files:
        if name and (name.startswith("src/") or name in ("main.py", "requirements.txt")):
            source = ROOT / name
            destination = OUTPUT / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
    shutil.copytree(ROOT / "src" / "models", OUTPUT / "src" / "models", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("*.lock", "__pycache__"))
    shutil.copytree(ROOT / "venv" / "Lib" / "site-packages", runtime / "Lib" / "site-packages",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "direct_url.json"))
    if OCR_CACHE.is_dir():
        shutil.copytree(OCR_CACHE, OUTPUT / "models-cache" / "huggingface" / "hub" / OCR_CACHE.name,
                        ignore=shutil.ignore_patterns("*.lock"))
    tessdata = ROOT / "tessdata"
    if tessdata.is_dir():
        shutil.copytree(tessdata, OUTPUT / "tessdata")
    (OUTPUT / "BACA-SAYA.txt").write_text(
        "MangaTranslate Portable\n\nBuka MangaTranslate.exe untuk menjalankan aplikasi.\n"
        "Pengaturan dan proyek disimpan terpisah pada folder ini.\n"
        "Layanan terjemahan online memerlukan internet dan API key.\n", encoding="utf-8"
    )
    print(f"Portable folder: {OUTPUT}")


if __name__ == "__main__":
    main()
