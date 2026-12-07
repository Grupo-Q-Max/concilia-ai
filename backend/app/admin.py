"""Provision or recover an administrator from a trusted server console."""

import argparse
import getpass
import uuid
from datetime import datetime, timezone

from app.auth import PASSWORD_MIN_LENGTH, hash_password
from app.database import get_connection, init_db


def save_admin(email: str, name: str, password: str, *, reset: bool = False) -> None:
    email = email.strip().lower()
    name = name.strip()
    if "@" not in email or len(email) > 255 or not PASSWORD_MIN_LENGTH <= len(password) <= 1024:
        raise ValueError("Informe um e-mail válido e uma senha de 12 a 1024 caracteres.")
    if not reset and not 1 <= len(name) <= 255:
        raise ValueError("Informe o nome do administrador.")
    password_hash = hash_password(password)
    init_db()
    conn = get_connection()
    try:
        with conn:
            user = conn.execute("SELECT id, role FROM users WHERE LOWER(email) = ?", (email,)).fetchone()
            if reset:
                if not user or user["role"] != "ADMIN":
                    raise ValueError("Administrador não encontrado.")
                conn.execute(
                    "UPDATE users SET password_hash = ?, is_active = 1 WHERE id = ?",
                    (password_hash, user["id"]),
                )
            elif user:
                raise ValueError("Este e-mail já está cadastrado. Use --reset para recuperar um administrador.")
            else:
                conn.execute(
                    """INSERT INTO users (id, name, email, password_hash, role, is_active, created_at)
                       VALUES (?, ?, ?, ?, 'ADMIN', 1, ?)""",
                    (str(uuid.uuid4()), name, email, password_hash, datetime.now(timezone.utc).isoformat()),
                )
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", default="")
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    password = getpass.getpass("Nova senha: ")
    if password != getpass.getpass("Confirme a senha: "):
        parser.error("As senhas são diferentes.")
    try:
        save_admin(args.email, args.name, password, reset=args.reset)
    except ValueError as exc:
        parser.error(str(exc))
    print("Administrador configurado.")


if __name__ == "__main__":
    main()
