import json
import logging
import re
import shutil
import uuid
from datetime import date
from pathlib import Path

from document_builder import process_pdf
from models.llm_client import OllamaClient
from processing.chunker import chunk_document
from processing.multi_format import (
    SUPPORTED_EXTENSIONS,
    build_csv_document,
    build_image_document,
    build_text_document,
    handle_scanned_pdf_pages,
)

from . import labels
from .analysis import analyze_bundle
from .config import Settings
from .deterministic_engine import DeterministicEngine
from .estimates import TAX_ROW, is_table, read_rows
from .mandatory_checks import run_checks
from .observations import PROMPT, PROMPT_VERSION, normalize_part, validate_observations
from .privacy import ConversationDeletionService
from .storage import Store


LOGGER = logging.getLogger(__name__)


DOCUMENT_ROLES = ("claim_form", "policy", "amendment", "estimate", "photo")
POLICY_FIELDS = (
    "policy_version",
    "effective_from",
    "effective_to",
    "parent_policy_document_id"
)


NO_POLICY_SELECTED = (
    "No policy version is selected for this bundle. Select a policy version and try again."
)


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
            embedding_model=self.settings.embedding_model,
            vision_model=getattr(self.settings, "vision_model", None)
        )

    def ingest_pdf(self, filename, content, *, conversation_id=None, progress_callback=None):
        if not filename or Path(filename).suffix.casefold() != ".pdf":
            raise ValueError("Only PDF documents can be uploaded.")
        return self.ingest_document(
            filename,
            content,
            conversation_id=conversation_id,
            progress_callback=progress_callback
        )

    def ingest_document(self, filename, content, *, conversation_id=None, role=None, progress_callback=None):
        self.validate_role(role)
        if not filename:
            raise ValueError("A filename is required.")
        suffix = Path(filename).suffix.casefold()
        if suffix not in SUPPORTED_EXTENSIONS:
            allowed = ", ".join(sorted(SUPPORTED_EXTENSIONS))
            raise ValueError(f"Unsupported file format '{suffix}'. Supported formats: {allowed}")
        if not content:
            raise ValueError("The uploaded document is empty.")
        if suffix == ".pdf" and not content.startswith(b"%PDF-"):
            raise ValueError("The uploaded file does not have a valid PDF signature.")
        if len(content) > self.settings.max_upload_bytes:
            raise PayloadTooLargeError(
                "The uploaded document exceeds the configured size limit."
            )

        cb = progress_callback or (lambda pct, step: None)
        cb(10, f"Initializing ingestion for {filename}")

        document_id = uuid.uuid4().hex
        safe_filename = Path(filename).name
        upload_path = self.upload_dir / f"{document_id}{suffix}"
        work_path = self.work_dir / document_id
        upload_path.write_bytes(content)
        self.store.create_document(
            document_id, safe_filename, conversation_id=conversation_id, role=role
        )

        # Auto-update conversation title if it was a default placeholder
        if conversation_id:
            conv = self.store.get_conversation(conversation_id)
            if conv and conv.get("title") in ("New Consultation", None, ""):
                self.store.rename_conversation(conversation_id, f"Analysis: {safe_filename}")

        try:
            document_dir = self.settings.processed_dir / document_id
            document_dir.mkdir(parents=True, exist_ok=True)
            normalized_path = document_dir / "normalized_document.json"

            cb(25, "Extracting document content and structure")
            if suffix == ".pdf":
                process_pdf(
                    upload_path,
                    output_root=self.settings.processed_dir,
                    work_root=work_path,
                    document_id=document_id,
                    display_name=safe_filename
                )
                scanned_count = handle_scanned_pdf_pages(
                    upload_path,
                    normalized_path,
                    work_path / "extracted_images",
                    document_id
                )
                if scanned_count > 0:
                    LOGGER.info("Document %s contains %d scanned page(s)", document_id, scanned_count)
            elif suffix in (".txt", ".md"):
                build_text_document(upload_path, document_dir, document_id, safe_filename)
            elif suffix in (".csv", ".tsv"):
                build_csv_document(upload_path, document_dir, document_id, safe_filename)
            elif suffix in (".png", ".jpg", ".jpeg", ".webp"):
                build_image_document(upload_path, document_dir, document_id, safe_filename)

            cb(45, "Performing hierarchical section chunking")
            chunks_data = chunk_document(normalized_path)
            chunks = chunks_data.get("chunks", [])
            embedding_error = None
            embeddings = {}

            cb(60, "Generating semantic vector embeddings")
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

            # Copy extracted images to permanent document directory
            images_src = work_path / "extracted_images"
            images_dst = document_dir / "images"
            if images_src.is_dir():
                images_dst.mkdir(parents=True, exist_ok=True)
                for img_file in images_src.iterdir():
                    if img_file.is_file():
                        shutil.copy2(img_file, images_dst / img_file.name)

            cb(80, "Extracting facts, entities, and evidence relationships")
            # Extract and persist structured knowledge (facts, claims, entities)
            knowledge = self._extract_knowledge(chunks, document_id)
            self.store.add_extracted_knowledge(document_id, knowledge)

            cb(95, "Finalizing document metadata and indexing")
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
                    "chunk_count": len(chunks),
                    "extracted_facts": len(knowledge.get("facts", [])),
                    "extracted_entities": len(knowledge.get("entities", [])),
                    "format": suffix.lstrip(".")
                }
            )
            cb(100, "Ready")
        except Exception as error:
            LOGGER.exception("Document processing failed for %s", document_id)
            self.store.update_document(
                document_id,
                status="failed",
                error=str(error)
            )
            raise

        return self.store.get_document(document_id)

    def list_documents(self, conversation_id=None):
        return self.store.list_documents(conversation_id=conversation_id)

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
        document["knowledge"] = self.store.get_document_knowledge(document_id)
        return document

    @staticmethod
    def validate_role(role):
        if role is not None and role not in DOCUMENT_ROLES:
            raise ValueError(f"role must be one of: {', '.join(DOCUMENT_ROLES)}.")

    def update_document_details(self, document_id, changes):
        document = self.store.get_document(document_id)
        if document is None:
            raise KeyError("Document not found.")
        allowed = ("role", *POLICY_FIELDS)
        if not changes or set(changes) - set(allowed):
            raise ValueError(f"Provide one or more of: {', '.join(allowed)}.")

        details = {field: changes.get(field, document[field]) for field in allowed}
        role = details["role"]
        self.validate_role(role)
        if role not in ("policy", "amendment"):
            # Version details only make sense on policies and amendments.
            details.update(dict.fromkeys(POLICY_FIELDS))
        else:
            version = details["policy_version"]
            if version is not None and (not isinstance(version, str) or not version.strip()):
                raise ValueError("policy_version must be a non-empty string.")
            self._validate_effective_dates(details["effective_from"], details["effective_to"])
            parent_id = changes.get("parent_policy_document_id")
            if parent_id is not None:
                self._validate_parent_policy(document, role, parent_id)
            if role == "policy":
                details["parent_policy_document_id"] = None

        self.store.update_document_details(document_id, details)
        return self.store.get_document(document_id)

    @staticmethod
    def _validate_effective_dates(effective_from, effective_to):
        parsed = []
        for field, value in (("effective_from", effective_from), ("effective_to", effective_to)):
            if value is None:
                parsed.append(None)
                continue
            try:
                day = date.fromisoformat(value)
            except (TypeError, ValueError):
                day = None
            if day is None or day.isoformat() != value:
                raise ValueError(f"{field} must be a valid date in YYYY-MM-DD format.")
            parsed.append(day)
        start, end = parsed
        if end and not start:
            raise ValueError("effective_to requires effective_from.")
        if end and end <= start:
            raise ValueError("effective_to must be after effective_from.")

    def _validate_parent_policy(self, document, role, parent_id):
        if role != "amendment":
            raise ValueError("Only an amendment can have a parent policy.")
        parent = self.store.get_document(parent_id) if isinstance(parent_id, str) else None
        if (
            parent is None
            or parent["role"] != "policy"
            or parent["conversation_id"] != document["conversation_id"]
        ):
            raise ValueError(
                "parent_policy_document_id must be a policy document in the same conversation."
            )

    def create_bundle(self, conversation_id, name, claim_number=None):
        if not self.store.conversation_exists(conversation_id):
            raise KeyError("Conversation not found.")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("name must be a non-empty string.")
        if claim_number is not None and not isinstance(claim_number, str):
            raise ValueError("claim_number must be a string.")
        bundle_id = uuid.uuid4().hex
        self.store.create_bundle(bundle_id, conversation_id, name.strip(), claim_number)
        return self.get_bundle(bundle_id)

    def get_bundle(self, bundle_id):
        bundle = self.store.get_bundle(bundle_id)
        if bundle is None:
            raise KeyError("Bundle not found.")
        documents = self.store.list_documents(conversation_id=bundle["conversation_id"])
        return self._with_documents(bundle, documents)

    def list_bundles(self, conversation_id):
        if not self.store.conversation_exists(conversation_id):
            raise KeyError("Conversation not found.")
        documents = self.store.list_documents(conversation_id=conversation_id)
        return [
            self._with_documents(bundle, documents)
            for bundle in self.store.list_bundles(conversation_id)
        ]

    @staticmethod
    def _with_documents(bundle, documents):
        grouped = {role: [] for role in (*DOCUMENT_ROLES, "unassigned")}
        for document in documents:
            if document["bundle_id"] == bundle["id"]:
                grouped[document["role"] or "unassigned"].append(document)
        return {**bundle, "documents": grouped}

    def delete_bundle(self, bundle_id):
        if not self.store.delete_bundle(bundle_id):
            raise KeyError("Bundle not found.")

    def attach_document(self, bundle_id, document_id):
        bundle = self.get_bundle(bundle_id)
        if not isinstance(document_id, str) or not document_id:
            raise ValueError("document_id must be a non-empty string.")
        document = self.store.get_document(document_id)
        if document is None:
            raise KeyError("Document not found.")
        if document["conversation_id"] != bundle["conversation_id"]:
            raise ValueError("The document belongs to another conversation.")
        if document["bundle_id"] not in (None, bundle_id):
            raise ValueError("The document is already attached to another bundle.")
        self.store.attach_document(bundle_id, document_id)
        return self.get_bundle(bundle_id)

    def detach_document(self, bundle_id, document_id):
        self.get_bundle(bundle_id)
        document = self.store.get_document(document_id)
        if document is None or document["bundle_id"] != bundle_id:
            raise KeyError("The document is not in this bundle.")
        self.store.detach_document(bundle_id, document_id)
        return self.get_bundle(bundle_id)

    def select_policy(self, bundle_id, changes):
        bundle = self.get_bundle(bundle_id)
        if set(changes) != {"selected_policy_document_id"}:
            raise ValueError("Provide selected_policy_document_id.")
        document_id = changes["selected_policy_document_id"]
        policy_ids = [document["id"] for document in bundle["documents"]["policy"]]
        if document_id is not None and document_id not in policy_ids:
            raise ValueError("The selected document must be a policy in this bundle.")
        self.store.select_policy(bundle_id, document_id)
        return self.get_bundle(bundle_id)

    def list_bundle_policies(self, bundle_id):
        bundle = self.get_bundle(bundle_id)
        selected = bundle["selected_policy_document_id"]
        return {
            "selected_policy_document_id": selected,
            "policies": [
                {
                    "document_id": document["id"],
                    "filename": document["filename"],
                    "policy_version": document["policy_version"],
                    "effective_from": document["effective_from"],
                    "effective_to": document["effective_to"],
                    "selected": document["id"] == selected
                }
                for document in bundle["documents"]["policy"]
            ]
        }

    def review_bundle(self, bundle_id):
        bundle = self.get_bundle(bundle_id)
        return {"bundle_id": bundle_id, "checks": run_checks(bundle, self)}

    def bundle_images(self, bundle_id):
        """List (photo document, image id) pairs; the id is None if the document has no image."""
        photos = self.get_bundle(bundle_id)["documents"]["photo"]
        if not photos:
            raise ValueError("The bundle has no photos.")
        pairs = []
        for photo in photos:
            pages = self.get_document(photo["id"])["pages"]
            images = [image["image_id"] for page in pages for image in page["images"]]
            pairs.extend((photo, image_id) for image_id in images or [None])
        return pairs

    def observe_photos(self, bundle_id, progress_callback=None):
        pairs = self.bundle_images(bundle_id)
        results = []
        for index, (photo, image_id) in enumerate(pairs):
            if progress_callback:
                progress_callback(
                    100 * index // len(pairs),
                    f"Analyzing {photo['filename']} ({index + 1} of {len(pairs)})"
                )
            count, error = 0, None
            try:
                if image_id is None:
                    raise ValueError("The document contains no image.")
                count = self._observe_image(bundle_id, photo["id"], image_id)
            except (ValueError, RuntimeError, FileNotFoundError) as exc:
                LOGGER.warning("Photo %s could not be observed: %s", photo["id"], exc)
                error = str(exc)
                self.store.save_photo_error(bundle_id, photo["id"], image_id or "IMG_1_1", error)
            results.append({
                "document_id": photo["id"],
                "filename": photo["filename"],
                "image_id": image_id,
                "observations": count,
                "error": error
            })
        return {"bundle_id": bundle_id, "photos": results}

    def _observe_image(self, bundle_id, document_id, image_id):
        result = self.analyze_image(document_id, image_id, prompt=PROMPT)
        observations = validate_observations(result["analysis"])
        self.store.replace_observations(
            bundle_id, document_id, image_id, observations,
            model_name=result["model"],
            prompt_version=PROMPT_VERSION,
            raw_response=result["analysis"]
        )
        return len(observations)

    def list_observations(self, bundle_id):
        photos = self.get_bundle(bundle_id)["documents"]["photo"]
        rows = self.store.list_observations(bundle_id)
        errors = self.store.list_photo_errors(bundle_id)
        return {
            "bundle_id": bundle_id,
            "photos": [
                {
                    "document_id": photo["id"],
                    "filename": photo["filename"],
                    "observations": [row for row in rows if row["document_id"] == photo["id"]],
                    "errors": [
                        {key: row[key] for key in ("image_id", "error", "created_at")}
                        for row in errors if row["document_id"] == photo["id"]
                    ]
                }
                for photo in photos
            ]
        }

    def link_evidence(self, bundle_id):
        """Match each estimate line to the photos in which that part is visible."""
        estimates = self.get_bundle(bundle_id)["documents"]["estimate"]
        photos = self.list_observations(bundle_id)["photos"]
        lines = []
        reasons = [] if estimates else ["The bundle has no estimate."]
        for estimate in estimates:
            estimate_lines, reason = self._estimate_lines(estimate)
            if reason:
                reasons.append(f"{estimate['filename']}: {reason}")
            for line in estimate_lines:
                part = normalize_part(line["description"])
                matches = [
                    {
                        "document_id": photo["document_id"],
                        "filename": photo["filename"],
                        **{key: row[key] for key in (
                            "image_id", "part_raw", "damage", "damage_description", "visibility_limit"
                        )}
                    }
                    for photo in photos for row in photo["observations"]
                    if row["visible"] and row["part_normalized"] == part
                ]
                lines.append({
                    "estimate_document_id": estimate["id"],
                    "line_number": line["line_number"],
                    "description": line["description"],
                    "quote": line["quote"],
                    "part_normalized": part,
                    "status": self.photo_evidence_label(matches),
                    "photos": matches
                })
        return {"bundle_id": bundle_id, "lines": lines, "reasons": reasons}

    def _estimate_lines(self, estimate):
        if not is_table(estimate):
            return [], "Line items can only be read from CSV or TSV estimates."
        lines, _, reason = read_rows(self.get_document(estimate["id"])["pages"][0]["tables"][0])
        return [line for line in lines if not TAX_ROW.fullmatch(line["description"])], reason

    @staticmethod
    def photo_evidence_label(photos):
        if not photos:
            return labels.INSUFFICIENT_EVIDENCE
        if any(photo["damage"] == "yes" for photo in photos):
            return labels.VERIFIED
        return labels.REQUIRES_HUMAN_REVIEW

    def analyze_bundle(self, bundle_id):
        links, findings = analyze_bundle(self.get_bundle(bundle_id), self)
        self.store.save_analysis(bundle_id, links, findings)
        return {"links": self.store.list_evidence_links(bundle_id), **self.list_findings(bundle_id)}

    def list_findings(self, bundle_id):
        self.get_bundle(bundle_id)
        findings = self.store.list_findings(bundle_id)
        return {
            "bundle_id": bundle_id,
            "analyzed_at": findings[0]["created_at"] if findings else None,
            "findings": findings
        }

    def _bundle_scope(self, bundle_id, conversation_id, document_ids):
        """Return the bundle's conversation and searchable documents (None if no policy is selected)."""
        if not isinstance(bundle_id, str) or not bundle_id:
            raise ValueError("bundle_id must be a non-empty string.")
        bundle = self.get_bundle(bundle_id)
        if conversation_id not in (None, bundle["conversation_id"]):
            raise ValueError("The bundle belongs to another conversation.")
        selected = bundle["selected_policy_document_id"]
        if selected is None:
            return bundle["conversation_id"], None

        documents = bundle["documents"]
        allowed = [selected]
        for role in ("claim_form", "estimate", "photo"):
            allowed.extend(document["id"] for document in documents[role])
        allowed.extend(
            document["id"] for document in documents["amendment"]
            if document["parent_policy_document_id"] == selected
        )
        if document_ids:
            outside = sorted(set(document_ids) - set(allowed))
            if outside:
                raise ValueError(
                    f"Document id(s) not searchable for the selected policy: {', '.join(outside)}"
                )
            allowed = document_ids
        return bundle["conversation_id"], allowed

    def get_pdf_path(self, document_id):
        document = self.store.get_document(document_id)
        if document is None:
            return None
        if self.upload_dir.is_dir():
            for file in self.upload_dir.iterdir():
                if file.stem == document_id and file.is_file():
                    return file.resolve()
        path = (self.upload_dir / f"{document_id}.pdf").resolve()
        if path.parent != self.upload_dir.resolve() or not path.is_file():
            raise FileNotFoundError("The original document file is unavailable.")
        return path

    def get_image_path(self, document_id, image_id):
        document = self.store.get_document(document_id)
        if document is None:
            return None
        doc_images_dir = self.settings.processed_dir / document_id / "images"
        work_images_dir = self.work_dir / document_id / "extracted_images"
        for directory in [doc_images_dir, work_images_dir]:
            if not directory.is_dir():
                continue
            for file in directory.iterdir():
                if not file.is_file():
                    continue
                if file.name == image_id or file.stem == image_id:
                    return file
                # A photo uploaded on its own is stored under its document id.
                if image_id.upper() == "IMG_1_1" and file.stem == document_id:
                    return file
                m = re.match(r"IMG_(\d+)_(\d+)", image_id, re.IGNORECASE)
                if m:
                    p_num, img_num = m.groups()
                    if f"_page_{p_num}_image_{img_num}" in file.stem:
                        return file
        return None

    def analyze_image(self, document_id, image_id, prompt="Describe the contents of this image in detail.", model=None):
        path = self.get_image_path(document_id, image_id)
        if path is None:
            raise FileNotFoundError(f"Image '{image_id}' not found for document {document_id}")
        content = path.read_bytes()
        if not hasattr(self.llm, "analyze_image"):
            raise RuntimeError("The configured model client does not support vision analysis.")
        result = self.llm.analyze_image(content, prompt=prompt, model=model)
        return {
            "document_id": document_id,
            "image_id": image_id,
            "filename": path.name,
            **result
        }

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

    def retrieve(self, query, *, conversation_id=None, document_ids=None, bundle_id=None, limit=8):
        query = self._validate_query(query)
        if bundle_id is not None:
            conversation_id, document_ids = self._bundle_scope(
                bundle_id, conversation_id, document_ids
            )
            if document_ids is None:
                return [], {
                    "mode": "none",
                    "embedding_warning": None,
                    "message": NO_POLICY_SELECTED
                }
        if conversation_id is not None:
            conv_docs = self.store.list_documents(conversation_id=conversation_id)
            if not conv_docs and not document_ids:
                return [], {"mode": "none", "embedding_warning": None}
            conv_doc_ids = {d["id"] for d in conv_docs}
            if document_ids:
                unknown = sorted(set(document_ids) - conv_doc_ids)
                if unknown:
                    raise ValueError(f"Unknown or unauthorized document id(s): {', '.join(unknown)}")
            else:
                document_ids = list(conv_doc_ids)
        elif document_ids:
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
            conversation_id=conversation_id,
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

    def chat(self, query, *, document_ids=None, conversation_id=None, bundle_id=None):
        query = self._validate_query(query)
        if bundle_id is not None:
            conversation_id, _ = self._bundle_scope(bundle_id, conversation_id, document_ids)
        explicit_conversation = conversation_id is not None
        if conversation_id is None:
            conversation_id = uuid.uuid4().hex
            title = query[:40].strip() + ("..." if len(query) > 40 else "")
            self.store.create_conversation(conversation_id, title=title)
        elif not self.store.conversation_exists(conversation_id):
            raise KeyError(f"Unknown conversation: {conversation_id}")
        else:
            conv_meta = self.store.get_conversation(conversation_id)
            if conv_meta and (not conv_meta.get("title") or conv_meta.get("title") in ("New Consultation", "New Chat", "Consultation")):
                if conv_meta.get("message_count", 0) == 0:
                    title = query[:40].strip() + ("..." if len(query) > 40 else "")
                    self.store.rename_conversation(conversation_id, title)

        history = [
            {"role": item["role"], "content": item["content"]}
            for item in self.store.get_messages(conversation_id, limit=8)
            if item["role"] in ("user", "assistant")
        ]
        self.store.add_message(conversation_id, "user", query)

        conv_docs = self.store.list_documents(conversation_id=conversation_id)
        scoped_conv_id = conversation_id if (explicit_conversation or conv_docs) else None
        retrieved, retrieval = self.retrieve(
            query,
            conversation_id=scoped_conv_id,
            document_ids=document_ids,
            bundle_id=bundle_id
        )
        if not retrieved:
            if retrieval.get("message"):
                result = {
                    "conversation_id": conversation_id,
                    "answer": retrieval["message"],
                    "status": labels.INSUFFICIENT_EVIDENCE,
                    "citations": [],
                    "retrieval": retrieval
                }
            elif explicit_conversation and not conv_docs and not document_ids:
                result = {
                    "conversation_id": conversation_id,
                    "answer": "No documents have been attached to this conversation yet. Please attach or upload documents (PDF, CSV, TXT, or images) to begin analysis.",
                    "status": labels.INSUFFICIENT_EVIDENCE,
                    "citations": [],
                    "retrieval": retrieval
                }
            else:
                result = {
                    "conversation_id": conversation_id,
                    "answer": "I could not find relevant supporting passages in the attached documents.",
                    "status": labels.INSUFFICIENT_EVIDENCE,
                    "citations": [],
                    "retrieval": retrieval
                }
        else:
            context, valid_ids = self._format_context(retrieved)
            system_prompt = (
                "You are CrossLens AI, an expert multimodal document intelligence and evidence consultant. "
                "Your objective is to provide a comprehensive, transparent, and evidence-grounded response.\n\n"
                "CRITICAL INSTRUCTIONS:\n"
                "1. Direct Assessment: State clearly whether the question or claim is VERIFIED / SUPPORTED, CONTRADICTED, "
                "or NOT VERIFIED / INSUFFICIENT EVIDENCE based on the provided source passages.\n"
                "2. Substantive Reasoning: Explain thoroughly WHY the evidence supports, contradicts, or fails to verify the claim from your understanding "
                "of the source text. Detail specific clauses, conditions, definitions, metrics, figures, or rules.\n"
                "3. If Not Verified: Clearly explain what information is missing, what the passages state instead, or why it cannot be settled.\n"
                "4. Citations: Cite ONLY the exact bracketed passage IDs (e.g. [DOC_P1_C1]) that directly support your findings.\n"
                "Format your answer cleanly with Markdown: use bold text, clear paragraphs, and bullet points.\n"
                "Return JSON ONLY with keys: answer (string), status ('ANSWERED' or 'INSUFFICIENT EVIDENCE'), citation_ids (array of string IDs)."
            )
            user_prompt = (
                f"Question / Claim to investigate:\n{query}\n\n"
                f"Source passages (the bracketed IDs are the only valid citations):\n"
                f"{context}\n\n"
                "Provide your consultative analysis with detailed reasoning explaining why the claim or question is verified, contradicted, or not verified based on the source passages. Return JSON with keys: answer, status, citation_ids."
            )
            response = self.llm.generate_json(
                system_prompt,
                user_prompt,
                messages=[
                    {"role": "system", "content": system_prompt},
                    *history,
                    {"role": "user", "content": user_prompt}
                ]
            )
            result = self._validate_chat_response(
                response,
                valid_ids,
                retrieved,
                conversation_id,
                retrieval
            )

            # Check if deterministic financial or numerical evaluation applies to this query
            doc_ids_to_check = set(document_ids or []) | {c["document_id"] for c in retrieved}
            known_facts = []
            for did in doc_ids_to_check:
                k = self.store.get_document_knowledge(did)
                known_facts.extend(k.get("facts", []))

            det_result = DeterministicEngine.evaluate(query, known_facts, retrieved)
            if det_result and det_result.is_applicable:
                result["deterministic_analysis"] = det_result.to_dict()
                det_note = f"\n\n**Deterministic Mathematical Verification ({det_result.status}):**\n"
                if det_result.formula:
                    det_note += f"- **Formula:** `{det_result.formula}`\n"
                for finding in det_result.findings:
                    det_note += f"- {finding}\n"
                result["answer"] += det_note

        self.store.add_message(
            conversation_id,
            "assistant",
            result["answer"],
            result["citations"]
        )
        return result

    def verify(self, claim, *, document_ids=None, bundle_id=None):
        claim = self._validate_query(claim)
        retrieved, retrieval = self.retrieve(
            claim, document_ids=document_ids, bundle_id=bundle_id
        )
        if not retrieved:
            result = {
                "id": uuid.uuid4().hex,
                "claim": claim,
                "status": labels.INSUFFICIENT_EVIDENCE,
                "reasoning": retrieval.get("message") or (
                    "No relevant source passages were found in the selected documents."
                ),
                "supporting_evidence": [],
                "contradicting_evidence": [],
                "qualifying_evidence": [],
                "missing_information": [],
                "document_ids": document_ids or [],
                "retrieval": retrieval
            }
            self.store.save_verification(result)
            return result

        context, valid_ids = self._format_context(retrieved)
        system_prompt = (
            "You are an evidence analyst and verification expert. Assess strictly what the source passages establish. "
            "In 'reasoning', provide a thorough explanation of your understanding: explain WHY the claim is verified "
            "or why it is not verified, quoting specific source text and identifying exact discrepancies or missing clauses. "
            "Do not infer beyond the source text. Return JSON only."
        )
        prompt = (
            f"Claim to investigate:\n{claim}\n\n"
            f"Source passages:\n{context}\n\n"
            "Assess only what these passages establish. Return JSON with keys: "
            "status, reasoning, supporting_evidence_ids, contradicting_evidence_ids, "
            "qualifying_evidence_ids, missing_information. Use exactly one status from "
            f"{sorted(labels.LABELS)}. In 'reasoning', explain clearly WHY the claim is verified, contradicted, or not verified based on the source text. Cite only supplied IDs."
        )
        response = self.llm.generate_json(
            system_prompt,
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
            result["status"] = labels.VERIFIED
            result["reasoning"] = (
                "The complete claim appears as a sentence in the cited source. "
                "This confirms that the document states it; it does not independently "
                "establish the claim beyond the available documents."
            )
            result["missing_information"] = []

        result["id"] = uuid.uuid4().hex
        result["document_ids"] = document_ids or []

        # Deterministic Mathematical & Logical Evaluation Layer
        doc_ids_to_check = set(document_ids or []) | {c["document_id"] for c in retrieved}
        known_facts = []
        for did in doc_ids_to_check:
            k = self.store.get_document_knowledge(did)
            known_facts.extend(k.get("facts", []))

        det_result = DeterministicEngine.evaluate(claim, known_facts, retrieved)
        if det_result and det_result.is_applicable:
            result["deterministic_analysis"] = det_result.to_dict()
            if det_result.status == labels.CONTRADICTED:
                result["status"] = labels.CONTRADICTED
                result["reasoning"] = (
                    "Contradicted by deterministic mathematical evaluation: "
                    + "; ".join(det_result.findings)
                )
            elif det_result.status == labels.VERIFIED and not result["contradicting_evidence"]:
                result["status"] = labels.VERIFIED
                result["reasoning"] = (
                    "Verified by deterministic mathematical evaluation: "
                    + "; ".join(det_result.findings)
                )
        else:
            result["deterministic_analysis"] = None

        self.store.save_verification(result)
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
        if status not in {labels.ANSWERED, labels.INSUFFICIENT_EVIDENCE}:
            status = labels.INSUFFICIENT_EVIDENCE if not citations else labels.ANSWERED
        if status == labels.ANSWERED and not citations:
            status = labels.INSUFFICIENT_EVIDENCE
            answer = "The generated response did not include a verifiable source citation."
        if status == labels.INSUFFICIENT_EVIDENCE and citations:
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
        if status not in labels.LABELS:
            status = labels.REQUIRES_HUMAN_REVIEW
        supporting_ids = self._validated_ids(
            response.get("supporting_evidence_ids"), valid_ids
        )
        contradicting_ids = self._validated_ids(
            response.get("contradicting_evidence_ids"), valid_ids
        )
        qualifying_ids = self._validated_ids(
            response.get("qualifying_evidence_ids"), valid_ids
        )
        if status == labels.VERIFIED and not supporting_ids:
            status = labels.REQUIRES_HUMAN_REVIEW
        if status == labels.CONTRADICTED and not contradicting_ids:
            status = labels.REQUIRES_HUMAN_REVIEW
        if supporting_ids and contradicting_ids and status in {labels.VERIFIED, labels.CONTRADICTED}:
            status = labels.PARTIALLY_VERIFIED

        citations_by_id = {chunk["id"]: self._citation(chunk) for chunk in retrieved}
        reasoning = response.get("reasoning")
        if not isinstance(reasoning, str) or not reasoning.strip():
            reasoning = "The available source passages do not support a reliable automated conclusion."
            status = labels.REQUIRES_HUMAN_REVIEW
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
        # Passages are shown as [ID], and models sometimes return the brackets too.
        cleaned = [
            re.sub(r"^\[(.*)\]$", r"\1", value.strip()).strip()
            for value in values if isinstance(value, str)
        ]
        return list(dict.fromkeys(value for value in cleaned if value in valid_ids))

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

    @classmethod
    def _extract_knowledge(cls, chunks, document_id):
        facts = []
        claims = []
        entities = []
        relationships = []
        seen_entities = set()

        for chunk in chunks:
            chunk_id = chunk["chunk_id"]
            text = chunk.get("text", "")
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]

            # 1. Monetary and financial values
            for match in re.finditer(
                r"(\$\s*[0-9]+(?:,[0-9]{3})*(?:\.[0-9]{2})?|(?:USD|EUR|GBP)\s*[0-9]+(?:,[0-9]{3})*(?:\.[0-9]{2})?|"
                r"[0-9]+(?:,[0-9]{3})*(?:\.[0-9]{2})?\s*(?:USD|EUR|GBP|dollars|cents)|"
                r"\b(?:Amount|Cost|Price|Total|Fee|Payment|Balance)[:\s|]+([0-9]+(?:,[0-9]{3})*(?:\.[0-9]{2})?)\b)",
                text,
                re.IGNORECASE
            ):
                val = (match.group(2) or match.group(1)).strip()
                display_val = f"${val}" if not any(c in val for c in ("$", "USD", "EUR", "GBP", "dollars")) else val
                sentence = next((s for s in sentences if val in s), text[:140])
                ent_key = (val.casefold(), "monetary_amount")
                if ent_key not in seen_entities:
                    seen_entities.add(ent_key)
                    entities.append({
                        "name": display_val,
                        "entity_type": "monetary_amount",
                        "chunk_id": chunk_id,
                        "evidence_quote": sentence
                    })
                    facts.append({
                        "statement": f"Stated financial figure: {display_val}",
                        "evidence_quote": sentence,
                        "category": "financial",
                        "chunk_id": chunk_id
                    })

            # 2. Dates, time intervals, deadlines
            for match in re.finditer(
                r"(\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}\b|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b|\b\d+\s+(?:calendar\s+days|business\s+days|days|months|years)\b)",
                text,
                re.IGNORECASE
            ):
                val = match.group(1).strip()
                sentence = next((s for s in sentences if val in s), text[:140])
                ent_key = (val.casefold(), "temporal")
                if ent_key not in seen_entities:
                    seen_entities.add(ent_key)
                    entities.append({
                        "name": val,
                        "entity_type": "temporal",
                        "chunk_id": chunk_id,
                        "evidence_quote": sentence
                    })

            # 3. Policy and clause references
            for match in re.finditer(
                r"\b(?:Policy|Claim|Certificate|Section|Article|Clause|Schedule|Rider)\s+(?:#|No\.?|Number)?\s*([A-Z0-9\-–.]+)\b",
                text,
                re.IGNORECASE
            ):
                val = match.group(0).strip()
                sentence = next((s for s in sentences if val in s), text[:140])
                ent_key = (val.casefold(), "reference")
                if ent_key not in seen_entities:
                    seen_entities.add(ent_key)
                    entities.append({
                        "name": val,
                        "entity_type": "reference",
                        "chunk_id": chunk_id,
                        "evidence_quote": sentence
                    })

            # 4. Conditions, obligations, exclusions, coverage statements
            for sentence in sentences:
                if len(sentence) < 15 or len(sentence) > 350:
                    continue
                s_lower = sentence.casefold()
                if any(k in s_lower for k in ("shall ", "must ", "required to", "condition precedent", "agrees to")):
                    facts.append({
                        "statement": sentence,
                        "evidence_quote": sentence,
                        "category": "obligation",
                        "chunk_id": chunk_id
                    })
                elif any(k in s_lower for k in ("does not cover", "excluded", "exclusion", "not liable", "no coverage")):
                    facts.append({
                        "statement": sentence,
                        "evidence_quote": sentence,
                        "category": "exclusion",
                        "chunk_id": chunk_id
                    })
                elif any(k in s_lower for k in ("covers ", "coverage includes", "insured against", "indemnify")):
                    claims.append({
                        "statement": sentence,
                        "evidence_quote": sentence,
                        "chunk_id": chunk_id
                    })

        return {
            "facts": facts[:60],
            "claims": claims[:40],
            "entities": entities[:60],
            "relationships": relationships
        }

    def list_verifications(self, limit=50):
        return self.store.list_verifications(limit=limit)

    def list_conversations(self, limit=50):
        return self.store.list_conversations(limit=limit)

    def create_conversation(self, title=None):
        conversation_id = uuid.uuid4().hex
        return self.store.create_conversation(conversation_id, title=title)

    def rename_conversation(self, conversation_id, title):
        if not self.store.conversation_exists(conversation_id):
            raise KeyError(f"Unknown conversation: {conversation_id}")
        return self.store.rename_conversation(conversation_id, title)

    def get_conversation(self, conversation_id):
        if not self.store.conversation_exists(conversation_id):
            raise KeyError(f"Unknown conversation: {conversation_id}")
        return self.store.get_messages(conversation_id, limit=100)

    def get_conversation_details(self, conversation_id):
        meta = self.store.get_conversation(conversation_id)
        if meta is None:
            raise KeyError(f"Unknown conversation: {conversation_id}")
        messages = self.store.get_messages(conversation_id, limit=100)
        return {
            "conversation": meta,
            "messages": messages,
            "documents": meta.get("documents", [])
        }

    def delete_conversation(self, conversation_id):
        deletion_svc = ConversationDeletionService(
            store=self.store,
            settings=self.settings
        )
        return deletion_svc.delete_conversation_completely(conversation_id)

    def get_document_knowledge(self, document_id):
        return self.store.get_document_knowledge(document_id)

    def graph(self, document_ids=None, bundle_id=None):
        if bundle_id is not None:
            if document_ids:
                raise ValueError("Use either bundle_id or document_id, not both.")
            documents = self.get_bundle(bundle_id)["documents"].values()
            document_ids = [document["id"] for group in documents for document in group]
            if not document_ids:
                return {"nodes": [], "edges": []}
        return self.store.get_evidence_graph(document_ids=document_ids)

    def health(self):
        counts = self.store.counts()
        return {
            "status": "ok",
            **counts,
            "llm_model": self.settings.llm_model,
            "embedding_model": self.settings.embedding_model,
            "vision_model": getattr(self.settings, "vision_model", "qwen3.5:4b")
        }
