"""Configuration, validated at import time."""

from __future__ import annotations

import os
from dataclasses import dataclass


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    model_provider: str = os.getenv("MODEL_PROVIDER", "groq")
    model_name: str = os.getenv("MODEL_NAME", "openai/gpt-oss-120b")

    vornet_db_url: str = os.getenv("VORNET_DATABASE_URL", "")
    langgraph_db_url: str = os.getenv("LANGGRAPH_DATABASE_URL", "")

    @property
    def model_identifier(self) -> str:
        return f"{self.model_provider}:{self.model_name}"

    @property
    def effective_lg_db_url(self) -> str:
        return self.langgraph_db_url or self.vornet_db_url

    @property
    def is_server_managed(self) -> bool:
        return bool(os.getenv("LANGGRAPH_CLOUD") or os.getenv("LANGGRAPH_API_URL"))

    def validate(self) -> None:
        missing = []
        if self.model_provider == "groq" and not os.getenv("GROQ_API_KEY"):
            missing.append("GROQ_API_KEY")
        if not self.effective_lg_db_url:
            missing.append("VORNET_DATABASE_URL / LANGGRAPH_DATABASE_URL")
        if missing:
            raise ConfigError("Missing required env vars: " + ", ".join(missing))


settings = Settings()
if not os.getenv("VORNET_AGENT_SKIP_CONFIG_VALIDATION"):
    settings.validate()
