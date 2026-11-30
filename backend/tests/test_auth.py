import unittest
import sys
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.auth import (
    hash_password,
    verify_password,
    create_access_token,
    decode_access_token
)
from app.database import get_connection

class TestAuthSecurity(unittest.TestCase):
    def test_password_hashing(self):
        pwd = "MinhaSenhaForte@2026"
        hashed = hash_password(pwd)
        self.assertNotEqual(pwd, hashed)
        self.assertTrue(verify_password(pwd, hashed))
        self.assertFalse(verify_password("SenhaErrada", hashed))

    def test_token_creation_and_expiration(self):
        user = {
            "id": "u123",
            "name": "Fernando Sousa",
            "email": "fernando.sousa@grupoqmax.com.br",
            "role": "ADMIN"
        }
        token = create_access_token(user, expires_in_seconds=3600)
        self.assertIn(".", token)

        payload = decode_access_token(token)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["sub"], "u123")
        self.assertEqual(payload["email"], "fernando.sousa@grupoqmax.com.br")
        self.assertEqual(payload["role"], "ADMIN")

        # Test expired token
        exp_token = create_access_token(user, expires_in_seconds=-10)
        self.assertIsNone(decode_access_token(exp_token))

    def test_seeded_users(self):
        conn = get_connection()
        f_user = conn.execute("SELECT * FROM users WHERE LOWER(email) = 'fernando.sousa@grupoqmax.com.br'").fetchone()
        self.assertIsNotNone(f_user)
        self.assertEqual(f_user["name"], "Fernando de Sousa Silva")
        self.assertEqual(f_user["role"], "ADMIN")
        self.assertTrue(verify_password("QMax@2026", f_user["password_hash"]))

        r_user = conn.execute("SELECT * FROM users WHERE LOWER(email) = 'rodrigo@grupoqmax.com.br'").fetchone()
        self.assertIsNotNone(r_user)
        self.assertEqual(r_user["role"], "ADMIN")
        self.assertTrue(verify_password("QMax@2026", r_user["password_hash"]))

if __name__ == "__main__":
    unittest.main()
