"""Typed environment configuration."""

import os
from pathlib import Path

from dotenv import load_dotenv


load_dotenv(Path(__file__).resolve().parents[3] / ".env")


class Settings:
    jwt_secret_key: str
    jwt_algorithm = "HS256"
    access_token_minutes: int
    refresh_token_days: int
    rate_limit_key_secret: str
    redis_url: str
    session_token_hash_secret: str
    project_create_rate_limit: int
    project_create_rate_window_seconds: int
    pcb_preview_rate_limit: int
    pcb_preview_rate_window_seconds: int
    s3_bucket: str | None
    s3_region: str
    s3_endpoint_url: str | None
    s3_access_key_id: str | None
    s3_secret_access_key: str | None
    s3_addressing_style: str
    s3_presigned_url_seconds: int
    project_file_max_bytes: int
    project_file_allowed_content_types: frozenset[str]
    project_file_upload_rate_limit: int
    project_file_complete_rate_limit: int
    project_file_download_rate_limit: int
    project_file_delete_rate_limit: int
    assistant_projection_cache_mib: int
    admin_enabled: bool
    admin_username: str | None
    admin_password_hash: str | None
    admin_session_secret: str | None

    def __init__(self) -> None:
        secret = os.environ.get("JWT_SECRET_KEY")
        if not secret:
            raise RuntimeError("JWT_SECRET_KEY is not set. Generate a long random value and add it to .env.")
        self.jwt_secret_key = secret
        self.access_token_minutes = int(os.environ.get("ACCESS_TOKEN_MINUTES", "15"))
        self.refresh_token_days = int(os.environ.get("REFRESH_TOKEN_DAYS", "30"))
        # Derive keyed bucket identifiers without persisting user IDs or IPs in limiter state.
        self.rate_limit_key_secret = os.environ.get("RATE_LIMIT_KEY_SECRET", secret)
        self.redis_url = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")
        self.assistant_read_rate_limit = int(os.environ.get("ASSISTANT_READ_RATE_LIMIT", "120"))
        if self.assistant_read_rate_limit < 1:
            raise RuntimeError("ASSISTANT_READ_RATE_LIMIT must be positive.")
        self.assistant_message_rate_limit = int(os.environ.get("ASSISTANT_MESSAGE_RATE_LIMIT", "20"))
        if self.assistant_message_rate_limit < 1:
            raise RuntimeError("ASSISTANT_MESSAGE_RATE_LIMIT must be positive.")
        self.assistant_max_tool_calls = int(os.environ.get("ASSISTANT_MAX_TOOL_CALLS", "20"))
        self.assistant_max_analysis_jobs = int(os.environ.get("ASSISTANT_MAX_ANALYSIS_JOBS", "2"))
        self.assistant_max_model_steps = int(os.environ.get("ASSISTANT_MAX_MODEL_STEPS", "10"))
        self.assistant_max_output_tokens = int(os.environ.get("ASSISTANT_MAX_OUTPUT_TOKENS", "4000"))
        self.assistant_max_total_tokens = int(os.environ.get("ASSISTANT_MAX_TOTAL_TOKENS", "40000"))
        self.assistant_max_context_bytes = int(os.environ.get("ASSISTANT_MAX_CONTEXT_BYTES", "100000"))
        self.assistant_max_tool_bytes = int(os.environ.get("ASSISTANT_MAX_TOOL_BYTES", "32000"))
        self.assistant_projection_cache_mib = int(os.environ.get("ASSISTANT_PROJECTION_CACHE_MIB", "128"))
        if not 0 <= self.assistant_projection_cache_mib <= 4096:
            raise RuntimeError("ASSISTANT_PROJECTION_CACHE_MIB must be between 0 and 4096")
        if not 0 <= self.assistant_max_analysis_jobs <= 20:
            raise ValueError("ASSISTANT_MAX_ANALYSIS_JOBS must be between 0 and 20")
        self.assistant_turn_seconds = int(os.environ.get("ASSISTANT_TURN_SECONDS", "120"))
        self.assistant_history_turns = int(os.environ.get("ASSISTANT_HISTORY_TURNS", "6"))
        self.assistant_user_daily_tokens = int(os.environ.get("ASSISTANT_USER_DAILY_TOKENS", "1000000"))
        self.assistant_project_daily_tokens = int(os.environ.get("ASSISTANT_PROJECT_DAILY_TOKENS", "2000000"))
        if any(value < 1 for value in (self.assistant_max_tool_calls, self.assistant_max_model_steps, self.assistant_max_output_tokens, self.assistant_max_total_tokens, self.assistant_max_context_bytes, self.assistant_max_tool_bytes, self.assistant_turn_seconds, self.assistant_history_turns)):
            raise RuntimeError("Assistant execution limits must be positive.")
        reservation = self.assistant_max_total_tokens + self.assistant_max_context_bytes + self.assistant_max_output_tokens
        if min(self.assistant_user_daily_tokens, self.assistant_project_daily_tokens) < reservation:
            raise RuntimeError("Daily assistant budgets must allow at least one turn reservation.")
        self.session_token_hash_secret = os.environ.get("SESSION_TOKEN_HASH_SECRET", secret)
        self.project_create_rate_limit = int(os.environ.get("PROJECT_CREATE_RATE_LIMIT", "30"))
        self.project_create_rate_window_seconds = int(os.environ.get("PROJECT_CREATE_RATE_WINDOW_SECONDS", "3600"))
        if self.project_create_rate_limit < 1 or self.project_create_rate_window_seconds < 1:
            raise RuntimeError("Project creation rate-limit settings must be positive integers.")
        self.pcb_preview_rate_limit = int(os.environ.get("PCB_PREVIEW_RATE_LIMIT", "600"))
        self.pcb_preview_rate_window_seconds = int(os.environ.get("PCB_PREVIEW_RATE_WINDOW_SECONDS", "60"))
        if self.pcb_preview_rate_limit < 1 or self.pcb_preview_rate_window_seconds < 1:
            raise RuntimeError("PCB preview rate-limit settings must be positive integers.")
        self.s3_bucket = os.environ.get("S3_BUCKET") or None
        self.s3_region = os.environ.get("S3_REGION", "auto")
        self.s3_endpoint_url = os.environ.get("S3_ENDPOINT_URL") or None
        self.s3_access_key_id = os.environ.get("S3_ACCESS_KEY_ID") or None
        self.s3_secret_access_key = os.environ.get("S3_SECRET_ACCESS_KEY") or None
        self.s3_addressing_style = os.environ.get("S3_ADDRESSING_STYLE", "virtual")
        self.s3_presigned_url_seconds = int(os.environ.get("S3_PRESIGNED_URL_SECONDS", "300"))
        self.project_file_max_bytes = int(os.environ.get("PROJECT_FILE_MAX_BYTES", str(100 * 1024 * 1024)))
        allowed = os.environ.get(
            "PROJECT_FILE_ALLOWED_CONTENT_TYPES",
            "application/pdf,application/json,text/plain,text/csv,image/jpeg,image/png,image/webp,"
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document,"
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,"
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        )
        self.project_file_allowed_content_types = frozenset(item.strip().lower() for item in allowed.split(",") if item.strip())
        self.project_file_upload_rate_limit = int(os.environ.get("PROJECT_FILE_UPLOAD_RATE_LIMIT", "60"))
        self.project_file_complete_rate_limit = int(os.environ.get("PROJECT_FILE_COMPLETE_RATE_LIMIT", "120"))
        self.project_file_download_rate_limit = int(os.environ.get("PROJECT_FILE_DOWNLOAD_RATE_LIMIT", "300"))
        self.project_file_delete_rate_limit = int(os.environ.get("PROJECT_FILE_DELETE_RATE_LIMIT", "60"))
        rate_limits = (
            self.project_file_upload_rate_limit, self.project_file_complete_rate_limit,
            self.project_file_download_rate_limit, self.project_file_delete_rate_limit,
        )
        if self.s3_addressing_style not in {"virtual", "path"}:
            raise RuntimeError("S3_ADDRESSING_STYLE must be either 'virtual' or 'path'.")
        if not 60 <= self.s3_presigned_url_seconds <= 900:
            raise RuntimeError("S3_PRESIGNED_URL_SECONDS must be between 60 and 900.")
        if self.project_file_max_bytes < 1 or not self.project_file_allowed_content_types or any(limit < 1 for limit in rate_limits):
            raise RuntimeError("Project file settings must contain positive limits and at least one allowed content type.")
        self.admin_enabled = os.environ.get("ADMIN_ENABLED", "false").lower() == "true"
        self.admin_username = os.environ.get("ADMIN_USERNAME") or None
        self.admin_password_hash = os.environ.get("ADMIN_PASSWORD_HASH") or None
        self.admin_session_secret = os.environ.get("ADMIN_SESSION_SECRET") or None
        if self.admin_enabled and not all((self.admin_username, self.admin_password_hash, self.admin_session_secret)):
            raise RuntimeError("ADMIN_USERNAME, ADMIN_PASSWORD_HASH, and ADMIN_SESSION_SECRET are required when ADMIN_ENABLED=true.")

    def require_s3(self) -> None:
        if not all((self.s3_bucket, self.s3_access_key_id, self.s3_secret_access_key)):
            raise RuntimeError("S3_BUCKET, S3_ACCESS_KEY_ID, and S3_SECRET_ACCESS_KEY must be set for storage operations.")


settings = Settings()
