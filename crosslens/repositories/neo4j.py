"""
Neo4j Knowledge Graph Repository Adapter for CrossLens AI.

Maps multimodal documents, chunks, facts, claims, entities, and verifications
into a structured property graph with explicit provenance and relationship edges:
- Nodes: (:Document), (:Chunk), (:Fact), (:Claim), (:Entity), (:Verification)
- Edges: [:CONTAINS], [:ASSERTS], [:MENTIONS], [:SUPPORTS], [:CONTRADICTS], [:QUALIFIES]

STATUS: NOT WIRED IN. Nothing in the application imports or instantiates this
adapter, no test exercises it, and it has never been run against a live Neo4j
server. It is a design sketch for a future migration (see docs/ARCHITECTURE.md).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional


LOGGER = logging.getLogger(__name__)


class Neo4jGraphStore:
    """
    Adapter for Neo4j Knowledge Graph operations using official Cypher driver.
    """

    def __init__(self, uri: str = "bolt://localhost:7687", auth: Optional[tuple] = None):
        self.uri = uri
        self.auth = auth
        self._driver = None
        self._init_driver()

    def _init_driver(self):
        try:
            from neo4j import GraphDatabase
            self._driver = GraphDatabase.driver(self.uri, auth=self.auth)
            # Verify connectivity
            self._driver.verify_connectivity()
            self._create_constraints()
            LOGGER.info("Connected to Neo4j database at %s", self.uri)
        except ImportError:
            LOGGER.info("neo4j driver not installed. Neo4jGraphStore running in declarative adapter mode.")
        except Exception as exc:
            LOGGER.warning("Could not connect to Neo4j instance at %s: %s", self.uri, exc)

    def is_available(self) -> bool:
        return self._driver is not None

    def _create_constraints(self):
        constraints = [
            "CREATE CONSTRAINT IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (c:Chunk) REQUIRE c.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (f:Fact) REQUIRE f.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (cl:Claim) REQUIRE cl.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (e:Entity) REQUIRE e.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (v:Verification) REQUIRE v.id IS UNIQUE",
        ]
        with self._driver.session() as session:
            for cypher in constraints:
                try:
                    session.run(cypher)
                except Exception as exc:
                    LOGGER.debug("Neo4j constraint creation info: %s", exc)

    def add_document(self, document_id: str, filename: str, status: str = "ready"):
        if not self.is_available():
            return
        query = """
        MERGE (d:Document {id: $id})
        SET d.filename = $filename, d.status = $status
        """
        with self._driver.session() as session:
            session.run(query, id=document_id, filename=filename, status=status)

    def add_chunks(self, document_id: str, chunks: List[Dict[str, Any]]):
        if not self.is_available() or not chunks:
            return
        query = """
        UNWIND $chunks AS chunk
        MERGE (c:Chunk {id: chunk.chunk_id})
        SET c.document_id = $doc_id,
            c.page_start = chunk.page_start,
            c.page_end = chunk.page_end,
            c.text = chunk.text,
            c.section_heading = chunk.section_heading
        WITH c
        MATCH (d:Document {id: $doc_id})
        MERGE (d)-[:CONTAINS]->(c)
        """
        formatted = [
            {
                "chunk_id": ch["chunk_id"],
                "page_start": ch.get("page_start", 1),
                "page_end": ch.get("page_end", 1),
                "text": ch.get("text", "")[:300],
                "section_heading": ch.get("metadata", {}).get("section_heading") or ""
            }
            for ch in chunks
        ]
        with self._driver.session() as session:
            session.run(query, doc_id=document_id, chunks=formatted)

    def add_knowledge(self, document_id: str, knowledge: Dict[str, Any]):
        if not self.is_available():
            return
        with self._driver.session() as session:
            # Upsert Facts
            facts = knowledge.get("facts", [])
            if facts:
                session.run(
                    """
                    UNWIND $facts AS f
                    MERGE (fact:Fact {id: f.id})
                    SET fact.statement = f.statement,
                        fact.category = f.category,
                        fact.evidence_quote = f.evidence_quote,
                        fact.document_id = $doc_id
                    WITH fact, f
                    MATCH (c:Chunk {id: f.chunk_id})
                    MERGE (c)-[:ASSERTS]->(fact)
                    """,
                    doc_id=document_id,
                    facts=facts
                )

            # Upsert Claims
            claims = knowledge.get("claims", [])
            if claims:
                session.run(
                    """
                    UNWIND $claims AS cl
                    MERGE (claim:Claim {id: cl.id})
                    SET claim.statement = cl.statement,
                        claim.evidence_quote = cl.evidence_quote,
                        claim.document_id = $doc_id
                    WITH claim, cl
                    MATCH (c:Chunk {id: cl.chunk_id})
                    MERGE (c)-[:ASSERTS]->(claim)
                    """,
                    doc_id=document_id,
                    claims=claims
                )

            # Upsert Entities
            entities = knowledge.get("entities", [])
            if entities:
                session.run(
                    """
                    UNWIND $entities AS ent
                    MERGE (e:Entity {id: ent.id})
                    SET e.name = ent.name,
                        e.entity_type = ent.entity_type,
                        e.evidence_quote = ent.evidence_quote,
                        e.document_id = $doc_id
                    WITH e, ent
                    MATCH (c:Chunk {id: ent.chunk_id})
                    MERGE (c)-[:MENTIONS]->(e)
                    """,
                    doc_id=document_id,
                    entities=entities
                )

    def get_evidence_subgraph(self, document_ids: Optional[List[str]] = None) -> Dict[str, Any]:
        if not self.is_available():
            return {"nodes": [], "edges": []}

        query = """
        MATCH (d:Document)
        WHERE $doc_ids IS NULL OR d.id IN $doc_ids
        OPTIONAL MATCH (d)-[r1:CONTAINS]->(c:Chunk)
        OPTIONAL MATCH (c)-[r2:ASSERTS|MENTIONS]->(target)
        RETURN d, r1, c, r2, target
        LIMIT 250
        """
        with self._driver.session() as session:
            result = session.run(query, doc_ids=document_ids)
            nodes = {}
            edges = []
            for record in result:
                d = record.get("d")
                if d and d["id"] not in nodes:
                    nodes[d["id"]] = {"id": d["id"], "type": "document", "label": d.get("filename", d["id"])}
                c = record.get("c")
                if c and c["id"] not in nodes:
                    nodes[c["id"]] = {"id": c["id"], "type": "source_passage", "label": c.get("text", "")[:80]}
                    edges.append({"source": d["id"], "target": c["id"], "type": "CONTAINS"})
                target = record.get("target")
                r2 = record.get("r2")
                if target and target["id"] not in nodes:
                    lbl = list(target.labels)[0].lower() if target.labels else "entity"
                    nodes[target["id"]] = {
                        "id": target["id"],
                        "type": lbl,
                        "label": target.get("statement") or target.get("name") or target["id"]
                    }
                if c and target and r2:
                    edges.append({"source": c["id"], "target": target["id"], "type": r2.type})

            return {"nodes": list(nodes.values()), "edges": edges}

    def close(self):
        if self._driver:
            self._driver.close()
