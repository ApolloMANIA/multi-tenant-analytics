import pytest
from conftest import superuser
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from app.auth import apply_rls_context
from app.database import SessionLocal

ADMINS = ["admin@acme.local", "admin@globex.local"] + [f"admin@tenant{n}.local" for n in range(3, 21)]
SALE = {"product_name": "Test", "category": "Test", "quantity": 2, "unit_price": "5.00"}


@pytest.fixture(scope="module")
def tenants():
    """Ground truth per tenant, read as the superuser so RLS is not involved."""
    with superuser.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM sales")) > 100_000
        rows = conn.execute(
            text(
                """
                SELECT t.id::text AS id, 'admin@' || t.slug || '.local' AS admin,
                       count(*) AS sales, array_agg(DISTINCT s.product_name) AS products,
                       sum(quantity * unit_price)::float AS revenue
                FROM tenants t JOIN sales s ON s.tenant_id = t.id GROUP BY t.id
                """
            )
        ).mappings()
        return {r["admin"]: dict(r) for r in rows}


@pytest.fixture
def as_tenant():
    sessions = []

    def _open(tenant_id, role="admin", platform=False):
        db = SessionLocal()
        sessions.append(db)
        apply_rls_context(db, tenant_id=tenant_id, role=role, is_platform_admin=platform)
        return db

    yield _open
    for db in sessions:
        db.close()


@pytest.mark.parametrize("admin", ADMINS)
def test_each_tenant_sees_only_its_own_data(admin, client, login, tenants, as_tenant):
    me, headers = tenants[admin], login(admin)
    assert len(tenants) == 20

    sales = client.get("/api/sales?limit=500", headers=headers).json()
    assert {s["tenant_id"] for s in sales} == {me["id"]}
    ranks = client.get("/api/analytics/product-ranks?limit=50", headers=headers).json()
    assert {r["product_name"] for r in ranks} == set(me["products"])
    days = client.get("/api/analytics/daily-revenue?days=365", headers=headers).json()
    assert days[-1]["running_revenue"] == pytest.approx(me["revenue"])
    assert [t["id"] for t in client.get("/api/auth/tenants", headers=headers).json()] == [me["id"]]

    # No WHERE clause: the database alone has to hold the line.
    db = as_tenant(me["id"])
    assert db.scalar(text("SELECT count(*) FROM sales")) == me["sales"]
    for table in ("sales", "daily_sales", "users"):
        ids = db.scalars(text(f"SELECT DISTINCT tenant_id::text FROM {table}")).all()
        assert ids == [me["id"]], table


@pytest.mark.parametrize("table", ["sales", "daily_sales", "users", "tenants"])
def test_no_tenant_context_means_no_rows(table, as_tenant):
    assert as_tenant(None, role="").scalar(text(f"SELECT count(*) FROM {table}")) == 0


def test_app_role_cannot_read_the_unfiltered_aggregates(as_tenant):
    with pytest.raises(ProgrammingError, match="permission denied"):
        as_tenant(None).execute(text("SELECT 1 FROM mv_daily_sales"))


def test_cannot_touch_another_tenants_sale(client, login):
    acme, globex = login("editor@acme.local"), login("admin@globex.local")
    sale = client.post("/api/sales", headers=acme, json=SALE)
    assert sale.status_code == 201
    url = f"/api/sales/{sale.json()['id']}"

    assert client.patch(url, headers=globex, json={"quantity": 9}).status_code == 404
    assert client.delete(url, headers=globex).status_code == 404
    assert client.patch(url, headers=acme, json={"quantity": 3}).json()["quantity"] == 3
    assert client.delete(url, headers=acme).status_code == 204


def test_database_rejects_writes_for_another_tenant_or_a_viewer(tenants, as_tenant):
    acme, globex = tenants["admin@acme.local"]["id"], tenants["admin@globex.local"]["id"]
    insert = text(
        "INSERT INTO sales (tenant_id, product_name, category, quantity, unit_price) VALUES (:t, 'x', 'x', 1, 1)"
    )
    for db, target in ((as_tenant(acme), globex), (as_tenant(acme, role="viewer"), acme)):
        with pytest.raises(ProgrammingError, match="row-level security"):
            db.execute(insert, {"t": target})


def test_roles(client, login):
    viewer = login("viewer@acme.local")
    assert client.post("/api/sales", headers=viewer, json=SALE).status_code == 403
    assert client.post("/api/analytics/refresh-materialized-view", headers=viewer).status_code == 403
    assert client.get("/api/analytics/tenant-comparison", headers=viewer).status_code == 403
    assert client.get("/api/analytics/tenant-comparison", headers=login("admin@acme.local")).status_code == 403
    everyone = client.get("/api/analytics/tenant-comparison", headers=login("admin@platform.local")).json()
    assert len(everyone) == 20


def test_authentication(client, login):
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/api/sales").status_code == 401
    assert client.get("/api/sales", headers={"Authorization": "Bearer nope"}).status_code == 401
    bad = {"email": "admin@acme.local", "password": "wrong"}
    assert client.post("/api/auth/login", json=bad).status_code == 401
    assert client.post("/api/auth/login", json={**bad, "email": "not-an-email"}).status_code == 422
    assert client.get("/api/auth/me", headers=login("viewer@acme.local")).json()["role"] == "viewer"


def test_only_admins_add_users_and_only_to_their_tenant(client, login, tenants):
    def register(headers, **extra):
        body = {"email": "new@acme.local", "password": "password123", "full_name": "New", "role": "admin", **extra}
        return client.post("/api/auth/register", headers=headers, json=body)

    acme, platform = login("admin@acme.local"), login("admin@platform.local")
    assert register({}).status_code == 401
    assert register(login("editor@acme.local")).status_code == 403
    assert register(acme, tenant_slug="globex").status_code == 404

    created = register(acme)
    assert created.status_code == 201
    assert created.json()["tenant_id"] == tenants["admin@acme.local"]["id"]
    new_user = login("new@acme.local")
    assert client.get("/api/auth/me", headers=new_user).status_code == 200
    assert register(acme).status_code == 409

    other = register(platform, email="new@globex.local", tenant_slug="globex")
    assert other.json()["tenant_id"] == tenants["admin@globex.local"]["id"]

    with superuser.begin() as conn:
        conn.execute(text("DELETE FROM users WHERE email LIKE 'new@%'"))
    assert client.get("/api/auth/me", headers=new_user).status_code == 404
