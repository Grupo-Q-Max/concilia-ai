"""Build when requested and serve the exported frontend and API together."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true", help="Compile a interface antes de iniciar.")
    options = parser.parse_args()
    root = Path(__file__).resolve().parent
    frontend = root / "frontend"
    if options.build or not (frontend / "out" / "index.html").is_file():
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
        if npm is None:
            parser.error("Instale o Node.js 22 para compilar o frontend.")
        subprocess.run([npm, "ci"], cwd=frontend, check=True)
        subprocess.run([npm, "run", "build"], cwd=frontend, check=True)
    sys.path.insert(0, str(root / "backend"))
    from app import config  # Carrega o .env antes de ler HOST e PORT.

    host = os.getenv("HOST", "127.0.0.1")
    port = os.getenv("PORT", "8000")
    print(f"Concilia AI em http://{host}:{port}", flush=True)
    command = [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", host, "--port", port]
    try:
        return subprocess.call(command, cwd=root)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
