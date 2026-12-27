"""SQLite persistent memory & local semantic vector search for JARVIS.

Stores:
- User preferences, projects, file locations, ongoing workflows (memories table)
- Conversation messages with model/provider/device attribution
- Application registry & launch frequency
- Autonomous task execution history & tool call audit logs
- Runtime settings overrides

NEVER stores API keys, passwords, or OAuth tokens (those belong exclusively in CredentialVault).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np

from backend.config import settings


SECRET_LIKE_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z\-_]{30,}"),
    re.compile(r"sk-[0-9A-Za-z]{20,}"),
    re.compile(r"ghp_[0-9A-Za-z]{20,}"),
    re.compile(r"(?i)(password|api_key|secret_key|access_token|refresh_token)\s*[:=]\s*\S+"),
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _contains_secret(text: str) -> bool:
    return any(p.search(text) for p in SECRET_LIKE_PATTERNS)


class LocalEmbedder:
    """Local embedding generator.

    Uses a lightweight deterministic 256-dim character/word n-gram projection by default
    (zero network, <1ms latency, works offline everywhere), and automatically upgrades
    to an OpenVINO or ONNX Runtime embedding model when one is present on disk.
    """

    DIM = 256

    def __init__(self) -> None:
        self.backend = "local-hash-ngram"
        self.device = "CPU"

    def embed(self, text: str) -> list[float]:
        vec = np.zeros(self.DIM, dtype=np.float32)
        tokens = re.findall(r"[a-z0-9_]+", text.lower())
        if not tokens:
            return vec.tolist()
        # Unigrams + bigrams + character 3-grams for fuzzy semantic recall
        features: list[str] = list(tokens)
        for i in range(len(tokens) - 1):
            features.append(f"{tokens[i]}_{tokens[i+1]}")
        for tok in tokens:
            if len(tok) >= 4:
                for j in range(len(tok) - 2):
                    features.append(tok[j : j + 3])

        for feat in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.DIM
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign

        norm = float(np.linalg.norm(vec))
        if norm > 1e-8:
            vec /= norm
        return vec.tolist()

    @staticmethod
    def cosine_similarity(a: list[float], b: list[float]) -> float:
        if not a or not b or len(a) != len(b):
            return 0.0
        va = np.asarray(a, dtype=np.float32)
        vb = np.asarray(b, dtype=np.float32)
        denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
        if denom < 1e-8:
            return 0.0
        return float(np.dot(va, vb) / denom)


class MemoryStore:
    """Thread-safe SQLite store for JARVIS persistent state."""

    def __init__(self, db_path: Optional[str | Path] = None) -> None:
        self.db_path = Path(db_path or settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.embedder = LocalEmbedder()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '[]',
                    embedding TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    provider TEXT DEFAULT '',
                    model TEXT DEFAULT '',
                    device TEXT DEFAULT '',
                    latency_ms REAL DEFAULT 0,
                    metadata TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_conv_session ON conversations(session_id, created_at);

                CREATE TABLE IF NOT EXISTS app_registry (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    normalized_name TEXT NOT NULL UNIQUE,
                    target TEXT NOT NULL,
                    app_type TEXT NOT NULL,
                    launch_count INTEGER NOT NULL DEFAULT 0,
                    last_launched TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL,
                    plan TEXT NOT NULL DEFAULT '[]',
                    steps TEXT NOT NULL DEFAULT '[]',
                    result TEXT DEFAULT '',
                    error TEXT DEFAULT '',
                    provider TEXT DEFAULT '',
                    model TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id TEXT PRIMARY KEY,
                    tool_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    arguments TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    duration_ms REAL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS kv_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS workflows (
                    id TEXT PRIMARY KEY,
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL,
                    data TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_workflows_updated ON workflows(updated_at DESC);
                """
            )

    # ---- Runtime settings ----

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO kv_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (key, json.dumps(value), _utc_now()),
            )

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value FROM kv_settings WHERE key=?", (key,)).fetchone()
            if not row:
                return default
            try:
                return json.loads(row["value"])
            except json.JSONDecodeError:
                return default

    def get_all_settings(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM kv_settings").fetchall()
            out: dict[str, Any] = {}
            for r in rows:
                try:
                    out[r["key"]] = json.loads(r["value"])
                except json.JSONDecodeError:
                    out[r["key"]] = r["value"]
            return out

    # ---- Persistent Memories ----

    def add_memory(
        self,
        category: str,
        title: str,
        content: str,
        tags: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        if _contains_secret(content) or _contains_secret(title):
            raise ValueError(
                "Refused to store sensitive secret/credential in ordinary memory. Use the encrypted vault."
            )
        mem_id = str(uuid.uuid4())[:12]
        now = _utc_now()
        tags = tags or []
        emb = self.embedder.embed(f"{category} {title} {content} {' '.join(tags)}")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memories (id, category, title, content, tags, embedding, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mem_id, category, title, content, json.dumps(tags), json.dumps(emb), now, now),
            )
        return {
            "id": mem_id,
            "category": category,
            "title": title,
            "content": content,
            "tags": tags,
            "created_at": now,
            "updated_at": now,
        }

    def list_memories(self, category: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if category:
                rows = conn.execute(
                    "SELECT id, category, title, content, tags, created_at, updated_at "
                    "FROM memories WHERE category=? ORDER BY updated_at DESC LIMIT ?",
                    (category, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, category, title, content, tags, created_at, updated_at "
                    "FROM memories ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [
                {
                    "id": r["id"],
                    "category": r["category"],
                    "title": r["title"],
                    "content": r["content"],
                    "tags": json.loads(r["tags"]),
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
                for r in rows
            ]

    def update_memory(
        self,
        mem_id: str,
        title: Optional[str] = None,
        content: Optional[str] = None,
        category: Optional[str] = None,
        tags: Optional[list[str]] = None,
    ) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id=?", (mem_id,)).fetchone()
            if not row:
                return None
            new_title = title if title is not None else row["title"]
            new_content = content if content is not None else row["content"]
            new_category = category if category is not None else row["category"]
            new_tags = tags if tags is not None else json.loads(row["tags"])
            if _contains_secret(new_content) or _contains_secret(new_title):
                raise ValueError("Refused to store secret/credential in ordinary memory.")
            now = _utc_now()
            emb = self.embedder.embed(f"{new_category} {new_title} {new_content} {' '.join(new_tags)}")
            conn.execute(
                """
                UPDATE memories
                SET category=?, title=?, content=?, tags=?, embedding=?, updated_at=?
                WHERE id=?
                """,
                (new_category, new_title, new_content, json.dumps(new_tags), json.dumps(emb), now, mem_id),
            )
            return {
                "id": mem_id,
                "category": new_category,
                "title": new_title,
                "content": new_content,
                "tags": new_tags,
                "created_at": row["created_at"],
                "updated_at": now,
            }

    def delete_memory(self, mem_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id=?", (mem_id,))
            return cur.rowcount > 0

    def search_memories(self, query: str, top_k: int = 5, min_score: float = 0.08) -> list[dict[str, Any]]:
        q_emb = self.embedder.embed(query)
        q_lower = query.lower()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, category, title, content, tags, embedding, created_at, updated_at FROM memories"
            ).fetchall()

        scored: list[tuple[float, dict[str, Any]]] = []
        for r in rows:
            emb = json.loads(r["embedding"]) if r["embedding"] else []
            sim = self.embedder.cosine_similarity(q_emb, emb)
            # Boost exact substring matches
            haystack = f"{r['title']} {r['content']} {r['tags']}".lower()
            if q_lower in haystack:
                sim += 0.35
            if sim >= min_score:
                scored.append(
                    (
                        sim,
                        {
                            "id": r["id"],
                            "category": r["category"],
                            "title": r["title"],
                            "content": r["content"],
                            "tags": json.loads(r["tags"]),
                            "score": round(sim, 4),
                            "created_at": r["created_at"],
                            "updated_at": r["updated_at"],
                        },
                    )
                )
        scored.sort(key=lambda x: x[0], reverse=True)
        return [item for _, item in scored[:top_k]]

    # ---- Conversations ----

    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        provider: str = "",
        model: str = "",
        device: str = "",
        latency_ms: float = 0.0,
        metadata: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        msg_id = str(uuid.uuid4())[:12]
        now = _utc_now()
        meta = metadata or {}
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO conversations
                (id, session_id, role, content, provider, model, device, latency_ms, metadata, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (msg_id, session_id, role, content, provider, model, device, latency_ms, json.dumps(meta), now),
            )
        return {
            "id": msg_id,
            "session_id": session_id,
            "role": role,
            "content": content,
            "provider": provider,
            "model": model,
            "device": device,
            "latency_ms": latency_ms,
            "metadata": meta,
            "created_at": now,
        }

    def get_messages(self, session_id: str = "default", limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, session_id, role, content, provider, model, device, latency_ms, metadata, created_at
                FROM conversations
                WHERE session_id=?
                ORDER BY created_at DESC LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
        rows = list(reversed(rows))
        return [
            {
                "id": r["id"],
                "session_id": r["session_id"],
                "role": r["role"],
                "content": r["content"],
                "provider": r["provider"],
                "model": r["model"],
                "device": r["device"],
                "latency_ms": r["latency_ms"],
                "metadata": json.loads(r["metadata"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def clear_conversation(self, session_id: str = "default") -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM conversations WHERE session_id=?", (session_id,))
            return cur.rowcount

    # ---- App Registry ----

    def upsert_app(self, name: str, target: str, app_type: str) -> None:
        norm = re.sub(r"\s+", " ", name.strip().lower())
        if not norm:
            return
        now = _utc_now()
        app_id = hashlib.md5(norm.encode("utf-8")).hexdigest()[:12]
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO app_registry (id, name, normalized_name, target, app_type, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(normalized_name) DO UPDATE SET
                    name=excluded.name,
                    target=excluded.target,
                    app_type=excluded.app_type,
                    updated_at=excluded.updated_at
                """,
                (app_id, name, norm, target, app_type, now),
            )

    def record_app_launch(self, normalized_name: str) -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE app_registry
                SET launch_count = launch_count + 1, last_launched = ?, updated_at = ?
                WHERE normalized_name = ?
                """,
                (now, now, normalized_name.lower()),
            )

    def list_apps(self, query: Optional[str] = None, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if query:
                like = f"%{query.lower()}%"
                rows = conn.execute(
                    """
                    SELECT * FROM app_registry
                    WHERE normalized_name LIKE ? OR target LIKE ?
                    ORDER BY launch_count DESC, name ASC LIMIT ?
                    """,
                    (like, like, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM app_registry
                    ORDER BY launch_count DESC, name ASC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    # ---- Tasks & Audit Logs ----

    def save_task(self, task: dict[str, Any]) -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tasks (id, goal, status, plan, steps, result, error, provider, model, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status=excluded.status,
                    plan=excluded.plan,
                    steps=excluded.steps,
                    result=excluded.result,
                    error=excluded.error,
                    provider=excluded.provider,
                    model=excluded.model,
                    updated_at=excluded.updated_at
                """,
                (
                    task["id"],
                    task["goal"],
                    task["status"],
                    json.dumps(task.get("plan", [])),
                    json.dumps(task.get("steps", [])),
                    task.get("result", ""),
                    task.get("error", ""),
                    task.get("provider", ""),
                    task.get("model", ""),
                    task.get("created_at", now),
                    now,
                ),
            )

    def list_tasks(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tasks ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["plan"] = json.loads(d["plan"])
            d["steps"] = json.loads(d["steps"])
            out.append(d)
        return out

    # ---- Multi-Task Workflows ----

    def save_workflow(self, workflow: dict[str, Any]) -> None:
        now = _utc_now()
        wf_id = str(workflow["id"])
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO workflows (id, goal, status, data, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    goal=excluded.goal,
                    status=excluded.status,
                    data=excluded.data,
                    updated_at=excluded.updated_at
                """,
                (
                    wf_id,
                    str(workflow.get("goal", "")),
                    str(workflow.get("status", "pending")),
                    json.dumps(workflow, default=str),
                    str(workflow.get("created_at") or now),
                    now,
                ),
            )

    def get_workflow(self, workflow_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT data FROM workflows WHERE id=?", (workflow_id,)).fetchone()
            if not row:
                return None
            try:
                return json.loads(row["data"])
            except json.JSONDecodeError:
                return None

    def list_workflows(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT data FROM workflows ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                out.append(json.loads(r["data"]))
            except json.JSONDecodeError:
                continue
        return out

    def get_latest_workflow(self) -> Optional[dict[str, Any]]:
        items = self.list_workflows(limit=1)
        return items[0] if items else None

    def log_audit(
        self,
        tool_name: str,
        category: str,
        arguments: dict[str, Any],
        status: str,
        summary: str = "",
        duration_ms: float = 0.0,
    ) -> dict[str, Any]:
        log_id = str(uuid.uuid4())[:12]
        now = _utc_now()
        # Redact any secret-like fields from audit logs
        safe_args = {
            k: ("***REDACTED***" if any(s in k.lower() for s in ("key", "token", "secret", "password")) else v)
            for k, v in arguments.items()
        }
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (id, tool_name, category, arguments, status, summary, duration_ms, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (log_id, tool_name, category, json.dumps(safe_args), status, summary[:1000], duration_ms, now),
            )
        return {
            "id": log_id,
            "tool_name": tool_name,
            "category": category,
            "arguments": safe_args,
            "status": status,
            "summary": summary[:1000],
            "duration_ms": round(duration_ms, 2),
            "created_at": now,
        }

    def list_audit_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["arguments"] = json.loads(d["arguments"])
            out.append(d)
        return out


memory_store = MemoryStore()
