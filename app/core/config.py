from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Inventory & Warehouse Management API"
    app_env: str = "development"
    debug: bool = True

    database_url: str
    secret_key: str

    access_token_expire_minutes: int = 1440  # 1 day
    refresh_token_expire_days: int = 180  # 6 months
    password_reset_expire_minutes: int = 60
    jwt_algorithm: str = "HS256"

    # Optional thin SMTP for forgot-password only (not a notification platform).
    # When smtp_host + smtp_from are set, reset tokens are emailed and omitted from JSON.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    smtp_use_tls: bool = True
    # If set, email includes a link: {base}?token=... ; otherwise the raw token is emailed.
    password_reset_base_url: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @property
    def smtp_configured(self) -> bool:
        """True when forgot-password should attempt to send mail."""
        return bool((self.smtp_host or "").strip() and (self.smtp_from or "").strip())

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: object) -> object:
        if not isinstance(value, str):
            return value

        url = value
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://") :]
        if url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://") :]
        return url


settings = Settings()
