"""Daily-revenue latency for one seeded tenant. Run from backend/: PYTHONPATH=. python tests/benchmark.py"""
import time

import conftest
import fakeredis
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import cache
from app.auth import apply_rls_context
from app.database import SessionLocal
from app.main import app

RAW = text(
    """
    WITH daily AS (
        SELECT date_trunc('day', sold_at)::date AS day, SUM(quantity * unit_price) AS revenue
        FROM sales WHERE tenant_id = CAST(:t AS uuid) GROUP BY 1
    )
    SELECT day, revenue, LAG(revenue) OVER (ORDER BY day), SUM(revenue) OVER (ORDER BY day) FROM daily
    """
)
VIEW = text(RAW.text.replace("date_trunc('day', sold_at)::date", "sale_date")
            .replace("SUM(quantity * unit_price)", "SUM(revenue)").replace("FROM sales", "FROM daily_sales"))


def measure(label, run, n=100):
    run()
    times = []
    for _ in range(n):
        start = time.perf_counter()
        run()
        times.append((time.perf_counter() - start) * 1000)
    times.sort()
    print(f"{label:<34} p50 {times[n // 2]:6.1f} ms   p95 {times[int(n * 0.95)]:6.1f} ms")


redis_client = fakeredis.FakeRedis(decode_responses=True)
cache.get_client = lambda: redis_client
with conftest.superuser.connect() as conn:
    tenant = conn.scalar(text("SELECT id::text FROM tenants WHERE slug = 'tenant3'"))
    print(conn.scalar(text("SELECT count(*) FROM sales")), "sales in total")

with SessionLocal() as db, TestClient(app) as client:
    apply_rls_context(db, tenant_id=tenant, role="admin", is_platform_admin=False)
    measure("SQL on raw sales", lambda: db.execute(RAW, {"t": tenant}).all())
    measure("SQL on the materialized view", lambda: db.execute(VIEW, {"t": tenant}).all())

    token = client.post(
        "/api/auth/login", json={"email": "admin@tenant3.local", "password": "password123"}
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    def call():
        assert client.get("/api/analytics/daily-revenue?days=365", headers=headers).status_code == 200

    measure("API, cache cleared each time", lambda: (redis_client.flushall(), call()))
    measure("API, cached (in-memory Redis)", call)
