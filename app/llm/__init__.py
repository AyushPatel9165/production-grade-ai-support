"""LLM adapters. Domain code depends on the `LLMClient` protocol only (D7)."""

from app.llm.base import LLMClient, LLMRequest, LLMResult, ToolCallRequest, get_llm

__all__ = ["LLMClient", "LLMRequest", "LLMResult", "ToolCallRequest", "get_llm"]
