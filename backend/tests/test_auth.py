import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.admin import save_admin
from app.auth import create_access_token, decode_access_token, hash_password, session_secret, verify_password
from app.database import get_connection, init_db
from app.main import app
from tests.support import create_test_user


class TestAuthSecurity(unittest.TestCase):
    def test_password_hashing(self):
        password = "test-only-long-passphrase"
        hashed = hash_password(password)
        self.assertNotEqual(password, hashed)
        self.assertTrue(verify_password(password, hashed))
        self.assertFalse(verify_password("incorrect", hashed))

    def test_token_creation_and_expiration(self):
        user = create_test_user()
        token = create_access_token(user, expires_in_seconds=3600)
        payload = decode_access_token(token)
        self.assertEqual(payload["sub"], user["id"])
        self.assertEqual(payload["email"], user["email"])
        self.assertIsNone(decode_access_token(create_access_token(user, expires_in_seconds=-10)))

    def test_fresh_db_requires_provisioning_and_can_reset_admin(self):
        with TemporaryDirectory() as directory, patch("app.database.DB_PATH", Path(directory) / "db.sqlite3"):
            init_db()
            conn = get_connection()
            try:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)
            finally:
                conn.close()

            email = "admin@example.test"
            save_admin(email, "Admin de teste", "test-only-admin-password")
            client = TestClient(app)
            login = client.post("/api/auth/login", json={"email": email, "password": "test-only-admin-password"})
            self.assertEqual(login.status_code, 200)
            token = login.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}
            self.assertEqual(client.get("/api/auth/me", headers=headers).status_code, 200)
            save_admin(email, "", "new-test-only-admin-password", reset=True)
            self.assertEqual(client.get("/api/auth/me", headers=headers).status_code, 401)
            self.assertEqual(client.get("/api/auth/me", params={"token": token}).status_code, 401)

    def test_production_requires_explicit_session_key(self):
        with patch.dict("os.environ", {"ENVIRONMENT": "production", "SECRET_KEY": "", "CONCILIA_SECRET_KEY": ""}):
            session_secret.cache_clear()
            try:
                with self.assertRaises(RuntimeError):
                    session_secret()
            finally:
                session_secret.cache_clear()

    def test_azure_app_service_persists_generated_secret_when_unset(self):
        with TemporaryDirectory() as directory, patch("app.config.DATA_DIR", Path(directory)), patch.dict(
            "os.environ",
            {"ENVIRONMENT": "", "WEBSITE_SITE_NAME": "conciliaai", "SECRET_KEY": "", "CONCILIA_SECRET_KEY": ""},
        ):
            session_secret.cache_clear()
            try:
                first = session_secret()
                self.assertGreaterEqual(len(first), 32)
                session_secret.cache_clear()
                second = session_secret()
                self.assertEqual(first, second)
            finally:
                session_secret.cache_clear()

    def test_legacy_credentials_need_reset(self):
        from app.auth import account_requires_reset

        user = {"id": "user_rodrigo_penhalves_admin", "password_hash": "legacy-placeholder"}
        self.assertTrue(account_requires_reset(user))
        user["password_hash"] = hash_password("fixture-password-after-reset")
        self.assertFalse(account_requires_reset(user))
