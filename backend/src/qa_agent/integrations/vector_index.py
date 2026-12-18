import hashlib
import math
import re
from typing import Protocol
from uuid import UUID

import chromadb
from openai import OpenAI

from qa_agent.config import Settings


class Embedder(Protocol):
    key: str

    def vectors(self, texts: list[str]) -> list[list[float]]: ...


def normalize(values: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in values))
    return [value / norm for value in values] if norm else values


class LexicalEmbedder:
    key = "lexical-v1"

    def vectors(self, texts):
        embeddings = []
        for text in texts:
            values = [0.0] * 512
            for token in re.findall(r"\w{2,}", text.casefold()):
                digest = hashlib.blake2b(token.encode(), digest_size=2).digest()
                values[int.from_bytes(digest) % len(values)] += 1.0
            embeddings.append(normalize(values))
        return embeddings


class OpenAIEmbedder:
    def __init__(self, client: OpenAI, model: str):
        self.client = client
        self.model = model
        self.key = model

    def vectors(self, texts):
        result = self.client.embeddings.create(model=self.model, input=texts)
        return [
            normalize(item.embedding) for item in sorted(result.data, key=lambda item: item.index)
        ]


class VectorIndex:
    def __init__(self, client, embedder: Embedder | None = None):
        self.client = client
        self.embedder = embedder or LexicalEmbedder()

    def collection(self, project_id):
        if callable(self.client):
            self.client = self.client()
        variant = hashlib.sha256(self.embedder.key.encode()).hexdigest()[:10]
        return self.client.get_or_create_collection(
            f"qa-{project_id.hex}-{variant}",
            embedding_function=None,
        )

    def put(self, project_id, revision_id, chunks):
        self.collection(project_id).upsert(
            ids=[str(item.id) for item in chunks],
            embeddings=self.embedder.vectors([item.excerpt for item in chunks]),
            metadatas=[
                {"project_id": str(project_id), "version_id": str(revision_id)} for _ in chunks
            ],
        )

    def candidates(self, project_id, text, revision_ids, limit=12):
        if not revision_ids:
            return []
        result = self.collection(project_id).query(
            query_embeddings=self.embedder.vectors([text]),
            where={
                "$and": [
                    {"project_id": str(project_id)},
                    {"version_id": {"$in": [str(item) for item in revision_ids]}},
                ]
            },
            n_results=limit,
            include=["distances"],
        )
        return [
            UUID(item)
            for item, distance in zip(result["ids"][0], result["distances"][0])
            if distance < 1.95
        ]


def connect_index(settings: Settings, client: OpenAI | None = None):
    if settings.chroma_url is None:
        return None
    endpoint = settings.chroma_url
    if settings.embedding_model and client is None:
        raise RuntimeError("Configure QA_LLM_API_KEY for the selected embedding model.")
    embedder = (
        OpenAIEmbedder(client, settings.embedding_model) if settings.embedding_model else None
    )
    return VectorIndex(
        lambda: chromadb.HttpClient(
            host=endpoint.host,
            port=endpoint.port or (443 if endpoint.scheme == "https" else 80),
            ssl=endpoint.scheme == "https",
            settings=chromadb.Settings(anonymized_telemetry=False),
        ),
        embedder,
    )
