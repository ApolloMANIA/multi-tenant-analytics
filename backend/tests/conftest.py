"""Runs the real db/init scripts on a throwaway Postgres; needs no Docker."""
import os
import tempfile
from pathlib import Path

import fakeredis
import pgserver
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

INIT_SQL = Path(__file__).parents[2] / "db" / "init"

# /tmp keeps the socket path under the OS length limit.
_server = pgserver.get_server(tempfile.mkdtemp(prefix="pg", dir="/tmp"), cleanup_mode="delete")
_server.psql("CREATE DATABASE analytics;")
_url = make_url(_server.get_uri()).set(drivername="postgresql+psycopg2", database="analytics")
superuser = create_engine(_url)
for script in sorted(INIT_SQL.glob("*.sql")):
    with superuser.begin() as conn:
        conn.exec_driver_sql(script.read_text().replace("%", "%%"))

os.environ["DATABASE_URL"] = _url.set(
    username="app_user", password="app_user_secret"
).render_as_string(hide_password=False)
os.environ["JWT_SECRET"] = "test-secret"

from app import cache  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(autouse=True)
def fake_redis(monkeypatch):
    client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(cache, "get_client", lambda: client)
    return client


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="session")
def login(client):
    tokens = {}

    def _login(email, password="password123"):
        if email not in tokens:
            res = client.post("/api/auth/login", json={"email": email, "password": password})
            assert res.status_code == 200, res.text
            tokens[email] = {"Authorization": f"Bearer {res.json()['access_token']}"}
        return tokens[email]

    return _login
