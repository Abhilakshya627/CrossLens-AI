# CrossLens AI — Data Privacy, Conversation Isolation & Verified Deletion Specification

## 1. Executive Summary & Privacy Principles

CrossLens AI is an enterprise-grade multimodal document intelligence and evidence verification platform built to process highly confidential documents, including insurance policies, financial audits, medical claims, and legal agreements.

Because users entrust CrossLens AI with sensitive organizational records, data privacy, tenant/conversation isolation, and verifiable data destruction are core non-negotiable architectural requirements.

### Core Guarantees

1. **Zero Cross-Conversation Leakage**: All ingested documents, chunks, vector embeddings, extracted entities, facts, and verification results are strictly scoped to their owning conversation (`conversation_id`). Retrieval queries in Conversation $A$ can never access or cite data from Conversation $B$.
2. **Zero Auto-Ingestion on Startup**: The platform never automatically indexes or processes files on application launch or page load. Documents are only ingested upon explicit user action inside a consultation workspace.
3. **Deterministic 9-Stage Deletion Protocol**: When a conversation is deleted, CrossLens AI initiates a centralized multi-layer purge that eradicates original files, extracted images, tabular outputs, normalized text, vector embeddings, graph nodes, and database records across all storage engines, verified by a post-deletion zero-orphan check.
4. **Audit Receipt Generation**: Every deletion operation yields a structured audit receipt verifying the exact scope of destroyed assets.

---

## 2. Conversation-Scoped Hierarchy

CrossLens AI organizes all persisted assets strictly under a single root entity: `Conversation`.

```mermaid
graph TD
    Conv["Conversation (id, title, status, timestamps)"]
    Docs["Documents (id, conversation_id, filename)"]
    RawFiles["Original Files (uploads/{id}.*)"]
    ProcFiles["Processed Artifacts (processed/{id}/)"]
    Chunks["Chunks (id, document_id, text, metadata)"]
    FTS["FTS5 Full-Text Index (chunk_search)"]
    Embeddings["Vector Embeddings (vector_store)"]
    Knowledge["Knowledge Entities & Facts (facts, claims, entities)"]
    Verif["Verification Outcomes (verifications)"]
    Messages["Conversation Thread (messages)"]

    Conv --> Docs
    Conv --> Messages
    Docs --> RawFiles
    Docs --> ProcFiles
    Docs --> Chunks
    Chunks --> FTS
    Chunks --> Embeddings
    Docs --> Knowledge
    Knowledge --> Verif
```

### Relational Schema & Cascade Integrity

In `crosslens/storage.py`, SQLite foreign keys are explicitly enforced (`PRAGMA foreign_keys = ON;`):

```sql
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT,
    status TEXT NOT NULL DEFAULT 'ACTIVE',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    conversation_id TEXT REFERENCES conversations(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL,
    page_count INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    error TEXT
);
```

All dependent child tables (`chunks`, `messages`, `facts`, `claims`, `entities`, `evidence_relations`) reference their respective parents with `ON DELETE CASCADE`.

---

## 3. Cross-Conversation Retrieval Isolation

Cross-conversation information leakage is strictly prevented at the query engine level:

1. **Scoped Search (`Store.search`)**:
   When `conversation_id` is supplied to `search()` or `retrieve()`:
   - The system retrieves only documents matching `documents.conversation_id = :conv_id`.
   - If no documents belong to the conversation, the search terminates immediately returning `([], "none")` without querying global chunks.
   - Any explicit `document_ids` passed by the client are validated against the conversation's authorized document set. Any unauthorized document ID results in an immediate `ValueError` and access denial.
2. **Empty Conversation Guard**:
   Querying a conversation with no attached documents yields an informative status:
   `status = "INSUFFICIENT EVIDENCE"` with the guidance:
   *"No documents have been attached to this conversation yet. Please attach or upload documents (PDF, CSV, TXT, or images) to begin analysis."*

---

## 4. The 9-Stage Deletion Protocol

The centralized deletion controller (`crosslens.privacy.ConversationDeletionService`) executes an atomic, sequential 9-stage deletion protocol:

| Stage | Operation | Purpose | Verification Mechanism |
| :--- | :--- | :--- | :--- |
| **Stage 1** | **State Transition** | Marks `conversations.status = 'DELETING'` | Prevents race conditions and stops new queries. |
| **Stage 2** | **Lock Operations** | Invalidate active sessions | Rejects concurrent user actions on target conversation. |
| **Stage 3** | **Job Invalidation** | Cancel in-flight background jobs | Cancels queued or running ingestion tasks via `JobManager.cancel()`. |
| **Stage 4** | **Vector Store Purge** | Delete embeddings | Deletes vectors from ChromaDB / SQLite vector repository by `document_id`. |
| **Stage 5** | **Graph Store Purge** | Delete graph subgraphs | Eradicates nodes and edges from Neo4j / SQLite graph store. |
| **Stage 6** | **Filesystem Cleanup** | Physical disk deletion | Unlinks `uploads/{id}.*`, `processed/{id}/`, and `work/{id}/`. |
| **Stage 7** | **Database Cascade** | Cascade record deletion | Executes `DELETE FROM chunk_search` (FTS5) and `DELETE FROM conversations`. |
| **Stage 8** | **Zero-Orphan Verification** | Multi-layer verification | Asserts 0 remaining database rows, 0 files on disk, and 0 FTS entries. |
| **Stage 9** | **Audit Receipt** | Generate signed receipt | Returns structured receipt detailing deleted records and timestamp. |

### Zero-Orphan Verification Guarantee

Stage 8 verifies that:
1. `store.conversation_exists(conversation_id) == False`
2. `store.list_documents(conversation_id) == []`
3. Physical directory `processed_dir / document_id` does NOT exist.
4. Physical directory `work_dir / document_id` does NOT exist.
5. FTS full-text index returns 0 matching passages for any document in the conversation.

If any check fails, a `DeletionVerificationError` is raised, alerting system administrators.

---

## 5. Audit Receipt Specification

Upon successful completion of the 9-stage deletion protocol, the platform emits a verifiable audit receipt:

```json
{
  "deleted": true,
  "receipt": {
    "conversation_id": "2ac53a1ad4c54938bf71e763107bdf84",
    "status": "DELETED",
    "deleted_documents": 2,
    "files_removed": 14,
    "cancelled_jobs": 0,
    "verified": true,
    "timestamp": "2026-11-22T19:24:00Z"
  }
}
```

---

## 6. API Reference for Privacy & Lifecycle

### Create Conversation
`POST /api/conversations`
- **Request**: `{"title": "Q3 Financial Audit"}` (optional)
- **Response**: `201 Created`
  ```json
  {
    "conversation": {
      "id": "c1f8a...",
      "title": "Q3 Financial Audit",
      "status": "ACTIVE",
      "created_at": "2026-11-22T19:20:00Z",
      "document_count": 0
    }
  }
  ```

### Rename Conversation
`PATCH /api/conversations/{id}`
- **Request**: `{"title": "Revised Audit Consultation"}`
- **Response**: `200 OK`

### Upload Document Scoped to Conversation
`POST /api/conversations/{id}/documents`
- **Header**: `Content-Type: multipart/form-data`
- **Body**: Document binary (PDF, CSV, TXT, Image)
- **Response**: `201 Created` (sync) or `202 Accepted` (async background job)

### Permanently Delete Conversation
`DELETE /api/conversations/{id}`
- **Response**: `200 OK` with 9-stage deletion audit receipt.
