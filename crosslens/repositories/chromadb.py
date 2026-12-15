"""
ChromaDB Vector Repository Adapter for CrossLens AI.

Implements dedicated semantic vector storage using ChromaDB:
- Shared chunk identifiers matching PostgreSQL/SQLite
- Metadata-filtered retrieval across document subsets
- Cosine distance ranking for semantic chunk search

STATUS: NOT WIRED IN. Nothing in the application imports or instantiates this
adapter, no test exercises it, and it has never been run against a live ChromaDB
server. It is a design sketch for a future migration (see docs/ARCHITECTURE.md).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple


LOGGER = logging.getLogger(__name__)


class ChromaVectorStore:
    """
    Adapter for ChromaDB vector operations.
    Maintains a persistent collection 'crosslens_chunks' with shared identifiers.
    """

    COLLECTION_NAME = "crosslens_chunks"

    def __init__(self, persist_directory: Optional[str] = None, host: Optional[str] = None, port: int = 8000):
        self.persist_directory = persist_directory
        self.host = host
        self.port = port
        self._client = None
        self._collection = None
        self._init_client()

    def _init_client(self):
        try:
            import chromadb
            if self.host:
                self._client = chromadb.HttpClient(host=self.host, port=self.port)
            elif self.persist_directory:
                self._client = chromadb.PersistentClient(path=self.persist_directory)
            else:
                self._client = chromadb.Client()

            self._collection = self._client.get_or_create_collection(
                name=self.COLLECTION_NAME,
                metadata={"hnsw:space": "cosine"}
            )
            LOGGER.info("ChromaDB vector store connected successfully.")
        except ImportError:
            LOGGER.info("chromadb package not installed. ChromaVectorStore running in declarative adapter mode.")
        except Exception as exc:
            LOGGER.warning("Could not initialize ChromaDB client: %s", exc)

    def is_available(self) -> bool:
        return self._collection is not None

    def add_chunks(
        self,
        document_id: str,
        chunks: List[Dict[str, Any]],
        embeddings: Dict[str, List[float]]
    ) -> None:
        if not self.is_available() or not chunks:
            return

        ids = []
        vectors = []
        documents = []
        metadatas = []

        for chunk in chunks:
            chunk_id = chunk["chunk_id"]
            if chunk_id in embeddings:
                ids.append(chunk_id)
                vectors.append(embeddings[chunk_id])
                documents.append(chunk.get("text", ""))
                metadatas.append({
                    "document_id": document_id,
                    "filename": chunk.get("filename", ""),
                    "page_start": chunk.get("page_start", 1),
                    "page_end": chunk.get("page_end", 1),
                    "section_heading": chunk.get("metadata", {}).get("section_heading") or ""
                })

        if ids:
            self._collection.upsert(
                ids=ids,
                embeddings=vectors,
                documents=documents,
                metadatas=metadatas
            )

    def search(
        self,
        query_embedding: List[float],
        *,
        document_ids: Optional[List[str]] = None,
        limit: int = 8
    ) -> List[Dict[str, Any]]:
        if not self.is_available():
            return []

        where_filter = None
        if document_ids:
            if len(document_ids) == 1:
                where_filter = {"document_id": document_ids[0]}
            else:
                where_filter = {"document_id": {"$in": document_ids}}

        results = self._collection.query(
            query_embeddings=[query_embedding],
            n_results=limit,
            where=where_filter,
            include=["documents", "metadatas", "distances"]
        )

        output = []
        if results and results.get("ids"):
            ids = results["ids"][0]
            docs = results["documents"][0]
            metas = results["metadatas"][0]
            dists = results["distances"][0] if results.get("distances") else [0.0] * len(ids)

            for cid, doc_text, meta, dist in zip(ids, docs, metas, dists):
                score = 1.0 - dist  # Cosine similarity
                output.append({
                    "id": cid,
                    "chunk_id": cid,
                    "document_id": meta.get("document_id"),
                    "filename": meta.get("filename"),
                    "page_start": meta.get("page_start"),
                    "page_end": meta.get("page_end"),
                    "text": doc_text,
                    "metadata": {"section_heading": meta.get("section_heading")},
                    "score": score
                })

        return output

    def delete_document(self, document_id: str) -> None:
        if not self.is_available():
            return
        try:
            self._collection.delete(where={"document_id": document_id})
        except Exception as exc:
            LOGGER.warning("ChromaDB chunk deletion failed for doc %s: %s", document_id, exc)
