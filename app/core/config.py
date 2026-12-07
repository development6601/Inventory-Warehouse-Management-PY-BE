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
    password_reset_expire_minutes: int = 30
    jwt_algorithm: str = "HS256"

    # Resend HTTPS email (production path — works on free Render).
    resend_api_key: str | None = None
    email_from: str | None = None
    # Trusted frontend origin for reset links: {frontend_url}/reset-password?token=...
    # Never take this from the request Host header.
    frontend_url: str | None = None
    # Legacy alias accepted if FRONTEND_URL is unset (old PASSWORD_RESET_BASE_URL).
    password_reset_base_url: str | None = None

    # Cloudinary (product image file uploads → CDN URL stored in DB).
    cloudinary_cloud_name: str | None = None
    cloudinary_api_key: str | None = None
    cloudinary_api_secret: str | None = None

    # Stripe Checkout (customer store). Amounts in DB are INR rupees; ×100 for Stripe.
    stripe_secret_key: str | None = None
    stripe_webhook_secret: str | None = None
    # Frontend pages Stripe redirects to (UX only — webhook is source of truth).
    stripe_success_url: str | None = None
    stripe_cancel_url: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @property
    def email_configured(self) -> bool:
        """True when forgot-password can send via Resend."""
        return bool(
            (self.resend_api_key or "").strip() and (self.email_from or "").strip()
        )

    @property
    def cloudinary_configured(self) -> bool:
        """True when product image uploads can go to Cloudinary."""
        return bool(
            (self.cloudinary_cloud_name or "").strip()
            and (self.cloudinary_api_key or "").strip()
            and (self.cloudinary_api_secret or "").strip()
        )

    @property
    def stripe_configured(self) -> bool:
        """True when POST /orders can create a Stripe Checkout Session."""
        return bool(
            (self.stripe_secret_key or "").strip()
            and (self.stripe_success_url or "").strip()
            and (self.stripe_cancel_url or "").strip()
        )

    @property
    def stripe_webhook_configured(self) -> bool:
        return bool(
            (self.stripe_secret_key or "").strip()
            and (self.stripe_webhook_secret or "").strip()
        )

    @property
    def password_reset_link_base(self) -> str:
        """Frontend reset page base (no query string)."""
        front = (self.frontend_url or "").strip().rstrip("/")
        if front:
            return f"{front}/reset-password"
        # Backward compatible: allow full page URL in PASSWORD_RESET_BASE_URL.
        legacy = (self.password_reset_base_url or "").strip().rstrip("/")
        return legacy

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
