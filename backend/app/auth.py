"""Password hashing, signed sessions and authorization for Concilia AI."""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import Header, HTTPException

logger = logging.getLogger(__name__)

PASSWORD_MIN_LENGTH = 12
PASSWORD_ITERATIONS = 600_000
SESSION_DURATION = 8 * 60 * 60
_LEGACY_ADMIN_IDS = {"user_fernando_sousa_admin", "user_rodrigo_penhalves_admin"}


def _load_or_create_persisted_secret() -> bytes:
    """Persist a randomly generated 256-bit secret in DATA_DIR for Azure App Service when SECRET_KEY is unset."""
    from app.config import DATA_DIR

    secret_file = Path(DATA_DIR) / ".session_secret"
    try:
        if secret_file.exists():
            existing = secret_file.read_text(encoding="utf-8").strip()
            if len(existing) >= 32:
                return existing.encode()
        generated = secrets.token_hex(32)
        secret_file.parent.mkdir(parents=True, exist_ok=True)
        secret_file.write_text(generated, encoding="utf-8")
        try:
            os.chmod(secret_file, 0o600)
        except OSError:
            pass
        logger.warning(
            "SECRET_KEY nao configurado no ambiente Azure; chave aleatoria persistida em %s. "
            "Recomenda-se definir SECRET_KEY nas Variaveis de Ambiente do App Service.",
            secret_file,
        )
        return generated.encode()
    except OSError:
        logger.warning("Nao foi possivel persistir .session_secret; usando chave efemera nesta instancia.")
        return secrets.token_bytes(32)


@lru_cache(maxsize=1)
def session_secret() -> bytes:
    """Require an explicit shared key when ENVIRONMENT=production; auto-persist on Azure App Service if unset."""
    configured = (os.getenv("SECRET_KEY") or os.getenv("CONCILIA_SECRET_KEY") or "").strip()
    strict_production = os.getenv("ENVIRONMENT", "").lower() == "production"
    on_azure = bool(os.getenv("WEBSITE_SITE_NAME"))
    if configured:
        digest = hashlib.sha256(configured.encode()).hexdigest()
        if len(configured) < 32 or digest in _LEGACY_SECRET_DIGESTS:
            raise RuntimeError("Configure SECRET_KEY com uma chave aleatória de pelo menos 32 caracteres.")
        return configured.encode()
    if on_azure:
        return _load_or_create_persisted_secret()
    if strict_production:
        raise RuntimeError("Configure SECRET_KEY antes de iniciar o Concilia AI em produção.")
    return secrets.token_bytes(32)


_LEGACY_SECRET_DIGESTS = frozenset({
    "870bc611af68a3e8e970a2561730191ec09e13689cc45d64c075bdd91258b3f6",
    "2d7f907fe59fa22c2a291be692ed3145898f74c00b93feefe9293359c30188d1",
})


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, hashed: str) -> bool:
    try:
        if hashed.startswith("pbkdf2_sha256$"):
            _, iterations, salt, expected = hashed.split("$", 3)
            rounds = int(iterations)
        else:
            salt, expected = hashed.split(":", 1)
            rounds = 100_000
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), rounds)
        return hmac.compare_digest(expected, digest.hex())
    except (AttributeError, TypeError, ValueError):
        return False


def account_requires_reset(user: Dict[str, Any]) -> bool:
    return user["id"] in _LEGACY_ADMIN_IDS and not user["password_hash"].startswith("pbkdf2_sha256$")


def _session_version(password_hash: str) -> str:
    return hmac.new(session_secret(), password_hash.encode(), hashlib.sha256).hexdigest()


def create_access_token(user_data: Dict[str, Any], expires_in_seconds: int = SESSION_DURATION) -> str:
    payload = {
        "sub": user_data["id"],
        "name": user_data["name"],
        "email": user_data["email"],
        "role": user_data["role"],
        "exp": int(time.time()) + expires_in_seconds,
        "version": _session_version(user_data["password_hash"]),
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    signature = hmac.new(session_secret(), encoded.encode(), hashlib.sha256).hexdigest()
    return f"{encoded}.{signature}"


def decode_access_token(token: str) -> Optional[Dict[str, Any]]:
    if len(token) > 8192:
        return None
    try:
        encoded, signature = token.split(".", 1)
        expected = hmac.new(session_secret(), encoded.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        if payload["exp"] <= int(time.time()) or not isinstance(payload["version"], str):
            return None
        return payload
    except (KeyError, TypeError, ValueError):
        return None


def get_current_user(authorization: Optional[str] = Header(None)) -> Dict[str, Any]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Sessão não informada. Faça login para continuar.")
    payload = decode_access_token(authorization[7:].strip())
    if not payload:
        raise HTTPException(401, "Sessão inválida ou expirada. Faça login novamente.")

    from app.database import get_connection

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT id, name, email, role, is_active, password_hash FROM users WHERE id = ?",
            (payload["sub"],),
        ).fetchone()
    finally:
        conn.close()
    if (
        not row or not row["is_active"] or account_requires_reset(row)
        or not hmac.compare_digest(payload["version"], _session_version(row["password_hash"]))
    ):
        raise HTTPException(401, "Sessão inválida ou expirada. Faça login novamente.")
    return {
        "id": row["id"], "name": row["name"], "email": row["email"],
        "role": row["role"], "is_active": True,
    }


def require_authenticated_user(authorization: Optional[str] = Header(None)) -> Dict[str, Any]:
    return get_current_user(authorization)


def require_admin(authorization: Optional[str] = Header(None)) -> Dict[str, Any]:
    user = get_current_user(authorization)
    if user["role"] != "ADMIN":
        raise HTTPException(403, "Acesso restrito ao Administrador.")
    return user


def assert_job_owner(conn, job_id: str, user: Dict[str, Any]):
    row = conn.execute("SELECT id, user_id, expires_at FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Documento não encontrado.", headers={"X-Concilia-Job-Status": "missing"})
    if row["user_id"] != user["id"]:
        raise HTTPException(403, "Acesso negado: este documento pertence a outro usuário.")
    from app.retention import is_expired

    if is_expired(row["expires_at"]):
        raise HTTPException(
            404, "O prazo de retenção deste documento expirou.", headers={"X-Concilia-Job-Status": "expired"}
        )
    return row
