from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Repo root is four levels up from this file: core -> api -> apps -> <repo root>.
# Resolve the env file against the file location so it works regardless of the
# process working directory.
_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(_ENV_FILE), extra="ignore")

    DATABASE_URL: str = "postgresql+psycopg://support:support@localhost:5432/support_agent"
    JWT_SECRET_KEY: str = "dev-secret-change-me"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    ANTHROPIC_API_KEY: str | None = None
    # Optional custom Anthropic endpoint (e.g. a company proxy/gateway). Unset = api.anthropic.com.
    ANTHROPIC_URL: str | None = None
    OPENAI_API_KEY: str | None = None
    OPENAI_MODEL: str = "gpt-4o"
    # auto | anthropic | openai | mock. auto picks Anthropic, then OpenAI, then the offline mock.
    LLM_PROVIDER: str = "auto"
    VOYAGE_API_KEY: str | None = None
    ENVIRONMENT: str = "local"
    CORS_ORIGINS: str = "http://localhost:3000"


_INSECURE_DEFAULT_SECRET = "dev-secret-change-me"

settings = Settings()

if settings.ENVIRONMENT != "local" and settings.JWT_SECRET_KEY == _INSECURE_DEFAULT_SECRET:
    raise RuntimeError(
        "JWT_SECRET_KEY is still the insecure default. Set a strong, random "
        f"JWT_SECRET_KEY when ENVIRONMENT is '{settings.ENVIRONMENT}' (not 'local')."
    )
