"""Authentication and user management API."""

import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Header, HTTPException

from app.database import get_connection


router = APIRouter()

# ==============================================================================
# MÓDULO DE AUTENTICAÇÃO E CONTROLE DE ACESSO (MULTI-USUÁRIO)
# ==============================================================================

@router.post("/auth/login")
def login_endpoint(payload: Dict[str, Any]):
    """Autentica o usuário com e-mail e senha, retornando token JWT e perfil."""
    from app.auth import account_requires_reset, verify_password, create_access_token
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))

    if not 1 <= len(email) <= 255 or not 1 <= len(password) <= 1024:
        raise HTTPException(400, "E-mail e senha são obrigatórios.")

    conn = get_connection()
    try:
        user = conn.execute("SELECT * FROM users WHERE LOWER(email) = LOWER(?)", (email,)).fetchone()
    finally:
        conn.close()
    if not user:
        raise HTTPException(401, "E-mail ou senha incorretos.")

    if not user["is_active"]:
        raise HTTPException(403, "Acesso desativado. Contate o administrador do sistema.")

    if account_requires_reset(user):
        raise HTTPException(403, "Esta conta precisa de uma nova senha. Contate o administrador.")

    if not verify_password(password, user["password_hash"]):
        raise HTTPException(401, "E-mail ou senha incorretos.")

    u_data = {
        "id": user["id"],
        "name": user["name"],
        "email": user["email"],
        "role": user["role"]
    }
    token = create_access_token(dict(user))
    try:
        from app.api.activity_routes import touch_online_user, record_user_activity_async
        touch_online_user(u_data, current_module="Login")
        record_user_activity_async(u_data, "LOGIN", "SISTEMA", "Entrou no sistema")
    except Exception:
        pass
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": u_data
    }


@router.get("/auth/me")
def get_me_endpoint(authorization: Optional[str] = Header(None)):
    """Retorna os dados do usuário autenticado a partir do token."""
    from app.auth import get_current_user
    return get_current_user(authorization)


@router.get("/auth/users")
def list_users_endpoint(authorization: Optional[str] = Header(None)):
    """Lista todos os usuários cadastrados (apenas para perfil ADMIN)."""
    from app.auth import get_current_user
    current = get_current_user(authorization)
    if current.get("role") != "ADMIN":
        raise HTTPException(403, "Acesso restrito ao Administrador.")

    conn = get_connection()
    try:
        rows = conn.execute("SELECT id, name, email, role, is_active, created_at FROM users ORDER BY name ASC").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@router.post("/auth/users")
def create_user_endpoint(payload: Dict[str, Any], authorization: Optional[str] = Header(None)):
    """Cria um novo usuário no sistema (apenas para perfil ADMIN)."""
    from app.auth import PASSWORD_MIN_LENGTH, get_current_user, hash_password
    current = get_current_user(authorization)
    if current.get("role") != "ADMIN":
        raise HTTPException(403, "Apenas o Administrador pode cadastrar novos usuários.")

    name = str(payload.get("name", "")).strip()
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))
    role = str(payload.get("role", "ANALYST")).strip().upper()
    if role not in ("ADMIN", "ANALYST"):
        role = "ANALYST"

    if not name or not email or not password:
        raise HTTPException(400, "Nome, e-mail e senha inicial são obrigatórios.")
    if not PASSWORD_MIN_LENGTH <= len(password) <= 1024:
        raise HTTPException(400, "A senha deve ter no mínimo 6 caracteres.")

    conn = get_connection()
    try:
        exists = conn.execute("SELECT id FROM users WHERE LOWER(email) = LOWER(?)", (email,)).fetchone()
        if exists:
            raise HTTPException(400, f"O e-mail '{email}' já está em uso por outro usuário.")

        uid = f"user_{uuid.uuid4().hex[:12]}"
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        pwd_hash = hash_password(password)

        with conn:
            conn.execute(
                "INSERT INTO users (id, name, email, password_hash, role, is_active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                (uid, name, email, pwd_hash, role, now)
            )
    finally:
        conn.close()

    return {
        "success": True,
        "message": f"Usuário '{name}' criado com sucesso!",
        "user": {
            "id": uid,
            "name": name,
            "email": email,
            "role": role,
            "is_active": True,
            "created_at": now
        }
    }


@router.patch("/auth/users/{user_id}")
def update_user_endpoint(user_id: str, payload: Dict[str, Any], authorization: Optional[str] = Header(None)):
    """Altera dados, status ou senha de um usuário (apenas para perfil ADMIN)."""
    from app.auth import PASSWORD_MIN_LENGTH, get_current_user, hash_password
    current = get_current_user(authorization)
    if current.get("role") != "ADMIN":
        raise HTTPException(403, "Apenas o Administrador pode editar usuários.")

    conn = get_connection()
    try:
        target = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not target:
            raise HTTPException(404, "Usuário não encontrado.")

        if current["id"] == user_id and (payload.get("is_active") is False or str(payload.get("role", "")).upper() == "ANALYST"):
            raise HTTPException(400, "Você não pode desativar o seu próprio acesso de administrador.")

        with conn:
            if "name" in payload and payload["name"]:
                conn.execute("UPDATE users SET name = ? WHERE id = ?", (str(payload["name"]).strip(), user_id))
            if "role" in payload and str(payload["role"]).upper() in ("ADMIN", "ANALYST"):
                conn.execute("UPDATE users SET role = ? WHERE id = ?", (str(payload["role"]).upper(), user_id))
            if "is_active" in payload:
                conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (1 if payload["is_active"] else 0, user_id))
            if "password" in payload and payload["password"]:
                if not PASSWORD_MIN_LENGTH <= len(str(payload["password"])) <= 1024:
                    raise HTTPException(400, "A nova senha deve ter no mínimo 6 caracteres.")
                new_hash = hash_password(str(payload["password"]))
                conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user_id))
    finally:
        conn.close()

    return {"success": True, "message": "Usuário atualizado com sucesso."}


@router.post("/auth/change-password")
def change_password_endpoint(payload: Dict[str, Any], authorization: Optional[str] = Header(None)):
    """Permite ao usuário autenticado alterar sua própria senha."""
    from app.auth import PASSWORD_MIN_LENGTH, get_current_user, verify_password, hash_password
    current = get_current_user(authorization)
    old_pwd = str(payload.get("old_password", ""))
    new_pwd = str(payload.get("new_password", ""))

    if not 1 <= len(old_pwd) <= 1024 or not new_pwd:
        raise HTTPException(400, "Senha atual e nova senha são obrigatórias.")
    if not PASSWORD_MIN_LENGTH <= len(new_pwd) <= 1024:
        raise HTTPException(400, "A nova senha deve ter no mínimo 6 caracteres.")

    conn = get_connection()
    try:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (current["id"],)).fetchone()
        if not verify_password(old_pwd, row["password_hash"]):
            raise HTTPException(400, "A senha atual informada está incorreta.")

        with conn:
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new_pwd), current["id"]))
    finally:
        conn.close()

    return {"success": True, "message": "Sua senha foi alterada com sucesso!"}
