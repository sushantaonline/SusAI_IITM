
"""
NimbusDesk - Application Configuration
=======================================

Centralised configuration for the NimbusDesk Advanced RAG application.

Responsibilities:
1. Load environment variables from the project-root .env file.
2. Validate configuration using Pydantic Settings.
3. Protect API keys and database passwords using SecretStr.
4. Build a SQLAlchemy-compatible PostgreSQL connection URL.
5. Provide reusable, cached application settings.

Design decision:
Configuration and secrets are kept outside application logic.
Processing rules such as chunking and embedding parameters are
managed separately in manifests/processing_manifest.json.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


# ---------------------------------------------------------------------
# PROJECT PATHS
# ---------------------------------------------------------------------

# settings.py is located at:
# project_root/src/nimbus_rag/config/settings.py
# parents[3] resolves to the nimbus_rag project root.
PROJECT_ROOT = Path(__file__).resolve().parents[3]

# Use an absolute .env path so configuration works even when the
# application is started from a different working directory.
ENV_FILE = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    """
    Defines and validates all runtime application settings.

    Pydantic automatically reads matching environment variables.
    For example, nimbus_pg_db reads NIMBUS_PG_DB from .env.

    SecretStr prevents passwords and API keys from being exposed
    accidentally through normal model representations.
    """

    # ---------------------------------------------------------------
    # APPLICATION
    # ---------------------------------------------------------------

    app_name: str = "NimbusDesk Advanced RAG"

    app_env: Literal["local", "test", "production"] = "local"

    log_level: Literal[
        "DEBUG", "INFO", "WARNING", "ERROR"
    ] = "INFO"

    # ---------------------------------------------------------------
    # POSTGRESQL CONFIGURATION
    # ---------------------------------------------------------------

    nimbus_pg_host: str = "127.0.0.1"

    nimbus_pg_port: int = Field(default=5433, gt=0, le=65535)

    nimbus_pg_db: str = "nimbus_pg"

    nimbus_pg_user: str = "nimbus_app"

    # Required: never provide a default database password.
    nimbus_pg_password: SecretStr

    # ---------------------------------------------------------------
    # QDRANT CONFIGURATION
    # ---------------------------------------------------------------

    qdrant_url: str = "http://127.0.0.1:6335"

    # Local Qdrant currently uses no API key.
    # This field allows authentication to be added later.
    qdrant_api_key: SecretStr | None = None

    # ---------------------------------------------------------------
    # LLAMACLOUD CONFIGURATION
    # ---------------------------------------------------------------

    # Used by LlamaParse and LlamaExtract integrations.
    llama_cloud_api_key: SecretStr | None = None

    # ---------------------------------------------------------------
    # OPENROUTER CONFIGURATION
    # ---------------------------------------------------------------

    openrouter_api_key: SecretStr | None = None

    openrouter_base_url: str = "https://openrouter.ai/api/v1"

    openrouter_model: str = "openai/gpt-4o-mini"

    # ---------------------------------------------------------------
    # PYDANTIC SETTINGS BEHAVIOUR
    # ---------------------------------------------------------------

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        validate_default=True,
    )

    # ---------------------------------------------------------------
    # DATABASE CONNECTION URL
    # ---------------------------------------------------------------

    @property
    def postgres_url(self) -> URL:
        """
        Build a SQLAlchemy-compatible PostgreSQL connection URL.

        Returns:
            sqlalchemy.engine.URL: Connection configuration for
            PostgreSQL using the psycopg 3 driver.

        Design decision:
            URL.create() safely handles special characters in
            passwords. Avoid manually concatenating credentials
            into a database connection string.
        """

        return URL.create(
            drivername="postgresql+psycopg",
            username=self.nimbus_pg_user,
            password=self.nimbus_pg_password.get_secret_value(),
            host=self.nimbus_pg_host,
            port=self.nimbus_pg_port,
            database=self.nimbus_pg_db,
        )


# ---------------------------------------------------------------------
# APPLICATION SETTINGS ACCESSOR
# ---------------------------------------------------------------------

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """
    Return the application-wide validated settings instance.

    The first call reads and validates .env.
    Subsequent calls reuse the cached instance.

    This prevents repeatedly reading environment configuration
    throughout the application.

    Returns:
        Settings: Validated NimbusDesk application configuration.
    """

    return Settings()
