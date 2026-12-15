"""
Abstract Repository Interfaces for CrossLens AI.

Enforces a consistent multi-database identity and contracts across:
- PostgreSQL (relational application data and metadata)
- ChromaDB (semantic vector storage and retrieval)
- Neo4j (graph knowledge network and evidence provenance)
- SQLite (local zero-dependency development and testing)

STATUS: ACTIVE. crosslens.storage.Store imports these protocols and implements
them. Only the SQLite implementation exists in use; the PostgreSQL/ChromaDB/Neo4j
adapters in this package are unused (see their module docstrings).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Protocol, Tuple, runtime_checkable


@runtime_checkable
class DocumentRepository(Protocol):
    """Lifecycle and metadata management for ingested documents."""

    def create_document(
        self,
        document_id: str,
        filename: str,
        conversation_id: Optional[str] = None
    ) -> None:
        ...

    def update_document(
        self,
        document_id: str,
        *,
        status: Optional[str] = None,
        page_count: Optional[int] = None,
        metadata: Optional[Dict[str, Any]] = None,
        error: Optional[str] = None
    ) -> None:
        ...

    def get_document(self, document_id: str) -> Optional[Dict[str, Any]]:
        ...

    def list_documents(self, conversation_id: Optional[str] = None) -> List[Dict[str, Any]]:
        ...

    def delete_document(self, document_id: str) -> bool:
        ...


@runtime_checkable
class VectorRepository(Protocol):
    """Semantic vector storage and hybrid/semantic retrieval."""

    def add_chunks(
        self,
        document_id: str,
        chunks: List[Dict[str, Any]],
        embeddings: Dict[str, List[float]]
    ) -> None:
        ...

    def search(
        self,
        query: str,
        *,
        conversation_id: Optional[str] = None,
        document_ids: Optional[List[str]] = None,
        query_embedding: Optional[List[float]] = None,
        limit: int = 8
    ) -> Tuple[List[Dict[str, Any]], str]:
        ...


@runtime_checkable
class KnowledgeGraphRepository(Protocol):
    """Structured facts, claims, entities, and evidence graph traversal."""

    def add_extracted_knowledge(
        self,
        document_id: str,
        knowledge: Dict[str, Any]
    ) -> None:
        ...

    def get_document_knowledge(self, document_id: str) -> Dict[str, Any]:
        ...

    def get_evidence_graph(
        self,
        document_ids: Optional[List[str]] = None,
        include_entities: bool = True,
        include_facts: bool = True,
        include_claims: bool = True
    ) -> Dict[str, Any]:
        ...


@runtime_checkable
class VerificationRepository(Protocol):
    """Audit records and deterministic findings for verified claims."""

    def save_verification(self, record: Dict[str, Any]) -> None:
        ...

    def list_verifications(self, limit: int = 50) -> List[Dict[str, Any]]:
        ...


@runtime_checkable
class ConversationRepository(Protocol):
    """Multi-turn conversation sessions and message history."""

    def create_conversation(
        self,
        conversation_id: str,
        title: Optional[str] = None
    ) -> None:
        ...

    def conversation_exists(self, conversation_id: str) -> bool:
        ...

    def rename_conversation(self, conversation_id: str, title: str) -> bool:
        ...

    def get_conversation(self, conversation_id: str) -> Optional[Dict[str, Any]]:
        ...

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        citations: Optional[List[Dict[str, Any]]] = None
    ) -> None:
        ...

    def get_messages(
        self,
        conversation_id: str,
        limit: int = 50
    ) -> List[Dict[str, Any]]:
        ...

    def list_conversations(self, limit: int = 50) -> List[Dict[str, Any]]:
        ...

    def delete_conversation(self, conversation_id: str) -> bool:
        ...
