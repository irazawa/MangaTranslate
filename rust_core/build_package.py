"""Reproducible Windows packager for Batch 6: Rust wheel + PE DLL audit + MangaTranslate.exe.

Usage:
    venv\\Scripts\\python.exe -m rust_core.build_package --update-root-exe --out-dir dist_b6
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import zipfile


REPO_ROOT = Path(__file__).resolve().parents[1]

_ALLOWED_SYS_DLL_RE = re.compile(
    r"^(kernel32|ntdll|msvcrt|ucrtbase|userenv|ws2_32|bcryptprimitives|advapi32|crypt32|"
    r"shell32|ole32|user32|gdi32|rpcrt4|sechost|combase|python3\d*|api-ms-win-[^.]*|ext-ms-[^.]*)\.dll$",
    re.IGNORECASE,
)

_PYINSTALLER_EXCLUDES = (
    "torch",
    "torchvision",
    "torchaudio",
    "cv2",
    "numpy",
    "scipy",
    "PIL",
    "matplotlib",
    "onnx",
    "onnxruntime",
    "ultralytics",
    "diffusers",
    "transformers",
    "timm",
    "rfdetr",
    "sklearn",
    "skimage",
    "pandas",
    "sympy",
    "llvmlite",
    "numba",
    "easyocr",
    "paddleocr",
    "fitz",
    "cryptography",
    "PyQt5.QtWebEngine",
    "PyQt5.QtWebEngineWidgets",
    "PyQt5.QtWebEngineCore",
    "PyQt5.QtMultimedia",
    "PyQt5.QtQml",
    "PyQt5.QtQuick",
    "PyQt5.Qt3DCore",
)


def inspect_pe_imports(data: bytes) -> list[str]:
    """Return imported DLL names from a PE32+ binary byte buffer."""
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe_off:pe_off + 4] != b"PE\x00\x00":
        raise ValueError("Invalid PE signature")
    num_sec = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_sz = struct.unpack_from("<H", data, pe_off + 20)[0]
    opt_off = pe_off + 24
    magic = struct.unpack_from("<H", data, opt_off)[0]
    if magic != 0x20B:
        raise ValueError(f"Expected PE32+ (0x20B), got {hex(magic)}")
    imp_rva, _imp_sz = struct.unpack_from("<II", data, opt_off + 112 + 8)
    if imp_rva == 0:
        return []
    sec_off = opt_off + opt_sz
    sections = []
    for i in range(num_sec):
        s = sec_off + i * 40
        vsize, vaddr, rsize, rptr = struct.unpack_from("<IIII", data, s + 8)
        sections.append((vaddr, max(vsize, rsize), rptr))

    def rva_to_off(rva: int) -> int | None:
        for vaddr, span, rptr in sections:
            if vaddr <= rva < vaddr + span:
                return rptr + (rva - vaddr)
        return None

    off = rva_to_off(imp_rva)
    dlls: list[str] = []
    while off is not None:
        _orig_first, _ts, _fwd, name_rva, _first = struct.unpack_from("<IIIII", data, off)
        if name_rva == 0:
            break
        noff = rva_to_off(name_rva)
        if noff is None:
            break
        end = data.index(b"\x00", noff)
        dlls.append(data[noff:end].decode("ascii", errors="replace"))
        off += 20
    return dlls


def audit_pyd_dlls(dll_names: list[str]) -> list[str]:
    """Return any non-Windows-OS DLL names that would break on a clean Windows PC."""
    return [name for name in dll_names if not _ALLOWED_SYS_DLL_RE.match(name)]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build_wheel(out_dir: Path) -> Path:
    wheels_src = REPO_ROOT / "rust_core" / "target" / "wheels"
    wheels_dst = out_dir / "wheels"
    wheels_dst.mkdir(parents=True, exist_ok=True)
    maturin = Path(sys.executable).parent / "maturin.exe"
    if not maturin.is_file():
        maturin_which = shutil.which("maturin")
        if not maturin_which:
            raise FileNotFoundError("maturin not found in venv or PATH")
        maturin = Path(maturin_which)

    env = os.environ.copy()
    env["VIRTUAL_ENV"] = str(Path(sys.executable).resolve().parents[1])
    cmd = [
        str(maturin),
        "build",
        "--release",
        "--locked",
        "--manifest-path",
        str(REPO_ROOT / "rust_core" / "Cargo.toml"),
        "--interpreter",
        sys.executable,
    ]
    subprocess.run(cmd, cwd=str(REPO_ROOT), env=env, check=True)

    py_tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
    matches = sorted(
        (p for p in wheels_src.glob(f"mangatranslate_rs-*-{py_tag}-*-win_amd64.whl")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not matches:
        raise FileNotFoundError(f"No built wheel matching {py_tag} found in {wheels_src}")
    whl = matches[0]
    with zipfile.ZipFile(whl, "r") as zf:
        pyd_entries = [n for n in zf.namelist() if n.lower().endswith(".pyd")]
        if not pyd_entries:
            raise RuntimeError(f"Wheel {whl.name} contains no .pyd binary")
        for pyd_name in pyd_entries:
            dlls = inspect_pe_imports(zf.read(pyd_name))
            unexpected = audit_pyd_dlls(dlls)
            print(f"[PE AUDIT] {pyd_name}: {dlls}")
            if unexpected:
                raise RuntimeError(f"Non-OS DLL dependencies found in {pyd_name}: {unexpected}")

    dest = wheels_dst / whl.name
    shutil.copy2(whl, dest)
    print(f"[WHEEL] {dest} ({dest.stat().st_size:,} B, sha256={_sha256_file(dest)})")
    return dest


def build_exe(out_dir: Path, update_root_exe: bool = False, max_mb: float = 65.0) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    build_tmp = out_dir / "_pyinstaller_build"
    spec_tmp = out_dir / "_pyinstaller_spec"
    dist_tmp = out_dir / "_pyinstaller_dist"
    for p in (build_tmp, spec_tmp, dist_tmp):
        if p.exists():
            shutil.rmtree(p, ignore_errors=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        "MangaTranslate",
        "--icon",
        str(REPO_ROOT / "src" / "icon.png"),
        "--add-data",
        f"{REPO_ROOT / 'src' / 'icon.png'};src",
        "--hidden-import",
        "src.ui.bootstrap_setup",
        "--hidden-import",
        "src.ui.texts",
        "--hidden-import",
        "src.ui.theme",
        "--hidden-import",
        "src.core.app_info",
        "--workpath",
        str(build_tmp),
        "--specpath",
        str(spec_tmp),
        "--distpath",
        str(dist_tmp),
    ]
    for mod in _PYINSTALLER_EXCLUDES:
        cmd += ["--exclude-module", mod]
    cmd.append(str(REPO_ROOT / "launcher_app.py"))

    try:
        subprocess.run(cmd, cwd=str(REPO_ROOT), check=True)
        built_exe = dist_tmp / "MangaTranslate.exe"
        if not built_exe.is_file():
            raise FileNotFoundError(f"Expected EXE not produced: {built_exe}")
        size_mb = built_exe.stat().st_size / (1024 * 1024)
        if size_mb > max_mb:
            raise RuntimeError(f"MangaTranslate.exe too large: {size_mb:.2f} MiB > {max_mb:.1f} MiB")

        final_exe = out_dir / "MangaTranslate.exe"
        shutil.copy2(built_exe, final_exe)
        digest = _sha256_file(final_exe)
        print(f"[EXE] {final_exe} ({final_exe.stat().st_size:,} B, {size_mb:.2f} MiB, sha256={digest})")

        if update_root_exe:
            root_exe = REPO_ROOT / "MangaTranslate.exe"
            tmp_root = REPO_ROOT / f"MangaTranslate.{os.getpid()}.tmp"
            shutil.copy2(final_exe, tmp_root)
            os.replace(tmp_root, root_exe)
            print(f"[EXE] Updated root {root_exe} (sha256={_sha256_file(root_exe)})")
        return final_exe
    finally:
        for p in (build_tmp, spec_tmp, dist_tmp):
            if p.exists():
                shutil.rmtree(p, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", type=Path, default=REPO_ROOT / "dist")
    parser.add_argument("--skip-wheel", action="store_true")
    parser.add_argument("--skip-exe", action="store_true")
    parser.add_argument("--update-root-exe", action="store_true")
    args = parser.parse_args()

    out_dir = args.out_dir.resolve()
    if not args.skip_wheel:
        build_wheel(out_dir)
    if not args.skip_exe:
        build_exe(out_dir, update_root_exe=args.update_root_exe)


if __name__ == "__main__":
    main()
