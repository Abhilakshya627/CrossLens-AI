"""
PostgreSQL Enterprise Repository Adapter for CrossLens AI.

Implements structured application storage on PostgreSQL with:
- ACID transactional integrity and connection pooling
- Native JSONB support for document metadata and verification findings
- Full foreign key constraints with cascading deletes
- Shared UUID identity mapped across ChromaDB and Neo4j

STATUS: NOT WIRED IN. Nothing in the application imports or instantiates this
adapter, no test exercises it, and it has never been run against a live PostgreSQL
server. It is a design sketch for a future migration (see docs/ARCHITECTURE.md).
"""

from __future__ import annotations

import datetime
import json
import logging
from typing import Any, Dict, List, Optional, Tuple


LOGGER = logging.getLogger(__name__)

POSTGRES_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS documents (
    id VARCHAR(64) PRIMARY KEY,
    filename TEXT NOT NULL,
    status VARCHAR(32) NOT NULL,
    page_count INTEGER,
    error TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);

CREATE TABLE IF NOT EXISTS chunks (
    id VARCHAR(64) PRIMARY KEY,
    document_id VARCHAR(64) NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    page_start INTEGER NOT NULL,
    page_end INTEGER NOT NULL,
    text TEXT NOT NULL,
    embedding_json JSONB,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_document_id ON chunks(document_id);

CREATE TABLE IF NOT EXISTS evidence (
    id VARCHAR(64) PRIMARY KEY,
    document_id VARCHAR(64) NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id VARCHAR(64) NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    evidence_type VARCHAR(32) NOT NULL,
    page_number INTEGER NOT NULL,
    section_heading TEXT,
    quote TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_evidence_document_id ON evidence(document_id);

CREATE TABLE IF NOT EXISTS facts (
    id VARCHAR(64) PRIMARY KEY,
    document_id VARCHAR(64) NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id VARCHAR(64) NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    statement TEXT NOT NULL,
    evidence_quote TEXT NOT NULL,
    category VARCHAR(64),
    validation_status VARCHAR(32) NOT NULL DEFAULT 'verified_quote',
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_facts_document_id ON facts(document_id);

CREATE TABLE IF NOT EXISTS claims (
    id VARCHAR(64) PRIMARY KEY,
    document_id VARCHAR(64) NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id VARCHAR(64) NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    statement TEXT NOT NULL,
    evidence_quote TEXT NOT NULL,
    validation_status VARCHAR(32) NOT NULL DEFAULT 'verified_quote',
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_claims_document_id ON claims(document_id);

CREATE TABLE IF NOT EXISTS entities (
    id VARCHAR(64) PRIMARY KEY,
    document_id VARCHAR(64) NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id VARCHAR(64) NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    entity_type VARCHAR(64) NOT NULL,
    evidence_quote TEXT NOT NULL,
    validation_status VARCHAR(32) NOT NULL DEFAULT 'verified_quote',
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_entities_document_id ON entities(document_id);

CREATE TABLE IF NOT EXISTS evidence_relations (
    id VARCHAR(64) PRIMARY KEY,
    document_id VARCHAR(64) NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    source_id VARCHAR(64) NOT NULL,
    source_type VARCHAR(64) NOT NULL,
    relation VARCHAR(64) NOT NULL,
    target_id VARCHAR(64) NOT NULL,
    target_type VARCHAR(64) NOT NULL,
    evidence_quote TEXT,
    validation_status VARCHAR(32) NOT NULL DEFAULT 'verified_quote',
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_evidence_relations_doc ON evidence_relations(document_id);

CREATE TABLE IF NOT EXISTS verifications (
    id VARCHAR(64) PRIMARY KEY,
    claim TEXT NOT NULL,
    status VARCHAR(32) NOT NULL,
    reasoning TEXT NOT NULL,
    supporting_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    contradicting_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    qualifying_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    missing_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    document_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    deterministic_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_verifications_created ON verifications(created_at DESC);

CREATE TABLE IF NOT EXISTS conversations (
    id VARCHAR(64) PRIMARY KEY,
    title TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id VARCHAR(64) PRIMARY KEY,
    conversation_id VARCHAR(64) NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role VARCHAR(32) NOT NULL,
    content TEXT NOT NULL,
    citations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, created_at);
"""


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


class PostgresStore:
    """
    PostgreSQL Storage implementation. Connects when DATABASE_URL is configured
    and psycopg or psycopg2 is available.
    """

    def __init__(self, dsn: str):
        self.dsn = dsn
        self._pool = None
        self._init_connection()

    def _init_connection(self):
        try:
            import psycopg2
            from psycopg2 import pool
            self._pool = pool.SimpleConnectionPool(1, 20, self.dsn)
            self._init_schema()
        except ImportError:
            LOGGER.warning("psycopg2 not installed; PostgresStore is in declarative mode.")

    def _init_schema(self):
        if not self._pool:
            return
        conn = self._pool.getconn()
        try:
            with conn.cursor() as cur:
                cur.execute(POSTGRES_SCHEMA_SQL)
            conn.commit()
        finally:
            self._pool.putconn(conn)

    def is_available(self) -> bool:
        return self._pool is not None

    def execute_ddl(self) -> str:
        """Returns the PostgreSQL DDL schema for migration tooling."""
        return POSTGRES_SCHEMA_SQL
