from uuid import uuid4

from app.auth import create_access_token, hash_password
from app.database import get_connection


def create_test_user(role="ANALYST", password=None):
    identifier = uuid4().hex
    user = {
        "id": identifier,
        "name": f"Conta de teste {role}",
        "email": f"{identifier}@example.test",
        "role": role,
        "password_hash": hash_password(password) if password else uuid4().hex,
    }
    conn = get_connection()
    try:
        with conn:
            conn.execute(
                """INSERT INTO users (id, name, email, password_hash, role, is_active, created_at)
                   VALUES (?, ?, ?, ?, ?, 1, '2026-01-01')""",
                (user["id"], user["name"], user["email"], user["password_hash"], user["role"]),
            )
    finally:
        conn.close()
    return user


def auth_headers(user):
    return {"Authorization": f"Bearer {create_access_token(user)}"}
