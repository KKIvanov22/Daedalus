"""Typed environment configuration."""

import os


class Settings:
    jwt_secret_key: str
    jwt_algorithm = "HS256"
    access_token_minutes: int
    refresh_token_days: int

    def __init__(self) -> None:
        secret = os.environ.get("JWT_SECRET_KEY")
        if not secret:
            raise RuntimeError("JWT_SECRET_KEY is not set. Generate a long random value and add it to .env.")
        self.jwt_secret_key = secret
        self.access_token_minutes = int(os.environ.get("ACCESS_TOKEN_MINUTES", "15"))
        self.refresh_token_days = int(os.environ.get("REFRESH_TOKEN_DAYS", "30"))


settings = Settings()
