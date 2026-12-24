"""Retrieval over specifications, guidelines and earlier fixes: keyword and vector search, merged by rank.

PostgreSQL answers the vector part with pgvector and an HNSW index. SQLite compares all vectors, which is fast enough for
the documents of one project.
"""

from __future__ import annotations

import array
import hashlib
import math
import os
import re
import urllib.request
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .rtl import Design
from .store import Store

DIMENSIONS = 384
STOP = {
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "does", "for", "from", "has", "if", "in", "is", "it", "its", "no", "not",
    "of", "on", "or", "that", "the", "this", "to", "when", "while", "with",
}  # fmt: skip


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


def words(text: str) -> list[str]:
    """Identifiers also count by their parts, so that 'write pointer' finds wptr's documentation by 'write_ptr'."""
    out = []
    for token in re.findall(r"[a-z][a-z0-9_]*|\d+", text.lower()):
        parts = [p for p in token.split("_") if p]
        out += [token, *parts] if len(parts) > 1 else parts
    return [_stem(w) for w in out if w not in STOP]


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


class HashEmbedder:
    """Feature hashing of words and character trigrams. It needs no model, so tests and offline use are deterministic."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        vector = [0.0] * DIMENSIONS
        for word, count in Counter(words(text)).items():
            grams = [f" {word} "[i : i + 3] for i in range(len(word))]
            for feature, weight in [(word, 1.0), *((g, 0.3) for g in grams)]:
                digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
                index = int.from_bytes(digest[:4], "little") % DIMENSIONS
                vector[index] += (1 if digest[4] & 1 else -1) * weight * (1 + math.log(count))
        return _unit(vector)


class ServerEmbedder:
    """Embeddings from an OpenAI-compatible server, for example llama.cpp with bge-small-en-v1.5."""

    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/")

    def embed(self, texts: list[str]) -> list[list[float]]:
        import json

        body = json.dumps({"input": texts, "model": "embedding"}).encode()
        request = urllib.request.Request(f"{self.url}/embeddings", body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=120) as response:
            data = json.load(response)["data"]
        return [_unit(d["embedding"]) for d in sorted(data, key=lambda d: d["index"])]


def default_embedder() -> Embedder:
    url = os.environ.get("SLACKLINE_EMBED_URL")
    return ServerEmbedder(url) if url else HashEmbedder()


def _unit(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


@dataclass(frozen=True)
class Hit:
    source: str
    title: str
    body: str
    score: float


def chunks(source: str, markdown: str) -> list[tuple[str, str]]:
    """One chunk for each section, because a specification section describes one behaviour."""
    out, title = [], source
    top = re.search(r"^# (.+)$", markdown, re.M)
    if top:
        title = top.group(1).strip()
    for part in re.split(r"^## ", markdown, flags=re.M)[1:]:
        head, _, body = part.partition("\n")
        if body.strip():
            out.append((f"{title} / {head.strip()}", " ".join(body.split())))
    return out


class Knowledge:
    def __init__(self, store: Store, embedder: Embedder | None = None) -> None:
        self.store, self.embedder = store, embedder or default_embedder()

    def add(self, source: str, sections: list[tuple[str, str]]) -> int:
        """Adds or replaces sections. The id is derived from source and title, so adding again is harmless."""
        vectors = self.embedder.embed([f"{title}. {body}" for title, body in sections]) if sections else []
        with self.store.transaction():
            for (title, body), vector in zip(sections, vectors, strict=True):
                key = hashlib.sha256(f"{source}\n{title}".encode()).hexdigest()[:16]
                self.store.run(
                    "INSERT INTO documents (id, source, title, body, embedding) VALUES (?, ?, ?, ?, ?)"
                    " ON CONFLICT (id) DO UPDATE SET body = excluded.body, embedding = excluded.embedding",
                    (key, source, title, body, self._encode(vector)),
                )
        return len(sections)

    def add_design(self, design: Design) -> int:
        return self.add(design.name, chunks(design.name, design.spec)) if design.spec else 0

    def remember_fix(self, design: str, signal: str, root_cause: str, before: str, after: str) -> None:
        """A verified fix becomes a document, so that a similar failure finds it later."""
        body = f"{root_cause} Wrong: {before.strip()} Correct: {after.strip()}"
        self.add("fixes", [(f"{design}: wrong {signal} ({hashlib.sha256(body.encode()).hexdigest()[:6]})", body)])

    def search(self, query: str, limit: int = 4, source: str | None = None) -> list[Hit]:
        """Reciprocal rank fusion of BM25 and vector search. Neither needs its scores calibrated against the other."""
        where, params = (" WHERE source = ?", [source]) if source else ("", [])
        documents = {r["id"]: r for r in self.store.rows(f"SELECT id, source, title, body FROM documents{where}", params)}
        if not documents:
            return []
        fused: Counter[str] = Counter()
        for ranking in (self._keywords(query, documents), self._near(query, source, 4 * limit)):
            for rank, key in enumerate(ranking[: 4 * limit]):
                fused[key] += 1.0 / (60 + rank)  # type: ignore[assignment]
        return [
            Hit(documents[k]["source"], documents[k]["title"], documents[k]["body"], round(score, 5))
            for k, score in sorted(fused.items(), key=lambda kv: -kv[1])[:limit]
        ]

    def _keywords(self, query: str, documents: dict[str, dict[str, str]], k1: float = 1.4, b: float = 0.6) -> list[str]:
        bags = {key: Counter(words(f"{d['title']} {d['title']} {d['body']}")) for key, d in documents.items()}
        average = sum(sum(bag.values()) for bag in bags.values()) / len(bags)
        scores: dict[str, float] = {}
        for term in set(words(query)):
            matching = [key for key, bag in bags.items() if term in bag]
            weight = math.log(1 + (len(bags) - len(matching) + 0.5) / (len(matching) + 0.5))
            for key in matching:
                count, length = bags[key][term], sum(bags[key].values())
                scores[key] = scores.get(key, 0.0) + weight * count * (k1 + 1) / (count + k1 * (1 - b + b * length / average))
        return sorted(scores, key=lambda key: -scores[key])

    def _near(self, query: str, source: str | None, limit: int) -> list[str]:
        vector = self.embedder.embed([query])[0]
        where, params = (" WHERE source = ?", [source]) if source else ("", [])
        if self.store.postgres:
            sql = f"SELECT id FROM documents{where} ORDER BY embedding <=> ?::vector LIMIT ?"
            return [r["id"] for r in self.store.rows(sql, [*params, self._encode(vector), limit])]
        rows = self.store.rows(f"SELECT id, embedding FROM documents{where}", params)
        scored = [(sum(x * y for x, y in zip(vector, array.array("f", r["embedding"]), strict=True)), r["id"]) for r in rows]
        return [key for _, key in sorted(scored, reverse=True)[:limit]]

    def _encode(self, vector: list[float]) -> str | bytes:
        if self.store.postgres:
            return "[" + ",".join(f"{x:.6f}" for x in vector) + "]"
        return array.array("f", vector).tobytes()

    def as_text(self, query: str, limit: int = 3) -> str:
        """Search results as the agent sees them."""
        return "\n\n".join(f"[{h.title}]\n{h.body}" for h in self.search(query, limit)) or "Nothing found."


def index_project(knowledge: Knowledge, designs: list[Design], docs: Path | None = None) -> int:
    count = sum(knowledge.add_design(d) for d in designs)
    for path in sorted(docs.glob("*.md")) if docs and docs.exists() else []:
        count += knowledge.add(path.stem, chunks(path.stem, path.read_text(encoding="utf-8")))
    return count
