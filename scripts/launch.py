"""One-click start (Windows: double-click baslat.bat).

1. checks the Python version;
2. installs requirements.txt into this virtual environment the first time, and again
   whenever the file changes (e.g. after `git pull`);
3. starts the server on 127.0.0.1 only (not reachable from the network), on port 8000 or
   the next free one;
4. opens the browser: the Setup page while the YouTube key is missing, otherwise the
   personas.

If the app is already running, it only opens the browser. Ctrl+C (or closing the window)
stops the server.

    .venv\\Scripts\\python scripts\\launch.py [--port 8000] [--no-browser] [--no-install]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "requirements.txt"
HOST = "127.0.0.1"
MIN_PYTHON = (3, 11)
# no proxy for our own loopback server (a corporate proxy would otherwise get the request)
_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def stamp_path() -> Path:
    return Path(sys.prefix) / ".requirements.sha256"


def requirements_hash(req: Path) -> str:
    return hashlib.sha256(req.read_bytes()).hexdigest()


def requirements_changed(req: Path, stamp: Path) -> bool:
    return not stamp.exists() or stamp.read_text(encoding="utf-8").strip() != requirements_hash(req)


def ensure_requirements(req: Path = REQUIREMENTS, stamp: Path | None = None,
                        run=subprocess.run) -> bool:
    """Install requirements when they changed since the last successful install."""
    stamp = stamp or stamp_path()
    if not requirements_changed(req, stamp):
        return False
    print("Gerekli paketler kuruluyor (ilk seferde birkaç dakika sürebilir)…", flush=True)
    run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(req)],
        check=True)
    stamp.write_text(requirements_hash(req), encoding="utf-8")
    return True


def port_free(port: int, host: str = HOST) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def pick_port(preferred: int, host: str = HOST, tries: int = 20) -> int:
    for port in range(preferred, preferred + tries):
        if port_free(port, host):
            return port
    raise SystemExit(f"{preferred}–{preferred + tries - 1} arasındaki portların hepsi dolu. "
                     "--port ile başka bir port deneyin.")


def health(port: int, timeout: float = 1.5) -> dict | None:
    """Our server's /health on this port, or None (nothing there, or something else)."""
    try:
        with _LOCAL.open(f"http://{HOST}:{port}/api/v1/health", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("status") == "ok" and "version" in data \
        else None


def start_url(port: int, h: dict | None) -> str:
    base = f"http://{HOST}:{port}/"
    # only the free YouTube key is required; the answer engine is free by default
    if h and not h.get("youtube_api_key_configured"):
        return base + "#/setup"
    return base


def _open_when_ready(port: int, open_browser: bool, timeout: float = 120.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        h = health(port)
        if h:
            url = start_url(port, h)
            print(f"\nHazır: {url}\nKapatmak için bu pencerede Ctrl+C'ye basın ya da pencereyi kapatın.\n",
                  flush=True)
            if open_browser:
                webbrowser.open(url)
            return
        time.sleep(0.5)
    print("Sunucu 2 dakikada açılmadı; yukarıdaki kayıtlara bakın.", flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Digital Twin'i başlatır ve tarayıcıda açar.")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true", help="tarayıcıyı açma")
    ap.add_argument("--no-install", action="store_true", help="paket kontrolünü atla")
    args = ap.parse_args(argv)

    if sys.version_info < MIN_PYTHON:
        print(f"Python {'.'.join(map(str, MIN_PYTHON))} veya daha yenisi gerekiyor "
              f"(bu: {sys.version.split()[0]}). python.org'dan yeni sürümü kurun, .venv klasörünü "
              "silin ve baslat.bat'ı tekrar çalıştırın.")
        return 1
    if not args.no_install:
        try:
            ensure_requirements()
        except subprocess.CalledProcessError:
            print("Paket kurulumu başarısız oldu. İnternet bağlantınızı kontrol edip tekrar deneyin.")
            return 1

    existing = health(args.port)
    if existing:
        url = start_url(args.port, existing)
        print(f"Uygulama zaten çalışıyor: {url}")
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    port = pick_port(args.port)
    if port != args.port:
        print(f"{args.port} portu dolu; {port} kullanılıyor.")
    sys.path.insert(0, str(ROOT / "backend"))
    import uvicorn  # after the install step

    print(f"Digital Twin başlıyor: http://{HOST}:{port}/ (yalnızca bu bilgisayardan erişilebilir)",
          flush=True)
    threading.Thread(target=_open_when_ready, args=(port, not args.no_browser), daemon=True).start()
    uvicorn.run("app.main:app", host=HOST, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
