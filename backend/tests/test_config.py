import pytest
from pydantic import ValidationError

from app.config import Settings


@pytest.mark.parametrize(
    "secret",
    [
        None,
        "",
        "  ",
        "change-me-in-production-use-long-random-string",
        "local-dev-jwt-secret-change-in-prod",
        "dev",
    ],
)
def test_refuses_to_start_without_a_private_jwt_secret(monkeypatch, secret):
    monkeypatch.delenv("JWT_SECRET")
    if secret is not None:
        monkeypatch.setenv("JWT_SECRET", secret)

    with pytest.raises(ValidationError, match="Set JWT_SECRET") as error:
        Settings(_env_file=None)

    assert "app_user_secret" not in str(error.value)  # settings hold passwords, keep them out of logs


def test_accepts_a_private_jwt_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "a-private-value")
    assert Settings(_env_file=None).jwt_secret == "a-private-value"
