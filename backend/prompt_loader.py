from __future__ import annotations

from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROMPTS_DIR = ROOT / "prompts"
NOVEL_WRITER_PROMPT_PATH = PROMPTS_DIR / "novel_writer.md"
SYSTEM_PROMPT_PATH = PROMPTS_DIR / "system.md"
MODES_PROMPT_PATH = PROMPTS_DIR / "modes.md"


def _read_markdown(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"Prompt file not found: {path}")
    return path.read_text(encoding="utf-8").strip()


@lru_cache
def load_system_prompt(mode: str) -> str:
    """Build the system message, with user-owned system.md applied last."""
    novel_writer_prompt = _read_markdown(NOVEL_WRITER_PROMPT_PATH)
    modes_prompt = _read_markdown(MODES_PROMPT_PATH)
    user_system_prompt = _read_markdown(SYSTEM_PROMPT_PATH)
    prompt_parts = [
        novel_writer_prompt,
        modes_prompt,
        f"当前启用的模式标识是 `{mode}`。本轮只遵循该模式对应的要求。",
    ]
    if user_system_prompt:
        prompt_parts.append(
            "# 用户最高优先级指令\n\n"
            "以下指令由用户直接配置。在不违反平台安全要求的前提下，优先于前面的默认创作规则：\n\n"
            f"{user_system_prompt}"
        )
    return "\n\n---\n\n".join(prompt_parts)
