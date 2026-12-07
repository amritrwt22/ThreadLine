
"""
backend/core/config.py

Centralized configuration management for Threadline.

The Settings class defines the configuration required by the application,
including values loaded from environment variables and .env.

CONFIGURATION APPROACH

1. Standard Application Configuration

   Modules requiring the normal Threadline application configuration
   should use get_settings().

   This function creates a Settings instance using the application's
   environment variables and .env file.

   The application entry point (main.py) calls this function during
   initialization and reuses the resulting instance throughout the
   application.

2. Independent Configuration

   Modules requiring a separate configuration can instantiate the
   Settings class directly and provide their own configuration values.

   For example, integration tests create an independent Settings
   instance configured to use the threadline_test database instead
   of the application's development database.

Settings are not initialized automatically when this module is imported.
This avoids initialization as an import side effect and allows modules
to control when and how their settings instances are created.
"""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


# ----------------------------------------------------------
# Settings Definition
# ----------------------------------------------------------

class Settings(BaseSettings):
    """Defines the configuration values required by the application."""

    # General application settings.
    APP_NAME: str = "Threadline"

    # Database connection URL.
    # No default because it must be explicitly configured.
    DATABASE_URL: str

    # Gemini LLM configuration.
    # API key is optional at the Settings level so that operations
    # not requiring Gemini (e.g. database integration tests) can
    # initialize settings without providing Gemini credentials.
    # GeminiLangChainClient validates that the key is configured
    # when the LLM client is initialized.
    GEMINI_API_KEY: SecretStr | None = None

    # Gemini model identifier.
    GEMINI_MODEL: str = "gemini-3.1-flash-lite"

    # Maximum time in seconds to wait for a Gemini API request.
    # Must be greater than zero.
    GEMINI_TIMEOUT_SECONDS: float = Field(default=60.0, gt=0)

    # Configuration for loading environment variables.
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


# ----------------------------------------------------------
# Standard Application Settings
# ----------------------------------------------------------

def get_settings() -> Settings:
    """
    Create and return the standard application settings instance.

    Uses environment variables and the application's .env file.
    """

    return Settings()
