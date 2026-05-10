"""Configuration management using pydantic-settings."""

import os
from pathlib import Path
from typing import Optional

from dotenv import find_dotenv, load_dotenv
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Load .env file before any settings are accessed
load_dotenv(find_dotenv())


class Settings(BaseSettings):
    """Application settings with environment variable support."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # API Keys
    google_api_key: Optional[str] = Field(
        default=None,
        description="Google Generative AI API key",
        alias="GOOGLE_API_KEY",
    )

    gemini_api_key: Optional[str] = Field(
        default=None,
        description="Gemini API key (alternative to GOOGLE_API_KEY)",
        alias="GEMINI_API_KEY",
    )

    @model_validator(mode="after")
    def resolve_api_key(self) -> "Settings":
        """Resolve API key from either GOOGLE_API_KEY or GEMINI_API_KEY."""
        if not self.google_api_key and self.gemini_api_key:
            self.google_api_key = self.gemini_api_key
        return self

    openai_api_key: Optional[str] = Field(
        default=None,
        description="OpenAI API key",
        alias="OPENAI_API_KEY",
    )

    # Git Settings
    git_repo_path: Path = Field(
        default=Path.cwd(),
        description="Path to the git repository",
        alias="GIT_REPO_PATH",
    )

    git_branch: str = Field(
        default="main",
        description="Git branch to work on",
        alias="GIT_BRANCH",
    )

    git_remote: str = Field(
        default="origin",
        description="Git remote name",
        alias="GIT_REMOTE",
    )

    git_user_name: Optional[str] = Field(
        default=None,
        description="Git user name for commits",
        alias="GIT_USER_NAME",
    )

    git_user_email: Optional[str] = Field(
        default=None,
        description="Git user email for commits",
        alias="GIT_USER_EMAIL",
    )

    # Logging Settings
    log_level: str = Field(
        default="INFO",
        description="Logging level",
        alias="LOG_LEVEL",
    )

    log_file: Optional[Path] = Field(
        default=None,
        description="Path to log file",
        alias="LOG_FILE",
    )

    log_json: bool = Field(
        default=True,
        description="Use JSON format for logs",
        alias="LOG_JSON",
    )

    @field_validator("git_repo_path", mode="before")
    @classmethod
    def validate_repo_path(cls, v: str | Path) -> Path:
        """Convert string to Path and validate existence."""
        path = Path(v) if isinstance(v, str) else v
        if not path.exists():
            raise ValueError(f"Git repository path does not exist: {path}")
        if not path.is_dir():
            raise ValueError(f"Git repository path is not a directory: {path}")
        return path.resolve()

    @field_validator("log_level", mode="before")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        """Validate log level."""
        valid_levels = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper_v = v.upper()
        if upper_v not in valid_levels:
            raise ValueError(
                f"Invalid log level: {v}. Must be one of {valid_levels}"
            )
        return upper_v

    @field_validator("log_file", mode="before")
    @classmethod
    def validate_log_file(cls, v: str | Path | None) -> Path | None:
        """Convert string to Path if provided."""
        if v is None:
            return None
        return Path(v) if isinstance(v, str) else v


def get_settings() -> Settings:
    """Get application settings instance."""
    return Settings()
