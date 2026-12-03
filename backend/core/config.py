from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # General application settings
    APP_NAME: str = "Threadline"

    # Database connection URL.
    # No default because we want this to be explicitly configured in .env.
    DATABASE_URL: str

    # Configuration for loading environment variables.
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


# Create one settings object that the rest of the application can import.
settings = Settings()