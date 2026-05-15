"""Build script per FatturaSmart Desktop su Windows.

Esegue PyInstaller con il file `build_windows.spec` e pulisce gli artefatti
intermedi. Da eseguire SU WINDOWS (PyInstaller produce un eseguibile per il
sistema su cui gira: cross-compile non supportato senza Wine).

Output: dist/FatturaSmart.exe

Uso:
    pip install -r requirements.txt
    pip install pyinstaller
    python build_windows.py

Per la modalità debug (utile se l'exe finale crasha all'avvio):
    python build_windows.py --debug
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


HERE = Path(__file__).resolve().parent


def _check_platform() -> None:
    if sys.platform != "win32":
        print(
            "ATTENZIONE: non sei su Windows. PyInstaller produrrà un eseguibile per\n"
            f"il tuo sistema corrente ({sys.platform}), non un .exe Windows.\n"
            "Per il build Windows reale, esegui questo script su una macchina Windows.\n"
            "Procedo comunque (utile per smoke test su WSL/Linux)...\n"
        )


def _check_dependencies() -> None:
    """Verifica che PyInstaller sia installato. Tenta install automatico se manca."""
    try:
        import PyInstaller  # noqa: F401
        print(f"PyInstaller: OK")
    except ImportError:
        print("PyInstaller non trovato. Installo...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyinstaller"])

    try:
        import webview  # noqa: F401
    except ImportError:
        print("ATTENZIONE: pywebview non è installato nel venv corrente. Run:")
        print(f"    {sys.executable} -m pip install -r requirements.txt")
        sys.exit(1)


def _clean_build_dirs() -> None:
    """Rimuove build/ e dist/ precedenti per build pulito."""
    for d in ("build", "dist"):
        p = HERE / d
        if p.exists():
            print(f"Rimuovo {p}")
            shutil.rmtree(p, ignore_errors=True)


def _run_pyinstaller(debug: bool = False) -> None:
    cmd = [
        sys.executable, "-m", "PyInstaller",
        str(HERE / "build_windows.spec"),
        "--noconfirm",
        "--clean",
    ]
    if debug:
        cmd += ["--log-level", "DEBUG"]
    print("$ " + " ".join(cmd))
    subprocess.check_call(cmd, cwd=str(HERE))


def _report() -> None:
    """Stampa info sull'output prodotto."""
    dist = HERE / "dist"
    if not dist.exists():
        print("ERRORE: cartella dist/ non esiste, build fallito")
        sys.exit(1)
    files = list(dist.iterdir())
    print("\nFile prodotti in dist/:")
    for f in files:
        size_mb = f.stat().st_size / (1024 * 1024)
        print(f"  {f.name}   {size_mb:.1f} MB")

    # Nome eseguibile atteso
    if sys.platform == "win32":
        exe = dist / "FatturaSmart.exe"
        cmd_run = str(exe)
    else:
        exe = dist / "FatturaSmart"
        cmd_run = f"./{exe.relative_to(HERE)}"

    if exe.exists():
        print(f"\nEseguibile pronto: {exe}")
        print(f"Lancia con: {cmd_run}")
    else:
        print(f"\nATTENZIONE: file {exe.name} non trovato in dist/. Controlla i log sopra.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build FatturaSmart Desktop")
    parser.add_argument("--debug", action="store_true", help="Build con log debug + console abilitata")
    parser.add_argument("--no-clean", action="store_true", help="Non rimuovere build/dist precedenti")
    args = parser.parse_args()

    _check_platform()
    _check_dependencies()
    if not args.no_clean:
        _clean_build_dirs()
    _run_pyinstaller(debug=args.debug)
    _report()
    return 0


if __name__ == "__main__":
    sys.exit(main())
