"""Embeddings for semantic memory search.

Isolated in one file on purpose: switching how vectors are produced should touch
nothing else, and `dims` must live next to the model that determines it. A
`dims` mismatch cannot be corrected later without re-embedding every item.

Mode for this project: **provider**
Model: openai:text-embedding-3-small (1536 dimensions)
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache

#: Must match the model's true output width, and the value in the store index.
DIMS = 1536


@lru_cache(maxsize=1)
def _model():
    """Build the embeddings client once.

    Lazy so that importing this module — which the Agent Server does at
    startup — does not construct a client or read credentials until something
    actually embeds.
    """
    from langchain.embeddings import init_embeddings

    return init_embeddings("openai:text-embedding-3-small")


def embed_sync(texts: Sequence[str]) -> list[list[float]]:
    return _model().embed_documents(list(texts))


async def embed_async(texts: Sequence[str]) -> list[list[float]]:
    return await _model().aembed_documents(list(texts))

