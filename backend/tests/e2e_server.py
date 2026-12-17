"""Run the compiled app on loopback with a disposable SQLite database."""

import os
import secrets
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with TemporaryDirectory(prefix="concilia-e2e-") as data_dir:
        os.environ.update(
            CONCILIA_DATA_DIR=data_dir,
            DB_TYPE="sqlite",
            ENVIRONMENT="test",
            SECRET_KEY=secrets.token_urlsafe(48),
            WEBSITE_SITE_NAME="",
        )

        import uvicorn
        from app.admin import save_admin
        from app.main import app

        save_admin(os.environ["CONCILIA_E2E_EMAIL"], "Equipe de teste", os.environ["CONCILIA_E2E_PASSWORD"])
        uvicorn.run(app, host="127.0.0.1", port=8013, log_level="warning")
