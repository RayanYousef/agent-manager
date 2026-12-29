"""Downloads the Egyptian Tiny Voca voices from their maker, checks every file, builds what must be built, and puts it in place.

    uv run python tools/get_tiny_voca.py

It downloads about 110 MB, 95 MB stay, and it takes five to ten minutes. No account and no accepting of terms is needed.
Versions are fixed, so a later change by the maker does not change what is installed. Restart Agent Manager afterwards.

The voice needs its maker's own version of espeak-ng, which exists only as source code: that needs the free Visual Studio
Build Tools with "Desktop development with C++". Model and Python code: Apache-2.0. espeak-ng: GPL-3.0, it stays a library
of its own that only the helper process (tinyvoca.py) loads.
"""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import tinyvoca  # noqa: E402
from get_voices import fetch, get_all, listed  # noqa: E402

REPO = ("oddadmix/tiny-voca-neural-egyptian-code-switching", "608ae27657690b44f18559a44f68b743e7c5604e")
SOURCE = "espeak-ng-arz.tar.gz"
# ONNX Runtime from its makers on pypi.org, for the Python that this project uses.
RUNTIME_URL = ("https://files.pythonhosted.org/packages/da/50/bcc038601b4c044f07925ac11dc04e8ad4bbea87db9b4b3a2ac0823c6ddb/"
               "onnxruntime-1.32.0-cp314-cp314-win_amd64.whl")
RUNTIME_SHA256 = "2b08ee990d00ab2ee129c5e039f7339963335a4d76f5bd22bfb4f896ae1cec0a"
VSWHERE = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
CMAKE = ("-G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_POLICY_DEFAULT_CMP0091=NEW -DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded "
         "-DUSE_LIBPCAUDIO=OFF -DUSE_LIBSONIC=OFF -DUSE_MBROLA=OFF -DUSE_ASYNC=OFF -DENABLE_TESTS=OFF")
DATA = ("arz_dict", "en_dict", "intonations", "phondata", "phonindex", "phontab", "lang/sem/arz")
# Reads every word form out of the source once, which takes about three minutes; the voice then starts in three seconds.
WORD_LIST = "import sys; sys.path.insert(0, sys.argv[1]); from arz_frontend import lexicon; print(lexicon.for_root(sys.argv[2]).source)"


def build_tools() -> Path:
    found = subprocess.run([str(VSWHERE), "-latest", "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                            "-property", "installationPath"], capture_output=True, text=True).stdout.strip() if VSWHERE.is_file() else ""
    script = Path(found) / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    if not found or not script.is_file():
        raise SystemExit("The voice needs the Visual Studio Build Tools with \"Desktop development with C++\". Nothing was installed.")
    return script


def build(tools: Path, work: Path) -> None:
    """The program with its data in work/program, and the library in work/library."""
    lines = ["@echo off", f'call "{tools}" >nul', 'cd /d "%~dp0"']
    for folder, more in (("program", ""), ("library", "-DBUILD_SHARED_LIBS=ON -DCOMPILE_INTONATIONS=OFF")):
        lines += [f"cmake -S source -B {folder} {CMAKE} {more} || exit /b 1", f"cmake --build {folder} -j 6 || exit /b 1"]
    script = work / "build.cmd"
    script.write_text("\r\n".join(lines) + "\r\n", encoding="ascii")
    done = subprocess.run(["cmd", "/c", str(script)], capture_output=True, text=True, errors="replace")
    if done.returncode:
        raise SystemExit(f"espeak-ng could not be built. Nothing was installed.\n{(done.stdout + done.stderr)[-2000:]}")


def main() -> None:
    engine, tools = tinyvoca.ENGINE, build_tools()
    if sys.version_info[:2] != (3, 14):
        raise SystemExit("Run this with the Python of this project: uv run python tools/get_tiny_voca.py")
    files = listed(*REPO)
    model = tinyvoca.MODEL_DIR / tinyvoca.MODEL
    with tempfile.TemporaryDirectory(prefix="tiny-voca-", ignore_cleanup_errors=True) as folder:
        work = Path(folder)
        print("Downloading ...", flush=True)
        jobs = [(*REPO, files[SOURCE], work / SOURCE), (*REPO, files["LICENSE"], engine / "LICENSE"),
                (*REPO, files["code/tiny_voca/text.py"], engine / "tiny_voca" / "text.py"), (*REPO, files[tinyvoca.MODEL], work / "model")]
        for path, entry in files.items():
            if path.startswith(("code/arz_frontend/", "code/dizione/")):
                jobs.append((*REPO, entry, engine / path.removeprefix("code/")))
            elif path.startswith("phonemizer/"):
                jobs.append((*REPO, entry, engine / path))
        get_all(jobs)
        if not (engine / "onnxruntime").is_dir():
            data = fetch(RUNTIME_URL)
            if hashlib.sha256(data).hexdigest() != RUNTIME_SHA256:
                raise SystemExit("ONNX Runtime is not the one its makers released. Run this again.")
            with zipfile.ZipFile(io.BytesIO(data)) as packed:
                packed.extractall(engine, [name for name in packed.namelist() if name.startswith("onnxruntime")])

        print("Building espeak-ng, about two minutes ...", flush=True)
        with tarfile.open(work / SOURCE) as packed:
            packed.extractall(work / "unpacked", filter="data")
        source = next(path.parent for path in (work / "unpacked").glob("**/CMakeLists.txt") if (path.parent / "tools-arz").is_dir())
        source.rename(work / "source")
        build(tools, work)

        print("Making the word list, about three minutes ...", flush=True)
        surroundings = {**os.environ, "PYTHONUTF8": "1", "XDG_CACHE_HOME": str(engine / "cache")}
        made = subprocess.run([sys.executable, "-c", WORD_LIST, str(engine), str(work / "source")], env=surroundings, capture_output=True, text=True)
        if made.stdout.strip() != "tree":
            raise SystemExit(f"The word list could not be made.\n{made.stderr[-2000:]}")

        espeak = engine / "espeak"
        for name in DATA:
            (espeak / "espeak-ng-data" / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(work / "program" / "espeak-ng-data" / name, espeak / "espeak-ng-data" / name)
        for name in ("gen_rules.py", "paradigms.py"):
            (espeak / "tools-arz").mkdir(exist_ok=True)
            shutil.copyfile(work / "source" / "tools-arz" / name, espeak / "tools-arz" / name)
        shutil.copytree(work / "source" / "tools-arz" / "lexicon", espeak / "tools-arz" / "lexicon", dirs_exist_ok=True)
        shutil.copyfile(work / "source" / "COPYING", espeak / "COPYING")
        shutil.copyfile(work / "program" / "src" / "espeak-ng.exe", espeak / "espeak-ng.exe")
        shutil.copyfile(work / "library" / "src" / "espeak-ng.dll", espeak / "espeak-ng.dll")
        # Written last: the app takes this file as the sign that everything is there.
        tinyvoca.MODEL_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(work / "model", model)
    print(f"Tiny Voca: {len(tinyvoca.VOICES)} Egyptian voices in {engine} and {tinyvoca.MODEL_DIR}")


if __name__ == "__main__":
    main()
