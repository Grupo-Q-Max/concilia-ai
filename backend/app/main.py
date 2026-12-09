"""
CONCILIA AI - FastAPI Main Application & Static Frontend Server
Serves both the REST API and the pre-compiled Next.js frontend.
"""
import asyncio
import logging
import os
import sys
from contextlib import suppress
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from app.database import init_db
from app.api.routes import router
from app.api.audit_history_routes import purge_audit_history, router as audit_history_router
from app.api.payroll_routes import router as payroll_router
from app.api.companies_extras_routes import router as companies_extras_router
from app.api.activity_routes import (
    router as activity_router,
    describe_api_action,
    record_user_activity_async,
    touch_online_user,
)

# CONCILIA_V5_LOCAL_SECURITY_30A5A
from app.local_security_v5 import (
    ALLOWED_ORIGINS,
    LocalSecurityMiddlewareV5,
    safe_static_path
)

app = FastAPI(
    title="CONCILIA AI",
    description="Sistema Profissional de Conciliação Contábil Automática com Auditoria Matemática",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Accept", "Authorization"],
)

app.add_middleware(GZipMiddleware, minimum_size=500, compresslevel=5)
app.add_middleware(LocalSecurityMiddlewareV5)


@app.middleware("http")
async def activity_audit_middleware(request, call_next):
    response = await call_next(request)
    try:
        path = request.url.path or ""
        if path.startswith("/api/") and response.status_code < 400:
            auth_hdr = request.headers.get("authorization")
            if auth_hdr and auth_hdr.lower().startswith("bearer "):
                from app.auth import decode_access_token
                user_payload = decode_access_token(auth_hdr.split(" ", 1)[1].strip())
                if user_payload:
                    touch_online_user(user_payload)
                    action_info = describe_api_action(request.method, path)
                    if action_info:
                        act_code, mod, label = action_info
                        record_user_activity_async(user_payload, act_code, mod, label)
    except Exception:
        pass
    return response

_startup_db_error = None

def _bg_init_db():
    global _startup_db_error
    try:
        init_db()
        _startup_db_error = None
    except Exception as exc:
        import traceback
        _startup_db_error = f"{type(exc).__name__}: {exc}"
        print(f"[CONCILIA AI] Startup DB initialization warning: {_startup_db_error}", flush=True)
        traceback.print_exc()


@app.on_event("startup")
def startup_event():
    import threading
    threading.Thread(target=_bg_init_db, daemon=True).start()


async def _maintain_audit_history():
    while True:
        try:
            await asyncio.to_thread(purge_audit_history)
        except Exception as error:
            logging.getLogger(__name__).warning("Audit history cleanup failed (%s).", type(error).__name__)
        await asyncio.sleep(15 * 60)


@app.on_event("startup")
async def start_audit_history_cleanup():
    app.state.audit_history_cleanup = asyncio.create_task(_maintain_audit_history())


@app.on_event("shutdown")
async def stop_audit_history_cleanup():
    task = app.state.audit_history_cleanup
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


@app.get("/api/health")
def health_check():
    from app.database import get_connection
    from app.config import DB_TYPE, DB_HOST, DB_NAME, DATABASE_URL
    engine = "mysql" if (DB_TYPE == "mysql" or (DB_HOST and DB_NAME)) else (
        "postgresql" if (DATABASE_URL and DATABASE_URL.startswith(("postgresql://", "postgres://"))) else "sqlite"
    )
    try:
        conn = get_connection()
        try:
            conn.execute("SELECT 1").fetchone()
        finally:
            conn.close()
        ocr_ok = False
        ocr_err = None
        try:
            import pypdfium2  # noqa: F401
            try:
                from rapidocr import RapidOCR  # noqa: F401
            except ImportError:
                from rapidocr_onnxruntime import RapidOCR  # noqa: F401
            ocr_ok = True
        except Exception as oexc:
            ocr_err = f"{type(oexc).__name__}: {oexc}"
        return {
            "status": "ok",
            "database": engine,
            "db_connected": True,
            "ocr_available": ocr_ok,
            **({"ocr_error": ocr_err} if ocr_err else {}),
        }
    except Exception as exc:
        return {
            "status": "degraded",
            "database": engine,
            "db_connected": False,
            "error": f"{type(exc).__name__}: {exc}",
            "startup_error": _startup_db_error
        }

# Include REST API routers
app.include_router(router)
app.include_router(audit_history_router, prefix="/api")
app.include_router(payroll_router, prefix="/api")
app.include_router(companies_extras_router)
app.include_router(activity_router)

# Locate frontend static build directory
# Check in bundled PyInstaller sys._MEIPASS or standard relative paths
if hasattr(sys, "_MEIPASS"):
    STATIC_DIR = Path(sys._MEIPASS) / "frontend_out"
else:
    STATIC_DIR = Path(__file__).resolve().parent.parent.parent / "frontend" / "out"

class ImmutableStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200 and path.startswith("static/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


if STATIC_DIR.exists():
    app.mount("/_next", ImmutableStaticFiles(directory=str(STATIC_DIR / "_next")), name="next_static")
    
    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        # Don't intercept API calls
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(
                status_code=404,
                detail="Rota nao encontrada."
            )
        try:
            file_path = safe_static_path(
                STATIC_DIR,
                full_path
            )
        except (ValueError, OSError):
            raise HTTPException(
                status_code=403,
                detail="Caminho nao autorizado."
            )
        if file_path.is_file():
            headers = (
                {"Cache-Control": "no-cache, no-store, must-revalidate"}
                if file_path.suffix.lower() == ".html"
                else {}
            )
            return FileResponse(file_path, headers=headers)
        try:
            index_file = safe_static_path(
                STATIC_DIR,
                "index.html"
            )
        except (ValueError, OSError):
            raise HTTPException(
                status_code=403,
                detail="Caminho nao autorizado."
            )
        if index_file.exists():
            return FileResponse(
                index_file,
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"}
            )
        return {"error": "Frontend build not found"}
else:
    @app.get("/")
    def index():
        return {
            "app": "CONCILIA AI Backend",
            "status": "Online",
            "docs": "/docs",
            "message": "Frontend static files not found."
        }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
