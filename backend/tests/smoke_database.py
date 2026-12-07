"""Run against the disposable MySQL and PostgreSQL instances created by CI."""

from uuid import uuid4

from fastapi.testclient import TestClient

from app.admin import save_admin
from app.database import database_engine
from app.main import app


if __name__ == "__main__":
    email = f"{uuid4().hex}@example.test"
    password = "disposable-account-password"
    save_admin(email, "Banco de teste", password)
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200, health.text
        assert health.json()["database"] == database_engine()
        login = client.post("/api/auth/login", json={"email": email, "password": password})
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        jobs = client.get("/api/jobs", headers=headers)
        assert jobs.status_code == 200, jobs.text
        assert jobs.json() == [], jobs.text
