"""Typed environment configuration."""

import os


class Settings:
    jwt_secret_key: str
    jwt_algorithm = "HS256"
    access_token_minutes: int
    refresh_token_days: int
    rate_limit_key_secret: str
    project_create_rate_limit: int
    project_create_rate_window_seconds: int

    def __init__(self) -> None:
        secret = os.environ.get("JWT_SECRET_KEY")
        if not secret:
            raise RuntimeError("JWT_SECRET_KEY is not set. Generate a long random value and add it to .env.")
        self.jwt_secret_key = secret
        self.access_token_minutes = int(os.environ.get("ACCESS_TOKEN_MINUTES", "15"))
        self.refresh_token_days = int(os.environ.get("REFRESH_TOKEN_DAYS", "30"))
        # Derive keyed bucket identifiers without persisting user IDs or IPs in limiter state.
        self.rate_limit_key_secret = os.environ.get("RATE_LIMIT_KEY_SECRET", secret)
        self.project_create_rate_limit = int(os.environ.get("PROJECT_CREATE_RATE_LIMIT", "30"))
        self.project_create_rate_window_seconds = int(os.environ.get("PROJECT_CREATE_RATE_WINDOW_SECONDS", "3600"))
        if self.project_create_rate_limit < 1 or self.project_create_rate_window_seconds < 1:
            raise RuntimeError("Project creation rate-limit settings must be positive integers.")


settings = Settings()
