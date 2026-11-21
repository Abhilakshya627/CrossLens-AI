import json
import logging
import re
import shutil
import uuid
from pathlib import Path

from document_builder import process_pdf
from models.llm_client import OllamaClient
from processing.chunker import chunk_document

from .config import Settings
from .storage import Store


LOGGER = logging.getLogger(__name__)
OUTCOMES = {
    "VERIFIED",
    "PARTIALLY VERIFIED",
    "CONTRADICTED",
    "INSUFFICIENT EVIDENCE",
    "REQUIRES HUMAN REVIEW"
}


class PayloadTooLargeError(ValueError):
    """Raised when an incoming upload exceeds the configured request limit."""


class CrossLensService:
    def __init__(self, settings=None, *, store=None, llm_client=None):
        self.settings = settings or Settings.from_environment()
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings.processed_dir.mkdir(parents=True, exist_ok=True)
        self.upload_dir = self.settings.data_dir / "uploads"
        self.work_dir = self.settings.data_dir / "work"
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.store = store or Store(self.settings.database_path)
        self.llm = llm_client or OllamaClient(
            model=self.settings.llm_model,
            base_url=self.settings.ollama_url,
            embedding_model=self.settings.embedding_model
        )

    def ingest_pdf(self, filename, content):
        if not filename or Path(filename).suffix.casefold() != ".pdf":
            raise ValueError("Only PDF documents can be uploaded.")
        if not content:
            raise ValueError("The uploaded PDF is empty.")
        if not content.startswith(b"%PDF-"):
            raise ValueError("The uploaded file does not have a valid PDF signature.")
        if len(content) > self.settings.max_upload_bytes:
            raise PayloadTooLargeError(
                "The uploaded PDF exceeds the configured size limit."
            )

        document_id = uuid.uuid4().hex
        safe_filename = Path(filename).name
        upload_path = self.upload_dir / f"{document_id}.pdf"
        work_path = self.work_dir / document_id
        upload_path.write_bytes(content)
        self.store.create_document(document_id, safe_filename)

        try:
            process_pdf(
                upload_path,
                output_root=self.settings.processed_dir,
                work_root=work_path,
                document_id=document_id,
                display_name=safe_filename
            )
            document_dir = self.settings.processed_dir / document_id
            normalized_path = document_dir / "normalized_document.json"
            chunks_data = chunk_document(normalized_path)
            chunks = chunks_data.get("chunks", [])
            embedding_error = None
            embeddings = {}
            if chunks:
                try:
                    vectors = self.llm.embed([chunk["text"] for chunk in chunks])
                    embeddings = {
                        chunk["chunk_id"]: vector
                        for chunk, vector in zip(chunks, vectors)
                    }
                except RuntimeError as error:
                    embedding_error = str(error)
                    LOGGER.warning(
                        "Embedding generation unavailable for document %s: %s",
                        document_id,
                        error
                    )

            self.store.add_chunks(document_id, chunks, embeddings)
            document = json.loads(normalized_path.read_text(encoding="utf-8"))
            self.store.update_document(
                document_id,
                status="ready",
                page_count=len(document.get("pages", [])),
                metadata={
                    **document.get("metadata", {}),
                    "embedding_status": (
                        "ready" if len(embeddings) == len(chunks) and chunks
                        else "unavailable"
                    ),
                    "embedding_error": embedding_error,
                    "chunk_count": len(chunks)
                }
            )
        except Exception as error:
            LOGGER.exception("Document processing failed for %s", document_id)
            self.store.update_document(
                document_id,
                status="failed",
                error=str(error)
            )
            raise

        return self.store.get_document(document_id)

    def list_documents(self):
        return self.store.list_documents()

    def get_document(self, document_id):
        document = self.store.get_document(document_id)
        if document is None:
            return None
        document_dir = self.settings.processed_dir / document_id
        normalized_path = document_dir / "normalized_document.json"
        if normalized_path.is_file():
            processed = json.loads(normalized_path.read_text(encoding="utf-8"))
            document["pages"] = [
                {
                    "page_number": page.get("page_number"),
                    "text": page.get("normalized_text") or page.get("text", ""),
                    "tables": page.get("tables", []),
                    "images": page.get("images", [])
                }
                for page in processed.get("pages", [])
            ]
        else:
            document["pages"] = []
        return document

    def get_pdf_path(self, document_id):
        document = self.store.get_document(document_id)
        if document is None:
            return None
        path = (self.upload_dir / f"{document_id}.pdf").resolve()
        if path.parent != self.upload_dir.resolve() or not path.is_file():
            raise FileNotFoundError("The original PDF is unavailable.")
        return path

    def delete_document(self, document_id):
        if not self.store.delete_document(document_id):
            return False
        self._remove_managed(self.upload_dir / f"{document_id}.pdf", self.upload_dir)
        self._remove_managed(
            self.settings.processed_dir / document_id,
            self.settings.processed_dir
        )
        self._remove_managed(self.work_dir / document_id, self.work_dir)
        return True

    @staticmethod
    def _remove_managed(path, root):
        resolved_root = Path(root).resolve()
        resolved_path = Path(path).resolve()
        if resolved_path.parent != resolved_root and resolved_root not in resolved_path.parents:
            raise ValueError("Refusing to remove a path outside the managed data directory.")
        if resolved_path.is_dir():
            shutil.rmtree(resolved_path)
        elif resolved_path.is_file():
            resolved_path.unlink()

    def retrieve(self, query, *, document_ids=None, limit=8):
        query = self._validate_query(query)
        if document_ids:
            known = {document["id"] for document in self.store.list_documents()}
            unknown = sorted(set(document_ids) - known)
            if unknown:
                raise ValueError(f"Unknown document id(s): {', '.join(unknown)}")
        query_embedding = None
        embedding_warning = None
        try:
            query_embedding = self.llm.embed([query])[0]
        except RuntimeError as error:
            embedding_warning = str(error)
            LOGGER.warning("Semantic retrieval unavailable: %s", error)
        results, mode = self.store.search(
            query,
            document_ids=document_ids,
            query_embedding=query_embedding,
            limit=limit
        )
        return results, {
            "mode": mode,
            "embedding_warning": embedding_warning
        }

    @staticmethod
    def _citation(chunk):
        return {
            "evidence_id": chunk["id"],
            "document_id": chunk["document_id"],
            "filename": chunk["filename"],
            "page_number": chunk["page_start"],
            "section_heading": chunk["metadata"].get("section_heading"),
            "quote": chunk["text"]
        }

    def chat(self, query, *, document_ids=None, conversation_id=None):
        query = self._validate_query(query)
        if conversation_id is None:
            conversation_id = uuid.uuid4().hex
            self.store.create_conversation(conversation_id)
        elif not self.store.conversation_exists(conversation_id):
            raise KeyError(f"Unknown conversation: {conversation_id}")

        history = [
            {"role": item["role"], "content": item["content"]}
            for item in self.store.get_messages(conversation_id, limit=8)
            if item["role"] in ("user", "assistant")
        ]
        self.store.add_message(conversation_id, "user", query)
        retrieved, retrieval = self.retrieve(query, document_ids=document_ids)
        if not retrieved:
            result = {
                "conversation_id": conversation_id,
                "answer": "I could not find relevant supporting passages in the selected documents.",
                "status": "INSUFFICIENT EVIDENCE",
                "citations": [],
                "retrieval": retrieval
            }
        else:
            context, valid_ids = self._format_context(retrieved)
            prompt = (
                "Question:\n" + query + "\n\n"
                "Source passages (the bracketed IDs are the only valid citations):\n"
                + context
                + "\nReturn JSON with keys answer, status, citation_ids. "
                  "Status must be ANSWERED or INSUFFICIENT EVIDENCE. "
                  "Cite only passages that directly support the answer. "
                  "If the passages do not answer the question, state that explicitly."
            )
            response = self.llm.generate_json(
                "Answer only from provided source passages. Never invent facts or citations. "
                "Distinguish source facts from uncertainty. Return JSON only.",
                prompt,
                messages=[
                    {"role": "system", "content": (
                        "Answer only from provided source passages. Never invent facts "
                        "or citations. Distinguish source facts from uncertainty. "
                        "Return JSON only."
                    )},
                    *history,
                    {"role": "user", "content": prompt}
                ]
            )
            result = self._validate_chat_response(
                response,
                valid_ids,
                retrieved,
                conversation_id,
                retrieval
            )

        self.store.add_message(
            conversation_id,
            "assistant",
            result["answer"],
            result["citations"]
        )
        return result

    def verify(self, claim, *, document_ids=None):
        claim = self._validate_query(claim)
        retrieved, retrieval = self.retrieve(claim, document_ids=document_ids)
        if not retrieved:
            return {
                "claim": claim,
                "status": "INSUFFICIENT EVIDENCE",
                "reasoning": "No relevant source passages were found in the selected documents.",
                "supporting_evidence": [],
                "contradicting_evidence": [],
                "qualifying_evidence": [],
                "retrieval": retrieval
            }

        context, valid_ids = self._format_context(retrieved)
        prompt = (
            f"Claim to investigate:\n{claim}\n\n"
            f"Source passages:\n{context}\n\n"
            "Assess only what these passages establish. Return JSON with keys: "
            "status, reasoning, supporting_evidence_ids, contradicting_evidence_ids, "
            "qualifying_evidence_ids, missing_information. Use exactly one status from "
            f"{sorted(OUTCOMES)}. Do not treat absence of a statement as contradiction. "
            "If evidence is ambiguous, incomplete, or does not directly settle the claim, "
            "use REQUIRES HUMAN REVIEW or INSUFFICIENT EVIDENCE. Cite only supplied IDs."
        )
        response = self.llm.generate_json(
            "You are an evidence analyst. Do not infer beyond the source text. "
            "Do not rely on confidence scores. Return JSON only.",
            prompt
        )
        result = self._validate_verification(
            response,
            valid_ids,
            retrieved,
            claim,
            retrieval
        )
        direct_support = self._direct_sentence_matches(claim, retrieved)
        if (
            direct_support
            and not result["contradicting_evidence"]
            and not result["qualifying_evidence"]
        ):
            citations_by_id = {
                chunk["id"]: self._citation(chunk)
                for chunk in retrieved
            }
            existing_ids = {
                item["evidence_id"]
                for item in result["supporting_evidence"]
            }
            result["supporting_evidence"].extend(
                citations_by_id[evidence_id]
                for evidence_id in direct_support
                if evidence_id not in existing_ids
            )
            result["status"] = "VERIFIED"
            result["reasoning"] = (
                "The complete claim appears as a sentence in the cited source. "
                "This confirms that the document states it; it does not independently "
                "establish the claim beyond the available documents."
            )
            result["missing_information"] = []
        return result

    def _format_context(self, chunks):
        lines = []
        valid_ids = set()
        for index, chunk in enumerate(chunks, start=1):
            evidence_id = chunk["id"]
            valid_ids.add(evidence_id)
            lines.append(
                f"[{evidence_id}] {chunk['filename']} — page {chunk['page_start']}\n"
                f"{chunk['text']}"
            )
        return "\n\n".join(lines), valid_ids

    def _validate_chat_response(
        self,
        response,
        valid_ids,
        retrieved,
        conversation_id,
        retrieval
    ):
        answer = response.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            raise RuntimeError("The model returned an empty answer.")
        cited_ids = self._validated_ids(response.get("citation_ids"), valid_ids)
        citations_by_id = {chunk["id"]: self._citation(chunk) for chunk in retrieved}
        citations = [citations_by_id[item] for item in cited_ids]
        status = response.get("status")
        if status not in {"ANSWERED", "INSUFFICIENT EVIDENCE"}:
            status = "INSUFFICIENT EVIDENCE" if not citations else "ANSWERED"
        if status == "ANSWERED" and not citations:
            status = "INSUFFICIENT EVIDENCE"
            answer = "The generated response did not include a verifiable source citation."
        if status == "INSUFFICIENT EVIDENCE" and citations:
            citations = []
        return {
            "conversation_id": conversation_id,
            "answer": answer.strip(),
            "status": status,
            "citations": citations,
            "retrieval": retrieval
        }

    def _validate_verification(self, response, valid_ids, retrieved, claim, retrieval):
        if not isinstance(response, dict):
            raise RuntimeError("The model returned an invalid verification response.")
        status = response.get("status")
        if status not in OUTCOMES:
            status = "REQUIRES HUMAN REVIEW"
        supporting_ids = self._validated_ids(
            response.get("supporting_evidence_ids"), valid_ids
        )
        contradicting_ids = self._validated_ids(
            response.get("contradicting_evidence_ids"), valid_ids
        )
        qualifying_ids = self._validated_ids(
            response.get("qualifying_evidence_ids"), valid_ids
        )
        if status == "VERIFIED" and not supporting_ids:
            status = "REQUIRES HUMAN REVIEW"
        if status == "CONTRADICTED" and not contradicting_ids:
            status = "REQUIRES HUMAN REVIEW"
        if supporting_ids and contradicting_ids and status in {"VERIFIED", "CONTRADICTED"}:
            status = "PARTIALLY VERIFIED"

        citations_by_id = {chunk["id"]: self._citation(chunk) for chunk in retrieved}
        reasoning = response.get("reasoning")
        if not isinstance(reasoning, str) or not reasoning.strip():
            reasoning = "The available source passages do not support a reliable automated conclusion."
            status = "REQUIRES HUMAN REVIEW"
        missing = response.get("missing_information", [])
        if not isinstance(missing, list):
            missing = []

        return {
            "claim": claim,
            "status": status,
            "reasoning": reasoning.strip(),
            "supporting_evidence": [citations_by_id[item] for item in supporting_ids],
            "contradicting_evidence": [citations_by_id[item] for item in contradicting_ids],
            "qualifying_evidence": [citations_by_id[item] for item in qualifying_ids],
            "missing_information": [str(item) for item in missing],
            "retrieval": retrieval
        }

    @staticmethod
    def _validated_ids(values, valid_ids):
        if not isinstance(values, list):
            return []
        return list(dict.fromkeys(
            value for value in values
            if isinstance(value, str) and value in valid_ids
        ))

    @classmethod
    def _direct_sentence_matches(cls, claim, chunks):
        normalized_claim = cls._normalize_sentence(claim)
        matches = []
        for chunk in chunks:
            sentences = re.split(r"(?<=[.!?])\s+", chunk["text"])
            if any(
                cls._normalize_sentence(sentence) == normalized_claim
                for sentence in sentences
            ):
                matches.append(chunk["id"])
        return matches

    @staticmethod
    def _normalize_sentence(text):
        return re.sub(r"\s+", " ", text).strip().rstrip(".!?").casefold()

    @staticmethod
    def _validate_query(query):
        if not isinstance(query, str) or not query.strip():
            raise ValueError("A non-empty query is required.")
        query = query.strip()
        if len(query) > 4000:
            raise ValueError("Queries must be 4,000 characters or fewer.")
        return query

    def graph(self, document_ids=None):
        return self.store.get_evidence_graph(document_ids=document_ids)

    def health(self):
        counts = self.store.counts()
        return {
            "status": "ok",
            **counts,
            "llm_model": self.settings.llm_model,
            "embedding_model": self.settings.embedding_model
        }
