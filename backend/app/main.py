"""
CONCILIA AI - FastAPI Main Application & Static Frontend Server
Serves both the REST API and the pre-compiled Next.js frontend.
"""
import asyncio
import logging
import sys
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from uuid import uuid4
from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse

from app.auth import session_secret
from app.database import get_connection, init_db
from app.operations_security_v5 import MAX_REQUEST_BYTES
from app.retention import MAINTENANCE_INTERVAL_SECONDS, initialize_legacy_expirations, run_maintenance, utc_now
from app.engine.document_ocr import release_idle_ocr_engine
from app.api.routes import router
from app.api.auth_routes import router as auth_router
from app.api.audit_routes import router as audit_router
from app.api.audit_history_routes import router as audit_history_router
from app.api.bank_routes import router as bank_router
from app.api.balance_sheet_routes import router as balance_sheet_router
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

logger = logging.getLogger(__name__)
ledger_read_logger = logging.getLogger("uvicorn.error")


def initialize_database():
    init_db()
    conn = get_connection()
    try:
        initialize_legacy_expirations(conn, utc_now())
    finally:
        conn.close()


async def maintain_retention():
    while True:
        try:
            await run_in_threadpool(run_maintenance)
            if await run_in_threadpool(release_idle_ocr_engine):
                logger.info("Idle OCR engine unloaded and memory trimmed.")
        except Exception:
            logger.exception("Retention maintenance failed.")
        await asyncio.sleep(MAINTENANCE_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(app):
    session_secret()
    try:
        await run_in_threadpool(initialize_database)
    except Exception:
        logger.exception("Database initialization failed during startup; continuing in degraded mode.")
    maintenance = asyncio.create_task(maintain_retention())
    try:
        yield
    finally:
        maintenance.cancel()
        with suppress(asyncio.CancelledError):
            await maintenance


app = FastAPI(
    title="CONCILIA AI",
    description="Sistema Profissional de Conciliação Contábil Automática com Auditoria Matemática",
    version="1.0.0",
    lifespan=lifespan,
    max_body_size=MAX_REQUEST_BYTES,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Accept", "Authorization"],
    expose_headers=["X-Concilia-Request-ID", "X-Concilia-Job-Status"],
)

app.add_middleware(GZipMiddleware, minimum_size=500, compresslevel=5)
app.add_middleware(LocalSecurityMiddlewareV5)


@app.middleware("http")
async def activity_audit_middleware(request, call_next):
    response = await call_next(request)
    path = request.url.path or ""
    if response.status_code == 404 and request.method == "GET":
        parts = path.split("/")
        if (
            len(parts) == 5 and parts[1:3] == ["api", "reconciliation"]
            and parts[4] in {"summary", "open", "divergences", "supplier-summary"}
        ):
            reason = response.headers.get("X-Concilia-Job-Status")
            reference = uuid4().hex
            response.headers["X-Concilia-Request-ID"] = reference
            ledger_read_logger.warning(
                "ledger_read_404 section=%s reason=%s reference=%s",
                parts[4], reason if reason in {"missing", "expired"} else "unclassified", reference,
            )
    try:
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

@app.get("/api/health")
def health_check():
    from importlib.util import find_spec
    from app.database import database_engine

    engine = database_engine()
    try:
        conn = get_connection()
        try:
            conn.execute("SELECT 1").fetchone()
        finally:
            conn.close()
    except Exception:
        logger.exception("Database readiness check failed.")
        return JSONResponse({"status": "degraded", "database": engine, "db_connected": False}, status_code=503)
    return {
        "status": "ok",
        "app": "CONCILIA AI",
        "version": app.version,
        "database": engine,
        "db_connected": True,
        "ocr_available": all(find_spec(name) is not None for name in ("pypdfium2", "onnxruntime", "rapidocr")),
    }


# Include REST API routers
app.include_router(router)
for workflow_router in (auth_router, audit_router, audit_history_router, bank_router, balance_sheet_router, payroll_router):
    app.include_router(workflow_router, prefix="/api")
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
