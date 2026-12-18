from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Core
    ENV: str = "development"
    SECRET_KEY: str = "change-me-to-a-real-secret-in-production"
    ALLOWED_ORIGINS: str = "http://localhost:3001,http://localhost:3000"
    LOG_LEVEL: str = "DEBUG"
    # Public, internet-reachable base URL of THIS backend (e.g.
    # https://backend-production-xxxx.up.railway.app). Required for video
    # animation: WaveSpeed/Kling fetches scene images over the internet, so the
    # asset URL must point at the backend (not the frontend, not localhost).
    BACKEND_PUBLIC_URL: str = ""

    # Database
    DATABASE_URL: str = "postgresql+asyncpg://scooby:scooby_dev@localhost:5433/scooby"

    # Redis / Celery
    REDIS_URL: str = "redis://localhost:6380/0"
    CELERY_BROKER_URL: str = "redis://localhost:6380/0"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6380/1"

    # AI Services
    ANTHROPIC_API_KEY: str = ""
    STABILITY_API_KEY: str = ""
    ELEVENLABS_API_KEY: str = ""
    GOOGLE_API_KEY: str = ""       # Nanobanana 2 / Gemini image generation
    WAVESPEED_API_KEY: str = ""    # Kling 3.0 image-to-video via WaveSpeed
    TOPVIEW_API_KEY: str = ""      # TopView (image gen + video gen aggregator)
    TOPVIEW_UID: str = ""          # TopView account user ID (header alongside the API key)

    # Generation providers (pluggable — swap models via config)
    # IMAGE_PROVIDER options: stability | nanobanana2 | topview_nano_banana_2
    #   | topview_nano_banana_pro | topview_imagen_4
    IMAGE_PROVIDER: str = "stability"
    # Ordered, comma-separated providers to try when the primary fails (429/5xx
    # /quota). Empty = no fallback. The primary is always tried first and is
    # de-duplicated out of the chain. Example: "topview_imagen_4,stability".
    IMAGE_PROVIDER_FALLBACKS: str = ""
    # Animation mode switch:
    #   auto  -> per-episode by generation_tier (see TIER_ANIMATION_MAP) [default]
    #   none  -> never animate (global storyboard)
    #   kling_std | kling_pro -> force that provider for every tier
    VIDEO_ANIMATION_PROVIDER: str = "auto"

    @property
    def image_provider_fallbacks_list(self) -> list[str]:
        return [p.strip() for p in self.IMAGE_PROVIDER_FALLBACKS.split(",") if p.strip()]

    # S3
    S3_ENDPOINT_URL: str = ""
    S3_ACCESS_KEY_ID: str = ""
    S3_SECRET_ACCESS_KEY: str = ""
    S3_BUCKET_NAME: str = "scooby-assets-dev"
    S3_PUBLIC_URL: str = ""

    # Clerk
    CLERK_ISSUER_URL: str = ""
    CLERK_SECRET_KEY: str = ""  # used to fetch user details (email/name/avatar) from Clerk Backend API

    # Video rendering
    FFMPEG_PATH: str = "ffmpeg"
    FFPROBE_PATH: str = "ffprobe"
    REMOTION_SIDECAR_PATH: str = "./remotion"  # deprecated — ffmpeg is now used

    # Rate limits
    MAX_EPISODES_PER_USER_DAY: int = 10
    MAX_STORY_LENGTH_CHARS: int = 5000

    # Admin — comma-separated emails allowed to view the providers/costs page.
    # Empty = no one (admin endpoints locked down by default in prod).
    ADMIN_EMAILS: str = ""

    @property
    def admin_emails_list(self) -> list[str]:
        return [e.strip().lower() for e in self.ADMIN_EMAILS.split(",") if e.strip()]

    @property
    def DATABASE_URL_ASYNC(self) -> str:
        """Async driver URL for SQLAlchemy async engine."""
        url = self.DATABASE_URL
        if url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
        return url

    @property
    def DATABASE_URL_SYNC(self) -> str:
        """Sync driver URL for Alembic migrations."""
        # Name the driver explicitly: SQLAlchemy 2.1 changed the default for a
        # bare postgresql:// URL to psycopg 3, but we install psycopg2-binary.
        url = self.DATABASE_URL.replace("+asyncpg", "")
        if url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+psycopg2://", 1)
        return url

    @property
    def allowed_origins_list(self) -> list[str]:
        return [o.strip() for o in self.ALLOWED_ORIGINS.split(",") if o.strip()]


settings = Settings()
