from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ROOT / "config" / "llm.json"
load_dotenv(ROOT / ".env")


class LlmConfig(BaseModel):
    model: str
    base_url: str | None = None
    max_tokens: int = Field(default=4096, ge=1)
    enable_thinking: bool = False

    @property
    def api_key(self) -> str:
        return os.getenv("OPENAI_API_KEY", "").strip()


@lru_cache
def load_llm_config(path: Path = DEFAULT_CONFIG_PATH) -> LlmConfig:
    with path.open("r", encoding="utf-8") as file:
        return LlmConfig.model_validate(json.load(file))
