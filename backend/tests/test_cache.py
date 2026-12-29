import redis

from app import cache
from app.config import get_settings

URL = "/api/analytics/product-ranks"


def test_cache_is_per_tenant_and_dropped_on_refresh(client, login, fake_redis):
    acme, globex = login("editor@acme.local"), login("admin@globex.local")
    before = client.get(URL, headers=acme).json()
    assert client.get(URL, headers=globex).json() != before
    assert len(fake_redis.keys("analytics:0:*")) == 2

    sale = {"product_name": "Big one", "category": "Test", "quantity": 1000, "unit_price": "1000"}
    sale_id = client.post("/api/sales", headers=acme, json=sale).json()["id"]
    assert client.get(URL, headers=acme).json() == before  # served from cache

    assert client.post("/api/analytics/refresh-materialized-view", headers=acme).status_code == 200
    assert client.get(URL, headers=acme).json()[0]["product_name"] == "Big one"

    client.delete(f"/api/sales/{sale_id}", headers=acme)
    client.post("/api/analytics/refresh-materialized-view", headers=acme)
    assert client.get(URL, headers=acme).json() == before


def test_works_without_redis(client, login, monkeypatch):
    down = redis.Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.5)
    monkeypatch.setattr(cache, "get_client", lambda: down)
    headers = login("editor@acme.local")
    assert client.get(URL, headers=headers).status_code == 200
    assert client.post("/api/analytics/refresh-materialized-view", headers=headers).status_code == 200


def test_failed_cache_write_still_returns_rows(fake_redis, monkeypatch):
    def fail(*_):
        raise redis.ConnectionError

    monkeypatch.setattr(fake_redis, "setex", fail)
    assert cache.cached("t", "x", lambda: [1]) == [1]


def test_client_uses_configured_url(monkeypatch):
    monkeypatch.undo()
    assert cache.get_client().connection_pool.connection_kwargs["host"] in get_settings().redis_url
