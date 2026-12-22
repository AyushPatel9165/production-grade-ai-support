"""Embedding providers behind one interface (PRD D7: provider-agnostic core)."""

from app.embed.base import Embedder, HashEmbedder, get_embedder

__all__ = ["Embedder", "HashEmbedder", "get_embedder"]
