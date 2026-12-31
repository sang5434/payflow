from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "local"
    app_host: str = "0.0.0.0"
    app_port: int = 8000

    database_url: str = "postgresql+asyncpg://payflow:payflow_dev_pw@localhost:5432/payflow"
    pg_webhook_secret: str = "local-dev-pg-webhook-secret-change-me"
    default_hold_ttl_seconds: int = 300


settings = Settings()

