"""Runtime configuration from environment variables (or a .env file). No hardcoded paths."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="JANE_", env_file=".env", extra="ignore")

    # Directory holding the Tantivy index (extracted from jane-index.tar).
    index_path: str = "/data/index"
    # Directory for the application log (jane.log). When unset, logs go to the console only.
    log_dir: str = ""
    host: str = "127.0.0.1"
    port: int = 8000
    # MCP throttling (per-IP rate limiting is done by the reverse proxy).
    mcp_max_concurrency: int = 4
    mcp_max_abstract_chars: int = 10_000


settings = Settings()
