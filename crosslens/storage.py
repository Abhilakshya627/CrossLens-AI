import json
import math
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    """SQLite persistence for documents, chunks, conversations, and evidence."""

    def __init__(self, database_path):
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self):
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    page_count INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS chunks (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    chunk_type TEXT NOT NULL,
                    page_start INTEGER NOT NULL,
                    page_end INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    embedding_json TEXT
                );
                CREATE INDEX IF NOT EXISTS chunks_document_id ON chunks(document_id);
                CREATE TABLE IF NOT EXISTS evidence (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
                    quote TEXT NOT NULL,
                    evidence_type TEXT NOT NULL,
                    page_number INTEGER NOT NULL,
                    section_heading TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS evidence_document_id ON evidence(document_id);
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    citations_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );
                """
            )
            connection.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS chunk_search
                USING fts5(chunk_id UNINDEXED, document_id UNINDEXED, text)
                """
            )

    def create_document(self, document_id, filename):
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO documents(id, filename, status, created_at, updated_at)
                VALUES (?, ?, 'processing', ?, ?)
                """,
                (document_id, filename, now, now)
            )

    def update_document(
        self,
        document_id,
        *,
        status,
        page_count=None,
        metadata=None,
        error=None
    ):
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE documents
                SET status = ?,
                    page_count = COALESCE(?, page_count),
                    metadata_json = COALESCE(?, metadata_json),
                    error = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    page_count,
                    json.dumps(metadata, ensure_ascii=False) if metadata is not None else None,
                    error,
                    utc_now(),
                    document_id
                )
            )
            if connection.total_changes == 0:
                raise KeyError(f"Unknown document: {document_id}")

    def add_chunks(self, document_id, chunks, embeddings=None):
        embeddings = embeddings or {}
        now = utc_now()
        with self._connect() as connection:
            for chunk in chunks:
                chunk_id = chunk["chunk_id"]
                metadata = chunk.get("metadata", {})
                connection.execute(
                    """
                    INSERT OR REPLACE INTO chunks(
                        id, document_id, chunk_type, page_start, page_end,
                        text, metadata_json, embedding_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chunk_id,
                        document_id,
                        chunk.get("chunk_type", "text"),
                        int(chunk.get("page_start", 1)),
                        int(chunk.get("page_end", chunk.get("page_start", 1))),
                        chunk["text"],
                        json.dumps(metadata, ensure_ascii=False),
                        json.dumps(embeddings[chunk_id]) if chunk_id in embeddings else None
                    )
                )
                connection.execute(
                    "DELETE FROM chunk_search WHERE chunk_id = ?",
                    (chunk_id,)
                )
                connection.execute(
                    "INSERT INTO chunk_search(chunk_id, document_id, text) VALUES (?, ?, ?)",
                    (chunk_id, document_id, chunk["text"])
                )
                connection.execute(
                    """
                    INSERT OR REPLACE INTO evidence(
                        id, document_id, chunk_id, quote, evidence_type,
                        page_number, section_heading, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chunk_id,
                        document_id,
                        chunk_id,
                        chunk["text"],
                        chunk.get("chunk_type", "text"),
                        int(chunk.get("page_start", 1)),
                        metadata.get("section_heading"),
                        now
                    )
                )

    def list_documents(self):
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT d.*,
                       (SELECT COUNT(*) FROM chunks c WHERE c.document_id = d.id) AS chunk_count
                FROM documents d
                ORDER BY d.created_at DESC
                """
            ).fetchall()
        return [self._document_dict(row) for row in rows]

    def get_document(self, document_id):
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT d.*,
                       (SELECT COUNT(*) FROM chunks c WHERE c.document_id = d.id) AS chunk_count
                FROM documents d WHERE d.id = ?
                """,
                (document_id,)
            ).fetchone()
        return self._document_dict(row) if row else None

    @staticmethod
    def _document_dict(row):
        if row is None:
            return None
        result = dict(row)
        result["metadata"] = json.loads(result.pop("metadata_json"))
        return result

    def get_chunks(self, document_id):
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT c.*, d.filename
                FROM chunks c JOIN documents d ON d.id = c.document_id
                WHERE c.document_id = ? ORDER BY c.page_start, c.id
                """,
                (document_id,)
            ).fetchall()
        return [self._chunk_dict(row) for row in rows]

    @staticmethod
    def _chunk_dict(row):
        result = dict(row)
        result["metadata"] = json.loads(result.pop("metadata_json"))
        result["embedding"] = (
            json.loads(result.pop("embedding_json"))
            if result["embedding_json"] else None
        )
        result.pop("embedding_json", None)
        return result

    def search(self, query, *, document_ids=None, query_embedding=None, limit=8):
        terms = list(dict.fromkeys(
            word.casefold()
            for word in re.findall(r"[^\W_]+", query, flags=re.UNICODE)
            if len(word) > 1
        ))
        if not terms:
            return [], "none"

        filters = tuple(document_ids or ())
        lexical = []
        match = " OR ".join(f'"{term}"*' for term in terms)
        with self._connect() as connection:
            try:
                rows = connection.execute(
                    """
                    SELECT chunk_id, document_id, bm25(chunk_search) AS score
                    FROM chunk_search
                    WHERE chunk_search MATCH ?
                    ORDER BY score
                    LIMIT 100
                    """,
                    (match,)
                ).fetchall()
                lexical = [
                    row for row in rows
                    if not filters or row["document_id"] in filters
                ]
            except sqlite3.OperationalError:
                lexical = []

            vector_rows = []
            if query_embedding:
                rows = connection.execute(
                    """
                    SELECT c.*, d.filename
                    FROM chunks c JOIN documents d ON d.id = c.document_id
                    WHERE c.embedding_json IS NOT NULL
                    """
                ).fetchall()
                for row in rows:
                    if filters and row["document_id"] not in filters:
                        continue
                    vector = json.loads(row["embedding_json"])
                    similarity = self._cosine_similarity(query_embedding, vector)
                    if similarity > 0:
                        vector_rows.append((similarity, row))

            chunk_ids = list(dict.fromkeys(
                [row["chunk_id"] for row in lexical]
                + [row["id"] for _, row in sorted(
                    vector_rows, key=lambda item: item[0], reverse=True
                )[:100]]
            ))
            if not chunk_ids:
                return [], "keyword_only" if not query_embedding else "hybrid"

            candidates = {}
            for row in lexical:
                candidates[row["chunk_id"]] = {"lexical_rank": len(candidates) + 1}
            for rank, (_, row) in enumerate(
                sorted(vector_rows, key=lambda item: item[0], reverse=True),
                start=1
            ):
                candidates.setdefault(row["id"], {})["vector_rank"] = rank
            rows = connection.execute(
                f"""
                SELECT c.*, d.filename
                FROM chunks c JOIN documents d ON d.id = c.document_id
                WHERE c.id IN ({",".join("?" for _ in chunk_ids)})
                """,
                chunk_ids
            ).fetchall()

        results = []
        for row in rows:
            item = self._chunk_dict(row)
            ranks = candidates.get(item["id"], {})
            item["score"] = sum(
                1 / (60 + rank)
                for rank in ranks.values()
            )
            results.append(item)
        results.sort(key=lambda item: item["score"], reverse=True)
        mode = "hybrid" if query_embedding else "keyword_only"
        return results[:limit], mode

    @staticmethod
    def _cosine_similarity(first, second):
        if len(first) != len(second) or not first:
            return 0.0
        dot = sum(a * b for a, b in zip(first, second))
        first_norm = math.sqrt(sum(value * value for value in first))
        second_norm = math.sqrt(sum(value * value for value in second))
        return dot / (first_norm * second_norm) if first_norm and second_norm else 0.0

    def create_conversation(self, conversation_id):
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO conversations(id, created_at, updated_at) VALUES (?, ?, ?)",
                (conversation_id, now, now)
            )

    def conversation_exists(self, conversation_id):
        with self._connect() as connection:
            return connection.execute(
                "SELECT 1 FROM conversations WHERE id = ?",
                (conversation_id,)
            ).fetchone() is not None

    def add_message(self, conversation_id, role, content, citations=None):
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO messages(conversation_id, role, content, citations_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    role,
                    content,
                    json.dumps(citations or [], ensure_ascii=False),
                    now
                )
            )
            connection.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id)
            )

    def get_messages(self, conversation_id, limit=12):
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT role, content, citations_json, created_at
                FROM messages WHERE conversation_id = ?
                ORDER BY id DESC LIMIT ?
                """,
                (conversation_id, limit)
            ).fetchall()
        return [
            {
                "role": row["role"],
                "content": row["content"],
                "citations": json.loads(row["citations_json"]),
                "created_at": row["created_at"]
            }
            for row in reversed(rows)
        ]

    def get_evidence_graph(self, document_ids=None):
        filters = tuple(document_ids or ())
        with self._connect() as connection:
            documents = connection.execute(
                "SELECT id, filename FROM documents ORDER BY filename"
            ).fetchall()
            evidence = connection.execute(
                """
                SELECT e.id, e.document_id, e.quote, e.evidence_type,
                       e.page_number, e.section_heading, d.filename
                FROM evidence e JOIN documents d ON d.id = e.document_id
                ORDER BY e.document_id, e.page_number, e.id
                """
            ).fetchall()
        if filters:
            documents = [row for row in documents if row["id"] in filters]
            evidence = [row for row in evidence if row["document_id"] in filters]
        nodes = [
            {"id": row["id"], "type": "document", "label": row["filename"]}
            for row in documents
        ]
        edges = []
        for row in evidence:
            nodes.append({
                "id": row["id"],
                "type": "source_passage",
                "label": row["quote"][:180],
                "document_id": row["document_id"],
                "filename": row["filename"],
                "page_number": row["page_number"],
                "section_heading": row["section_heading"],
                "evidence_type": row["evidence_type"]
            })
            edges.append({
                "source": row["document_id"],
                "target": row["id"],
                "type": "CONTAINS"
            })
        return {"nodes": nodes, "edges": edges}

    def delete_document(self, document_id):
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM chunk_search WHERE document_id = ?",
                (document_id,)
            )
            cursor = connection.execute(
                "DELETE FROM documents WHERE id = ?",
                (document_id,)
            )
            return cursor.rowcount > 0

    def counts(self):
        with self._connect() as connection:
            documents = connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            chunks = connection.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        return {"documents": documents, "chunks": chunks}
