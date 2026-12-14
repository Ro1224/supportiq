"""Application settings.

All configuration comes from environment variables (or a local .env file) so that
secrets such as the JWT secret and the Anthropic API key never live in source code.
"""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent  # .../backend


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://supportiq:supportiq@localhost:5432/supportiq"
    jwt_secret: str = "dev-only-secret-change-me"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 8

    # "claude" -> Claude API tool-calling agent; "offline" -> deterministic rule-based agent.
    llm_provider: str = "offline"
    anthropic_api_key: str = ""
    claude_model: str = "claude-opus-5-5"
    claude_effort: str = "medium"  # low | medium | high | xhigh | max
    max_agent_steps: int = 8  # safety cap on tool-calling iterations per customer message

    chroma_dir: str = str(BASE_DIR / "data" / "chroma")
    knowledge_dir: str = str(BASE_DIR / "app" / "knowledge_base")
    history_window: int = 20  # how many past messages we give the LLM

    cors_origins: str = "http://localhost:5173"
    rate_limit_per_minute: int = 30


@lru_cache
def get_settings() -> Settings:
    return Settings()
