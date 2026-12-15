"""
CrossLens AI Repositories Package.

STATUS: only `interfaces` is used by the application (crosslens.storage). The
Postgres/Chroma/Neo4j adapters are unwired, untested design sketches.

Exports target enterprise storage interfaces and adapters:
- Interfaces: DocumentRepository, VectorRepository, KnowledgeGraphRepository,
  VerificationRepository, ConversationRepository
- Adapters:
  - PostgresStore (PostgreSQL structured application storage)
  - ChromaVectorStore (ChromaDB vector search engine)
  - Neo4jGraphStore (Neo4j property graph network)
"""

from .chromadb import ChromaVectorStore
from .interfaces import (
    ConversationRepository,
    DocumentRepository,
    KnowledgeGraphRepository,
    VectorRepository,
    VerificationRepository,
)
from .neo4j import Neo4jGraphStore
from .postgres import PostgresStore


__all__ = [
    "DocumentRepository",
    "VectorRepository",
    "KnowledgeGraphRepository",
    "VerificationRepository",
    "ConversationRepository",
    "PostgresStore",
    "ChromaVectorStore",
    "Neo4jGraphStore",
]
