from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from langchain_openai import ChatOpenAI

from backend.config import LlmConfig


class ChatOpenAIWithReasoning(ChatOpenAI):
    """ChatOpenAI that preserves OpenAI-compatible reasoning stream deltas."""

    def _convert_chunk_to_generation_chunk(
        self,
        chunk: dict[str, Any],
        default_chunk_class: type,
        base_generation_info: dict[str, Any] | None,
    ) -> ChatGenerationChunk | None:
        generation = super()._convert_chunk_to_generation_chunk(
            chunk,
            default_chunk_class,
            base_generation_info,
        )
        if generation is None or not isinstance(generation.message, AIMessageChunk):
            return generation

        reasoning = _extract_reasoning_delta(chunk)
        if reasoning:
            generation.message.additional_kwargs["reasoning_content"] = reasoning
        return generation


def _extract_reasoning_delta(chunk: dict[str, Any]) -> str:
    choices = chunk.get("choices", []) or chunk.get("chunk", {}).get("choices", [])
    if not choices:
        return ""
    delta = choices[0].get("delta")
    if not isinstance(delta, dict):
        return ""
    value = delta.get("reasoning_content") or delta.get("reasoning")
    return value if isinstance(value, str) else ""


def build_chat_model(config: LlmConfig) -> ChatOpenAIWithReasoning:
    kwargs: dict[str, Any] = {
        "model": config.model,
        "api_key": config.api_key or "not-configured",
        "streaming": True,
        "max_tokens": config.max_tokens,
    }
    if config.base_url:
        kwargs["base_url"] = config.base_url
        kwargs["extra_body"] = {"enable_thinking": config.enable_thinking}
    return ChatOpenAIWithReasoning(**kwargs)
