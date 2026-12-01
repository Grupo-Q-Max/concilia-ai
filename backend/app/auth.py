"""
CONCILIA AI - Authentication & Multi-User Security Module
Provides PBKDF2-HMAC-SHA256 password hashing, signed session tokens,
and role-based authorization (ADMIN / ANALYST).
"""
import os
import time
import json
import uuid
import hmac
import hashlib
import base64
import sqlite3
from typing import Optional, Dict, Any, List
from fastapi import HTTPException, Header, Depends
from app.config import DATA_DIR, SECRET_KEY

JWT_SECRET = os.getenv("SECRET_KEY") or os.getenv("CONCILIA_SECRET_KEY") or SECRET_KEY or "concilia_ai_secure_secret_key_v1_2026_qmax"

def hash_password(password: str) -> str:
    """Generates a secure PBKDF2-HMAC-SHA256 hash with a unique random salt."""
    salt = os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return f"{salt}:{dk.hex()}"

def verify_password(password: str, hashed: str) -> bool:
    """Verifies a plain text password against a stored PBKDF2 hash."""
    try:
        salt, h = hashed.split(":", 1)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
        return hmac.compare_digest(h, dk.hex())
    except Exception:
        return False

def create_access_token(user_data: Dict[str, Any], expires_in_seconds: int = 60 * 60 * 24 * 7) -> str:
    """Creates a signed HMAC-SHA256 token valid for 7 days."""
    payload = {
        "sub": user_data["id"],
        "name": user_data["name"],
        "email": user_data["email"],
        "role": user_data["role"],
        "exp": int(time.time()) + expires_in_seconds
    }
    payload_bytes = json.dumps(payload, sort_keys=True).encode("utf-8")
    b64_payload = base64.urlsafe_b64encode(payload_bytes).decode("utf-8").rstrip("=")
    sig = hmac.new(JWT_SECRET.encode("utf-8"), b64_payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{b64_payload}.{sig}"

def decode_access_token(token: str) -> Optional[Dict[str, Any]]:
    """Decodes and verifies a token signature and expiration."""
    try:
        b64_payload, sig = token.split(".", 1)
        expected_sig = hmac.new(JWT_SECRET.encode("utf-8"), b64_payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        padded = b64_payload + "=" * ((4 - len(b64_payload) % 4) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("utf-8")).decode("utf-8"))
        if payload.get("exp", 0) < int(time.time()):
            return None
        return payload
    except Exception:
        return None

def get_current_user(authorization: Optional[str] = Header(None)) -> Dict[str, Any]:
    """FastAPI dependency to extract and validate the authenticated user from the Authorization header."""
    if not authorization:
        raise HTTPException(status_code=401, detail="Sessão não informada. Faça login para continuar.")
    
    token = authorization
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
        
    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Sessão inválida ou expirada. Faça login novamente.")
        
    from app.database import get_connection
    conn = get_connection()
    try:
        row = conn.execute("SELECT id, name, email, role, is_active FROM users WHERE id = ?", (payload["sub"],)).fetchone()
    finally:
        conn.close()
    if not row or not row["is_active"]:
        raise HTTPException(status_code=401, detail="Usuário inativo ou inexistente.")
        
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "role": row["role"],
        "is_active": bool(row["is_active"])
    }

def get_optional_user(authorization: Optional[str] = Header(None)) -> Optional[Dict[str, Any]]:
    """Optional user dependency for non-breaking backward compatibility."""
    if not authorization:
        return None
    try:
        return get_current_user(authorization)
    except HTTPException:
        return None


def get_current_user_or_token(authorization: Optional[str] = None, token: Optional[str] = None) -> Dict[str, Any]:
    """Resolves the authenticated user from either the Authorization header or ?token= query parameter."""
    effective_auth = authorization or (f"Bearer {token}" if token else None)
    return get_current_user(effective_auth)


def assert_job_owner(conn, job_id: str, user: Dict[str, Any]):
    """Ensures the requested job exists and belongs strictly to the authenticated user."""
    row = conn.execute("SELECT id, user_id FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Documento não encontrado.")
    if row["user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Acesso negado: este documento pertence a outro usuário.")
    return row

def seed_default_users(conn: sqlite3.Connection):
    """Ensures Fernando and Rodrigo have admin accounts created on startup."""
    default_users = [
        {
            "id": "user_fernando_sousa_admin",
            "name": "Fernando de Sousa Silva",
            "email": "fernando.sousa@grupoqmax.com.br",
            "password": "QMax@2026",
            "role": "ADMIN"
        },
        {
            "id": "user_rodrigo_penhalves_admin",
            "name": "Rodrigo Penhalves",
            "email": "rodrigo@grupoqmax.com.br",
            "password": "QMax@2026",
            "role": "ADMIN"
        }
    ]
    
    for u in default_users:
        existing = conn.execute("SELECT id FROM users WHERE LOWER(email) = LOWER(?)", (u["email"],)).fetchone()
        if not existing:
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            pwd_hash = hash_password(u["password"])
            conn.execute(
                "INSERT INTO users (id, name, email, password_hash, role, is_active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                (u["id"], u["name"], u["email"].lower(), pwd_hash, u["role"], now)
            )
            conn.commit()
