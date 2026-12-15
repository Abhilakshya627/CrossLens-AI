import json
import math
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import labels
from .repositories.interfaces import (
    ConversationRepository,
    DocumentRepository,
    KnowledgeGraphRepository,
    VectorRepository,
    VerificationRepository,
)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class Store(
    DocumentRepository,
    VectorRepository,
    KnowledgeGraphRepository,
    VerificationRepository,
    ConversationRepository,
):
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
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT,
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT REFERENCES conversations(id) ON DELETE CASCADE,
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
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    citations_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS facts (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
                    statement TEXT NOT NULL,
                    evidence_quote TEXT NOT NULL,
                    category TEXT,
                    validation_status TEXT NOT NULL DEFAULT 'verified_quote',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS facts_document_id ON facts(document_id);
                CREATE TABLE IF NOT EXISTS claims (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
                    statement TEXT NOT NULL,
                    evidence_quote TEXT NOT NULL,
                    validation_status TEXT NOT NULL DEFAULT 'verified_quote',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS claims_document_id ON claims(document_id);
                CREATE TABLE IF NOT EXISTS entities (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    evidence_quote TEXT NOT NULL,
                    validation_status TEXT NOT NULL DEFAULT 'verified_quote',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS entities_document_id ON entities(document_id);
                CREATE TABLE IF NOT EXISTS evidence_relations (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    source_id TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    relation TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    target_type TEXT NOT NULL,
                    evidence_quote TEXT,
                    validation_status TEXT NOT NULL DEFAULT 'verified_quote',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS evidence_relations_doc ON evidence_relations(document_id);
                CREATE TABLE IF NOT EXISTS verifications (
                    id TEXT PRIMARY KEY,
                    claim TEXT NOT NULL,
                    status TEXT NOT NULL,
                    reasoning TEXT NOT NULL,
                    supporting_json TEXT NOT NULL DEFAULT '[]',
                    contradicting_json TEXT NOT NULL DEFAULT '[]',
                    qualifying_json TEXT NOT NULL DEFAULT '[]',
                    missing_json TEXT NOT NULL DEFAULT '[]',
                    document_ids_json TEXT NOT NULL DEFAULT '[]',
                    deterministic_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS verifications_created ON verifications(created_at DESC);
                CREATE TABLE IF NOT EXISTS claim_bundles (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    claim_number TEXT,
                    selected_policy_document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS claim_bundles_conversation_id ON claim_bundles(conversation_id);
                CREATE TABLE IF NOT EXISTS photo_observations (
                    id TEXT PRIMARY KEY,
                    bundle_id TEXT NOT NULL REFERENCES claim_bundles(id) ON DELETE CASCADE,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    image_id TEXT NOT NULL,
                    part_raw TEXT NOT NULL,
                    part_normalized TEXT NOT NULL,
                    visible INTEGER NOT NULL CHECK(visible IN (0, 1)),
                    damage TEXT NOT NULL CHECK(damage IN ('yes', 'no', 'unclear', 'not_assessed')),
                    damage_description TEXT,
                    visibility_limit TEXT,
                    model_name TEXT NOT NULL,
                    prompt_version TEXT NOT NULL,
                    raw_response TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    CHECK(visible = 1 OR damage = 'not_assessed')
                );
                CREATE INDEX IF NOT EXISTS photo_observations_bundle_id ON photo_observations(bundle_id);
                CREATE TABLE IF NOT EXISTS evidence_links (
                    id TEXT PRIMARY KEY,
                    bundle_id TEXT NOT NULL REFERENCES claim_bundles(id) ON DELETE CASCADE,
                    link_type TEXT NOT NULL,
                    source_a TEXT NOT NULL,
                    source_b TEXT NOT NULL,
                    value TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS evidence_links_bundle_id ON evidence_links(bundle_id);
                CREATE TABLE IF NOT EXISTS findings (
                    id TEXT PRIMARY KEY,
                    bundle_id TEXT NOT NULL REFERENCES claim_bundles(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL,
                    label TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    sources_json TEXT NOT NULL,
                    formula TEXT,
                    inputs_json TEXT NOT NULL,
                    link_ids_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS findings_bundle_id ON findings(bundle_id);
                CREATE TABLE IF NOT EXISTS photo_errors (
                    bundle_id TEXT NOT NULL REFERENCES claim_bundles(id) ON DELETE CASCADE,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    image_id TEXT NOT NULL,
                    error TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (bundle_id, document_id, image_id)
                );
                """
            )
            try:
                connection.execute("ALTER TABLE conversations ADD COLUMN title TEXT")
            except Exception:
                pass
            try:
                connection.execute("ALTER TABLE conversations ADD COLUMN status TEXT NOT NULL DEFAULT 'ACTIVE'")
            except Exception:
                pass
            try:
                connection.execute("ALTER TABLE documents ADD COLUMN conversation_id TEXT REFERENCES conversations(id) ON DELETE CASCADE")
            except Exception:
                pass
            try:
                connection.execute("CREATE INDEX IF NOT EXISTS documents_conversation_id ON documents(conversation_id)")
            except Exception:
                pass
            try:
                connection.execute("ALTER TABLE verifications ADD COLUMN deterministic_json TEXT NOT NULL DEFAULT '{}'")
            except Exception:
                pass
            existing = {row["name"] for row in connection.execute("PRAGMA table_info(documents)")}
            for name, definition in (
                ("role", "TEXT"),
                ("bundle_id", "TEXT REFERENCES claim_bundles(id) ON DELETE SET NULL"),
                ("policy_version", "TEXT"),
                ("effective_from", "TEXT"),
                ("effective_to", "TEXT"),
                ("parent_policy_document_id", "TEXT REFERENCES documents(id) ON DELETE SET NULL"),
            ):
                if name not in existing:
                    connection.execute(f"ALTER TABLE documents ADD COLUMN {name} {definition}")
            relation_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(evidence_relations)")
            }
            if "link_id" not in relation_columns:
                connection.execute(
                    "ALTER TABLE evidence_relations ADD COLUMN "
                    "link_id TEXT REFERENCES evidence_links(id) ON DELETE CASCADE"
                )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS evidence_relations_link_id ON evidence_relations(link_id)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS documents_bundle_id ON documents(bundle_id)"
            )
            connection.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS chunk_search
                USING fts5(chunk_id UNINDEXED, document_id UNINDEXED, text)
                """
            )

    def create_document(self, document_id, filename, conversation_id=None, role=None):
        now = utc_now()
        with self._connect() as connection:
            if conversation_id:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO conversations(id, title, status, created_at, updated_at)
                    VALUES (?, ?, 'ACTIVE', ?, ?)
                    """,
                    (conversation_id, f"Consultation on {filename}", now, now)
                )
            connection.execute(
                """
                INSERT INTO documents(id, filename, status, conversation_id, role, created_at, updated_at)
                VALUES (?, ?, 'processing', ?, ?, ?, ?)
                """,
                (document_id, filename, conversation_id, role, now, now)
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

    def update_document_details(self, document_id, details):
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE documents
                SET role = :role,
                    policy_version = :policy_version,
                    effective_from = :effective_from,
                    effective_to = :effective_to,
                    parent_policy_document_id = :parent_policy_document_id,
                    updated_at = :now
                WHERE id = :id
                """,
                {**details, "id": document_id, "now": utc_now()}
            )
            self._clear_document_analysis(connection, document_id)
            if details["role"] != "policy":
                connection.execute(
                    """
                    UPDATE claim_bundles SET selected_policy_document_id = NULL
                    WHERE selected_policy_document_id = ?
                    """,
                    (document_id,)
                )
                connection.execute(
                    """
                    UPDATE documents SET parent_policy_document_id = NULL
                    WHERE parent_policy_document_id = ?
                    """,
                    (document_id,)
                )

    def create_bundle(self, bundle_id, conversation_id, name, claim_number=None):
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO claim_bundles(
                    id, conversation_id, name, claim_number, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (bundle_id, conversation_id, name, claim_number, now, now)
            )

    def get_bundle(self, bundle_id):
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM claim_bundles WHERE id = ?", (bundle_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_bundles(self, conversation_id):
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM claim_bundles
                WHERE conversation_id = ?
                ORDER BY created_at DESC
                """,
                (conversation_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_bundle(self, bundle_id):
        with self._connect() as connection:
            cursor = connection.execute("DELETE FROM claim_bundles WHERE id = ?", (bundle_id,))
            return cursor.rowcount > 0

    def attach_document(self, bundle_id, document_id):
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                "UPDATE documents SET bundle_id = ?, updated_at = ? WHERE id = ?",
                (bundle_id, now, document_id)
            )
            connection.execute(
                "UPDATE claim_bundles SET updated_at = ? WHERE id = ?", (now, bundle_id)
            )
            self._clear_analysis(connection, bundle_id)

    def detach_document(self, bundle_id, document_id):
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                "UPDATE documents SET bundle_id = NULL, updated_at = ? WHERE id = ? AND bundle_id = ?",
                (now, document_id, bundle_id)
            )
            for table in ("photo_observations", "photo_errors"):
                connection.execute(
                    f"DELETE FROM {table} WHERE bundle_id = ? AND document_id = ?",
                    (bundle_id, document_id)
                )
            connection.execute(
                """
                UPDATE claim_bundles
                SET selected_policy_document_id = NULLIF(selected_policy_document_id, ?),
                    updated_at = ?
                WHERE id = ?
                """,
                (document_id, now, bundle_id)
            )
            self._clear_analysis(connection, bundle_id)

    def select_policy(self, bundle_id, document_id):
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE claim_bundles
                SET selected_policy_document_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (document_id, utc_now(), bundle_id)
            )
            self._clear_analysis(connection, bundle_id)

    def replace_observations(
        self, bundle_id, document_id, image_id, observations, model_name, prompt_version, raw_response
    ):
        now = utc_now()
        with self._connect() as connection:
            # The photo may have been removed while the model was running.
            if not connection.execute(
                "SELECT 1 FROM documents WHERE id = ? AND bundle_id = ?", (document_id, bundle_id)
            ).fetchone():
                raise ValueError("The photo is no longer in this bundle.")
            self._clear_analysis(connection, bundle_id)
            for table in ("photo_observations", "photo_errors"):
                connection.execute(
                    f"DELETE FROM {table} WHERE bundle_id = ? AND document_id = ? AND image_id = ?",
                    (bundle_id, document_id, image_id)
                )
            connection.executemany(
                """
                INSERT INTO photo_observations(
                    id, bundle_id, document_id, image_id, part_raw, part_normalized, visible,
                    damage, damage_description, visibility_limit, model_name, prompt_version,
                    raw_response, created_at
                ) VALUES (
                    :id, :bundle_id, :document_id, :image_id, :part_raw, :part_normalized, :visible,
                    :damage, :damage_description, :visibility_limit, :model_name, :prompt_version,
                    :raw_response, :created_at
                )
                """,
                [
                    {
                        **item,
                        "id": uuid.uuid4().hex,
                        "bundle_id": bundle_id,
                        "document_id": document_id,
                        "image_id": image_id,
                        "model_name": model_name,
                        "prompt_version": prompt_version,
                        "raw_response": raw_response,
                        "created_at": now
                    }
                    for item in observations
                ]
            )

    @staticmethod
    def _clear_analysis(connection, bundle_id):
        """Drop results that no longer match the bundle; graph edges go with their links."""
        for table in ("evidence_links", "findings"):
            connection.execute(f"DELETE FROM {table} WHERE bundle_id = ?", (bundle_id,))

    def _clear_document_analysis(self, connection, document_id):
        row = connection.execute(
            "SELECT bundle_id FROM documents WHERE id = ?", (document_id,)
        ).fetchone()
        if row and row["bundle_id"]:
            self._clear_analysis(connection, row["bundle_id"])

    def save_analysis(self, bundle_id, links, findings):
        now = utc_now()
        relations = {labels.VERIFIED: "supports", labels.CONTRADICTED: "contradicts"}
        with self._connect() as connection:
            self._clear_analysis(connection, bundle_id)
            for link in links:
                source_a, source_b = link["source_a"], link["source_b"]
                if not source_a.get("document_id") or not source_b.get("document_id"):
                    raise ValueError("An evidence link needs a source document on both sides.")
                connection.execute(
                    """
                    INSERT INTO evidence_links(
                        id, bundle_id, link_type, source_a, source_b, value, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        link["id"], bundle_id, link["link_type"],
                        json.dumps(source_a, ensure_ascii=False),
                        json.dumps(source_b, ensure_ascii=False),
                        link["value"], link["status"], now
                    )
                )
                if link["status"] not in relations:
                    continue
                nodes = [
                    (source.get("chunk_id") or source["document_id"],
                     "source_passage" if source.get("chunk_id") else "document")
                    for source in (source_a, source_b)
                ]
                connection.execute(
                    """
                    INSERT INTO evidence_relations(
                        id, document_id, source_id, source_type, relation,
                        target_id, target_type, evidence_quote, created_at, link_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"LINK_{link['id']}", source_a["document_id"], *nodes[0],
                        relations[link["status"]], *nodes[1], source_a["quote"], now, link["id"]
                    )
                )
            connection.executemany(
                """
                INSERT INTO findings(
                    id, bundle_id, kind, label, summary, sources_json, formula,
                    inputs_json, link_ids_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        item["id"], bundle_id, item["kind"], item["label"], item["summary"],
                        json.dumps(item["sources"], ensure_ascii=False), item["formula"],
                        json.dumps(item["inputs"], ensure_ascii=False),
                        json.dumps(item["link_ids"]), now
                    )
                    for item in findings
                ]
            )

    def list_evidence_links(self, bundle_id):
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM evidence_links WHERE bundle_id = ? ORDER BY rowid", (bundle_id,)
            ).fetchall()
        return [
            {
                **dict(row),
                "source_a": json.loads(row["source_a"]),
                "source_b": json.loads(row["source_b"])
            }
            for row in rows
        ]

    def list_findings(self, bundle_id):
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM findings WHERE bundle_id = ? ORDER BY rowid", (bundle_id,)
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            for name in ("sources", "inputs", "link_ids"):
                item[name] = json.loads(item.pop(f"{name}_json"))
            results.append(item)
        return results

    def save_photo_error(self, bundle_id, document_id, image_id, error):
        with self._connect() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO photo_errors(bundle_id, document_id, image_id, error, created_at)
                SELECT bundle_id, id, ?, ?, ? FROM documents WHERE id = ? AND bundle_id = ?
                """,
                (image_id, error, utc_now(), document_id, bundle_id)
            )

    def list_photo_errors(self, bundle_id):
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM photo_errors WHERE bundle_id = ?", (bundle_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def list_observations(self, bundle_id):
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM photo_observations WHERE bundle_id = ? ORDER BY rowid",
                (bundle_id,)
            ).fetchall()
        return [dict(row) for row in rows]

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

    def list_documents(self, conversation_id=None):
        with self._connect() as connection:
            if conversation_id is not None:
                rows = connection.execute(
                    """
                    SELECT d.*,
                           (SELECT COUNT(*) FROM chunks c WHERE c.document_id = d.id) AS chunk_count
                    FROM documents d
                    WHERE d.conversation_id = ?
                    ORDER BY d.created_at DESC
                    """,
                    (conversation_id,)
                ).fetchall()
            else:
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

    def search(
        self,
        query,
        *,
        conversation_id=None,
        document_ids=None,
        query_embedding=None,
        limit=8
    ):
        terms = list(dict.fromkeys(
            word.casefold()
            for word in re.findall(r"[^\W_]+", query, flags=re.UNICODE)
            if len(word) > 1
        ))
        if not terms:
            return [], "none"

        if conversation_id:
            conv_docs = self.list_documents(conversation_id=conversation_id)
            conv_doc_ids = {d["id"] for d in conv_docs}
            if not conv_doc_ids:
                return [], "none"
            if document_ids:
                filters = tuple(did for did in document_ids if did in conv_doc_ids)
                if not filters:
                    return [], "none"
            else:
                filters = tuple(conv_doc_ids)
        else:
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

    def create_conversation(self, conversation_id, title=None):
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO conversations(id, title, status, created_at, updated_at)
                VALUES (?, ?, 'ACTIVE', ?, ?)
                """,
                (conversation_id, title or "New Consultation", now, now)
            )
        return self.get_conversation(conversation_id)

    def conversation_exists(self, conversation_id):
        with self._connect() as connection:
            return connection.execute(
                "SELECT 1 FROM conversations WHERE id = ?",
                (conversation_id,)
            ).fetchone() is not None

    def rename_conversation(self, conversation_id, title):
        now = utc_now()
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (title.strip(), now, conversation_id)
            )
            return cursor.rowcount > 0

    def set_conversation_status(self, conversation_id, status):
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                "UPDATE conversations SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, conversation_id)
            )

    def get_conversation(self, conversation_id):
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT c.id, c.title, c.status, c.created_at, c.updated_at,
                       (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count,
                       (SELECT COUNT(*) FROM documents d WHERE d.conversation_id = c.id) AS document_count
                FROM conversations c
                WHERE c.id = ?
                """,
                (conversation_id,)
            ).fetchone()
        if not row:
            return None
        res = dict(row)
        res["documents"] = self.list_documents(conversation_id=conversation_id)
        return res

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

    def list_conversations(self, limit=50):
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT c.id, c.title, c.status, c.created_at, c.updated_at,
                       (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count,
                       (SELECT COUNT(*) FROM documents d WHERE d.conversation_id = c.id) AS document_count,
                       (SELECT m.content FROM messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message
                FROM conversations c
                WHERE c.status != 'DELETING'
                ORDER BY c.updated_at DESC
                LIMIT ?
                """,
                (limit,)
            ).fetchall()
        return [
            {
                "id": row["id"],
                "title": row["title"] or "New Consultation",
                "status": row["status"] or "ACTIVE",
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "message_count": row["message_count"],
                "document_count": row["document_count"],
                "last_message": row["last_message"] or ""
            }
            for row in rows
        ]

    def delete_conversation(self, conversation_id):
        with self._connect() as connection:
            connection.execute(
                """
                DELETE FROM chunk_search
                WHERE document_id IN (SELECT id FROM documents WHERE conversation_id = ?)
                """,
                (conversation_id,)
            )
            cursor = connection.execute(
                "DELETE FROM conversations WHERE id = ?",
                (conversation_id,)
            )
            return cursor.rowcount > 0

    def add_extracted_knowledge(self, document_id, knowledge):
        now = utc_now()
        with self._connect() as connection:
            # Add facts
            for index, item in enumerate(knowledge.get("facts", []), start=1):
                fact_id = f"{document_id}_F{index}"
                connection.execute(
                    """
                    INSERT OR REPLACE INTO facts(
                        id, document_id, chunk_id, statement, evidence_quote,
                        category, validation_status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        fact_id,
                        document_id,
                        item.get("chunk_id", f"{document_id}_P1_C1"),
                        item.get("statement", ""),
                        item.get("evidence_quote", ""),
                        item.get("category", "general"),
                        item.get("validation_status", "verified_quote"),
                        now
                    )
                )

            # Add claims
            for index, item in enumerate(knowledge.get("claims", []), start=1):
                claim_id = f"{document_id}_CLM{index}"
                connection.execute(
                    """
                    INSERT OR REPLACE INTO claims(
                        id, document_id, chunk_id, statement, evidence_quote,
                        validation_status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        claim_id,
                        document_id,
                        item.get("chunk_id", f"{document_id}_P1_C1"),
                        item.get("statement", ""),
                        item.get("evidence_quote", ""),
                        item.get("validation_status", "verified_quote"),
                        now
                    )
                )

            # Add entities
            for index, item in enumerate(knowledge.get("entities", []), start=1):
                entity_id = f"{document_id}_ENT{index}"
                connection.execute(
                    """
                    INSERT OR REPLACE INTO entities(
                        id, document_id, chunk_id, name, entity_type,
                        evidence_quote, validation_status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entity_id,
                        document_id,
                        item.get("chunk_id", f"{document_id}_P1_C1"),
                        item.get("name", ""),
                        item.get("entity_type", "entity"),
                        item.get("evidence_quote", ""),
                        item.get("validation_status", "verified_quote"),
                        now
                    )
                )

            # Add relationships
            for index, item in enumerate(knowledge.get("relationships", []), start=1):
                rel_id = f"{document_id}_REL{index}"
                connection.execute(
                    """
                    INSERT OR REPLACE INTO evidence_relations(
                        id, document_id, source_id, source_type, relation,
                        target_id, target_type, evidence_quote, validation_status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rel_id,
                        document_id,
                        item.get("source_id", document_id),
                        item.get("source_type", "document"),
                        item.get("relation", "RELATES_TO"),
                        item.get("target_id", ""),
                        item.get("target_type", "entity"),
                        item.get("evidence_quote", ""),
                        item.get("validation_status", "verified_quote"),
                        now
                    )
                )

    def get_document_knowledge(self, document_id):
        with self._connect() as connection:
            facts = [
                dict(row) for row in connection.execute(
                    "SELECT * FROM facts WHERE document_id = ? ORDER BY id",
                    (document_id,)
                ).fetchall()
            ]
            claims = [
                dict(row) for row in connection.execute(
                    "SELECT * FROM claims WHERE document_id = ? ORDER BY id",
                    (document_id,)
                ).fetchall()
            ]
            entities = [
                dict(row) for row in connection.execute(
                    "SELECT * FROM entities WHERE document_id = ? ORDER BY id",
                    (document_id,)
                ).fetchall()
            ]
            relationships = [
                dict(row) for row in connection.execute(
                    "SELECT * FROM evidence_relations WHERE document_id = ? ORDER BY id",
                    (document_id,)
                ).fetchall()
            ]
        return {
            "facts": facts,
            "claims": claims,
            "entities": entities,
            "relationships": relationships
        }

    def save_verification(self, record):
        now = utc_now()
        det_analysis = record.get("deterministic_analysis")
        det_json = json.dumps(det_analysis, ensure_ascii=False) if det_analysis else "{}"
        with self._connect() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO verifications(
                    id, claim, status, reasoning, supporting_json,
                    contradicting_json, qualifying_json, missing_json,
                    document_ids_json, deterministic_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.get("id") or record.get("verification_id") or f"VER_{utc_now()}",
                    record.get("claim", ""),
                    record.get("status", labels.REQUIRES_HUMAN_REVIEW),
                    record.get("reasoning", ""),
                    json.dumps(record.get("supporting_evidence", []), ensure_ascii=False),
                    json.dumps(record.get("contradicting_evidence", []), ensure_ascii=False),
                    json.dumps(record.get("qualifying_evidence", []), ensure_ascii=False),
                    json.dumps(record.get("missing_information", []), ensure_ascii=False),
                    json.dumps(record.get("document_ids", []), ensure_ascii=False),
                    det_json,
                    now
                )
            )

    def list_verifications(self, limit=50):
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM verifications
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,)
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["supporting_evidence"] = json.loads(item.pop("supporting_json"))
            item["contradicting_evidence"] = json.loads(item.pop("contradicting_json"))
            item["qualifying_evidence"] = json.loads(item.pop("qualifying_json"))
            item["missing_information"] = json.loads(item.pop("missing_json"))
            item["document_ids"] = json.loads(item.pop("document_ids_json"))
            raw_det = item.pop("deterministic_json", None)
            item["deterministic_analysis"] = json.loads(raw_det) if raw_det and raw_det != "{}" else None
            results.append(item)
        return results

    def get_evidence_graph(
        self,
        document_ids=None,
        include_entities=True,
        include_facts=True,
        include_claims=True
    ):
        filters = tuple(document_ids or ())
        with self._connect() as connection:
            documents = connection.execute(
                "SELECT id, filename FROM documents ORDER BY filename"
            ).fetchall()
            evidence = connection.execute(
                """
                SELECT e.id, e.document_id, e.chunk_id, e.quote, e.evidence_type,
                       e.page_number, e.section_heading, d.filename
                FROM evidence e JOIN documents d ON d.id = e.document_id
                ORDER BY e.document_id, e.page_number, e.id
                """
            ).fetchall()
            entities_rows = connection.execute(
                """
                SELECT id, document_id, chunk_id, name, entity_type, evidence_quote
                FROM entities
                ORDER BY id
                """
            ).fetchall() if include_entities else []
            facts_rows = connection.execute(
                """
                SELECT id, document_id, chunk_id, statement, evidence_quote, category
                FROM facts
                ORDER BY id
                """
            ).fetchall() if include_facts else []
            claims_rows = connection.execute(
                """
                SELECT id, document_id, chunk_id, statement, evidence_quote
                FROM claims
                ORDER BY id
                """
            ).fetchall() if include_claims else []
            relations_rows = connection.execute(
                """
                SELECT id, document_id, source_id, source_type, relation,
                       target_id, target_type, evidence_quote, link_id
                FROM evidence_relations
                ORDER BY id
                """
            ).fetchall()

        if filters:
            documents = [row for row in documents if row["id"] in filters]
            evidence = [row for row in evidence if row["document_id"] in filters]
            entities_rows = [row for row in entities_rows if row["document_id"] in filters]
            facts_rows = [row for row in facts_rows if row["document_id"] in filters]
            claims_rows = [row for row in claims_rows if row["document_id"] in filters]
            relations_rows = [row for row in relations_rows if row["document_id"] in filters]

        nodes = [
            {"id": row["id"], "type": "document", "label": row["filename"]}
            for row in documents
        ]
        edges = []

        # Add source passage nodes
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

        # Add entity nodes
        for row in entities_rows:
            nodes.append({
                "id": row["id"],
                "type": "entity",
                "label": f"{row['name']} ({row['entity_type']})",
                "entity_name": row["name"],
                "entity_type": row["entity_type"],
                "document_id": row["document_id"],
                "evidence_quote": row["evidence_quote"]
            })
            edges.append({
                "source": row["chunk_id"],
                "target": row["id"],
                "type": "MENTIONS"
            })

        # Add fact nodes
        for row in facts_rows:
            nodes.append({
                "id": row["id"],
                "type": "fact",
                "label": row["statement"][:120],
                "category": row["category"],
                "document_id": row["document_id"],
                "evidence_quote": row["evidence_quote"]
            })
            edges.append({
                "source": row["chunk_id"],
                "target": row["id"],
                "type": "ASSERTS"
            })

        # Add claim nodes
        for row in claims_rows:
            nodes.append({
                "id": row["id"],
                "type": "claim",
                "label": row["statement"][:120],
                "document_id": row["document_id"],
                "evidence_quote": row["evidence_quote"]
            })
            edges.append({
                "source": row["chunk_id"],
                "target": row["id"],
                "type": "ASSERTS"
            })

        # Add custom evidence relationships
        node_ids = {node["id"] for node in nodes}
        for row in relations_rows:
            edge = {
                "source": row["source_id"],
                "target": row["target_id"],
                "type": row["relation"]
            }
            if row["link_id"]:
                # A document filter can leave out one side of a link.
                if not {row["source_id"], row["target_id"]} <= node_ids:
                    continue
                edge["link_id"] = row["link_id"]
            edges.append(edge)

        return {"nodes": nodes, "edges": edges}

    def delete_document(self, document_id):
        with self._connect() as connection:
            self._clear_document_analysis(connection, document_id)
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
            facts = connection.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
            entities = connection.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
            verifications = connection.execute("SELECT COUNT(*) FROM verifications").fetchone()[0]
        return {
            "documents": documents,
            "chunks": chunks,
            "facts": facts,
            "entities": entities,
            "verifications": verifications
        }
