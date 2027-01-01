from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Published in this repo's history, so anyone can sign tokens with them.
PUBLIC_JWT_SECRETS = {
    "change-me-in-production-use-long-random-string",
    "local-dev-jwt-secret-change-in-prod",
    "dev",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    database_url: str = "postgresql+psycopg2://app_user:app_user_secret@localhost:5432/analytics"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = Field("", validate_default=True)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 12
    cors_origins: str = "http://localhost:5173,http://localhost:3000,http://localhost"

    @field_validator("jwt_secret")
    @classmethod
    def require_private_jwt_secret(cls, value: str) -> str:
        if not value.strip() or value in PUBLIC_JWT_SECRETS:
            raise ValueError("Set JWT_SECRET to a private random value, such as the output of: openssl rand -hex 32")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
