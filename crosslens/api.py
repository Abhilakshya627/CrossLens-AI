import argparse
import json
import logging
import mimetypes
import re
import threading
from email import policy
from email.parser import BytesParser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .config import PROJECT_ROOT, Settings
from .jobs import DEFAULT_JOB_MANAGER
from .service import CrossLensService, PayloadTooLargeError


WEB_ROOT = PROJECT_ROOT / "web"
LOGGER = logging.getLogger("crosslens.api")
PHOTO_JOB = "photo_observations"
PHOTO_JOB_LOCK = threading.Lock()


class CrossLensHandler(BaseHTTPRequestHandler):
    service = None

    def do_GET(self):
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        if path == "/api/health":
            return self._json(HTTPStatus.OK, self.service.health())
        if path == "/api/jobs":
            return self._json(HTTPStatus.OK, {"jobs": [j.to_dict() for j in DEFAULT_JOB_MANAGER.list_jobs()]})
        if path == "/api/documents":
            parsed_query = parse_qs(parsed.query)
            conversation_id = parsed_query.get("conversation_id", [None])[0]
            return self._json(HTTPStatus.OK, {"documents": self.service.list_documents(conversation_id=conversation_id)})
        if path == "/api/verifications":
            return self._json(HTTPStatus.OK, {"verifications": self.service.list_verifications()})
        if path == "/api/conversations":
            return self._json(HTTPStatus.OK, {"conversations": self.service.list_conversations()})
        if path == "/api/evidence/graph":
            return self._respond(lambda: self.service.graph(
                document_ids=self._query_document_ids(parsed.query),
                bundle_id=parse_qs(parsed.query).get("bundle_id", [None])[0]
            ))
        if path == "/api/search":
            query = parse_qs(parsed.query).get("q", [""])[0]
            try:
                document_ids = self._query_document_ids(parsed.query)
                parsed_query = parse_qs(parsed.query)
                conv_id = parsed_query.get("conversation_id", [None])[0]
                chunks, retrieval = self.service.retrieve(
                    query,
                    conversation_id=conv_id,
                    document_ids=document_ids
                )
                return self._json(HTTPStatus.OK, {
                    "results": [self.service._citation(chunk) for chunk in chunks],
                    "retrieval": retrieval
                })
            except ValueError as error:
                return self._error(HTTPStatus.BAD_REQUEST, str(error))
            except RuntimeError as error:
                return self._error(HTTPStatus.SERVICE_UNAVAILABLE, str(error))

        # Single conversation documents list
        conv_docs_match = re.fullmatch(r"/api/conversations/([^/]+)/documents", path)
        if conv_docs_match:
            conv_id = conv_docs_match.group(1)
            return self._json(
                HTTPStatus.OK,
                {"documents": self.service.list_documents(conversation_id=conv_id)}
            )

        bundles_match = re.fullmatch(r"/api/conversations/([^/]+)/bundles", path)
        if bundles_match:
            return self._respond(
                lambda: {"bundles": self.service.list_bundles(bundles_match.group(1))}
            )

        bundle_match = re.fullmatch(r"/api/bundles/([^/]+)(/policies|/review|/observations|/evidence-links|/findings)?", path)
        if bundle_match:
            bundle_id, suffix = bundle_match.groups()
            if suffix == "/review":
                return self._respond(lambda: self.service.review_bundle(bundle_id))
            if suffix == "/observations":
                def list_observations():
                    # Look the job up first, so results are never older than its status.
                    job = DEFAULT_JOB_MANAGER.find_active(PHOTO_JOB, bundle_id)
                    return {
                        **self.service.list_observations(bundle_id),
                        "job": job.to_dict() if job else None
                    }
                return self._respond(list_observations)
            if suffix == "/findings":
                return self._respond(lambda: self.service.list_findings(bundle_id))
            if suffix == "/evidence-links":
                return self._respond(lambda: self.service.link_evidence(bundle_id))
            if suffix == "/policies":
                return self._respond(lambda: self.service.list_bundle_policies(bundle_id))
            return self._respond(lambda: {"bundle": self.service.get_bundle(bundle_id)})

        # Single conversation details
        conv_match = re.fullmatch(r"/api/conversations/([^/]+)", path)
        if conv_match:
            conv_id = conv_match.group(1)
            try:
                details = self.service.get_conversation_details(conv_id)
                return self._json(HTTPStatus.OK, {
                    "conversation_id": conv_id,
                    "conversation": details["conversation"],
                    "messages": details["messages"],
                    "documents": details["documents"]
                })
            except KeyError as error:
                return self._error(HTTPStatus.NOT_FOUND, str(error).strip("'"))

        # Single background job details
        job_match = re.fullmatch(r"/api/jobs/([^/]+)", path)
        if job_match:
            job_id = job_match.group(1)
            job = DEFAULT_JOB_MANAGER.get_job(job_id)
            if job is None:
                return self._error(HTTPStatus.NOT_FOUND, "Job not found.")
            return self._json(HTTPStatus.OK, {"job": job.to_dict()})

        # Extracted image serving
        img_match = re.fullmatch(r"/api/documents/([^/]+)/images/([^/]+)", path)
        if img_match:
            document_id, image_id = img_match.groups()
            return self._serve_image(document_id, image_id)

        # Document knowledge
        know_match = re.fullmatch(r"/api/documents/([^/]+)/knowledge", path)
        if know_match:
            document_id = know_match.group(1)
            document = self.service.get_document(document_id)
            if document is None:
                return self._error(HTTPStatus.NOT_FOUND, "Document not found.")
            return self._json(HTTPStatus.OK, {
                "document_id": document_id,
                "knowledge": self.service.get_document_knowledge(document_id)
            })

        match = re.fullmatch(r"/api/documents/([^/]+)(/file)?", path)
        if match:
            document_id, file_suffix = match.groups()
            if file_suffix:
                return self._serve_pdf(document_id)
            document = self.service.get_document(document_id)
            if document is None:
                return self._error(HTTPStatus.NOT_FOUND, "Document not found.")
            return self._json(HTTPStatus.OK, {"document": document})

        return self._serve_static(path)

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/api/conversations":
            try:
                body = {}
                content_len = int(self.headers.get("Content-Length", "0"))
                if content_len > 0:
                    body = self._read_json()
                title = body.get("title")
                conv = self.service.create_conversation(title=title)
                return self._json(HTTPStatus.CREATED, {"conversation": conv})
            except Exception as error:
                return self._error(HTTPStatus.BAD_REQUEST, str(error))

        conv_doc_upload_match = re.fullmatch(r"/api/conversations/([^/]+)/documents", path)
        if conv_doc_upload_match:
            conv_id = conv_doc_upload_match.group(1)
            return self._upload(conversation_id=conv_id)

        if path == "/api/documents":
            return self._upload()

        bundles_match = re.fullmatch(r"/api/conversations/([^/]+)/bundles", path)
        if bundles_match:
            def create_bundle():
                body = self._read_json()
                return {"bundle": self.service.create_bundle(
                    bundles_match.group(1), body.get("name"), body.get("claim_number")
                )}
            return self._respond(create_bundle, HTTPStatus.CREATED)

        analyze_match = re.fullmatch(r"/api/bundles/([^/]+)/analyze", path)
        if analyze_match:
            return self._respond(lambda: self.service.analyze_bundle(analyze_match.group(1)))

        observe_match = re.fullmatch(r"/api/bundles/([^/]+)/observations", path)
        if observe_match:
            bundle_id = observe_match.group(1)
            is_async = parse_qs(urlsplit(self.path).query).get("async", ["false"])[0].casefold()
            if is_async not in ("true", "1", "yes"):
                return self._respond(lambda: self.service.observe_photos(bundle_id))

            def start_job():
                self.service.bundle_images(bundle_id)
                with PHOTO_JOB_LOCK:
                    job = DEFAULT_JOB_MANAGER.find_active(PHOTO_JOB, bundle_id)
                    if job is None:
                        job = DEFAULT_JOB_MANAGER.submit(
                            PHOTO_JOB,
                            lambda cb: self.service.observe_photos(bundle_id, progress_callback=cb),
                            subject_id=bundle_id
                        )
                return {"job": job.to_dict()}
            return self._respond(start_job, HTTPStatus.ACCEPTED)

        attach_match = re.fullmatch(r"/api/bundles/([^/]+)/documents", path)
        if attach_match:
            return self._respond(lambda: {"bundle": self.service.attach_document(
                attach_match.group(1), self._read_json().get("document_id")
            )})

        # Image vision analysis
        img_analyze_match = re.fullmatch(r"/api/documents/([^/]+)/images/([^/]+)/analyze", path)
        if img_analyze_match:
            document_id, image_id = img_analyze_match.groups()
            try:
                body = self._read_json()
                prompt = body.get("prompt", "Describe the contents of this image in detail.")
                model = body.get("model")
                result = self.service.analyze_image(document_id, image_id, prompt=prompt, model=model)
                return self._json(HTTPStatus.OK, result)
            except FileNotFoundError as error:
                return self._error(HTTPStatus.NOT_FOUND, str(error))
            except ValueError as error:
                return self._error(HTTPStatus.BAD_REQUEST, str(error))
            except RuntimeError as error:
                LOGGER.warning("Vision analysis failed: %s", error)
                return self._error(HTTPStatus.SERVICE_UNAVAILABLE, str(error))
            except Exception:
                LOGGER.exception("Vision analysis request failed")
                return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Image analysis could not be completed.")

        if path in {"/api/chat", "/api/verify"}:
            try:
                body = self._read_json()
                document_ids = self._body_document_ids(body)
                if path == "/api/chat":
                    result = self.service.chat(
                        body.get("query"),
                        document_ids=document_ids,
                        conversation_id=body.get("conversation_id"),
                        bundle_id=body.get("bundle_id")
                    )
                else:
                    result = self.service.verify(
                        body.get("claim"),
                        document_ids=document_ids,
                        bundle_id=body.get("bundle_id")
                    )
                return self._json(HTTPStatus.OK, result)
            except PayloadTooLargeError as error:
                return self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, str(error))
            except ValueError as error:
                return self._error(HTTPStatus.BAD_REQUEST, str(error))
            except KeyError as error:
                return self._error(HTTPStatus.NOT_FOUND, str(error).strip("'"))
            except RuntimeError as error:
                LOGGER.warning("AI request failed: %s", error)
                return self._error(HTTPStatus.SERVICE_UNAVAILABLE, str(error))
            except Exception:
                LOGGER.exception("Request processing failed")
                return self._error(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    "The request could not be completed."
                )
        return self._error(HTTPStatus.NOT_FOUND, "Endpoint not found.")

    def do_PATCH(self):
        path = urlsplit(self.path).path
        doc_match = re.fullmatch(r"/api/documents/([^/]+)", path)
        if doc_match:
            return self._respond(lambda: {"document": self.service.update_document_details(
                doc_match.group(1), self._read_json()
            )})
        bundle_match = re.fullmatch(r"/api/bundles/([^/]+)", path)
        if bundle_match:
            return self._respond(lambda: {"bundle": self.service.select_policy(
                bundle_match.group(1), self._read_json()
            )})
        return self._handle_update_conversation()

    def do_PUT(self):
        return self._handle_update_conversation()

    def _handle_update_conversation(self):
        path = urlsplit(self.path).path
        conv_match = re.fullmatch(r"/api/conversations/([^/]+)", path)
        if conv_match:
            conv_id = conv_match.group(1)
            try:
                body = self._read_json()
                title = body.get("title")
                if not title or not isinstance(title, str) or not title.strip():
                    return self._error(HTTPStatus.BAD_REQUEST, "Title must be a non-empty string.")
                self.service.rename_conversation(conv_id, title.strip())
                conv = self.service.store.get_conversation(conv_id)
                return self._json(HTTPStatus.OK, {"conversation": conv})
            except KeyError as error:
                return self._error(HTTPStatus.NOT_FOUND, str(error).strip("'"))
            except ValueError as error:
                return self._error(HTTPStatus.BAD_REQUEST, str(error))
            except Exception as error:
                LOGGER.exception("Error updating conversation %s", conv_id)
                return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, str(error))
        return self._error(HTTPStatus.NOT_FOUND, "Endpoint not found.")

    def do_DELETE(self):
        path = urlsplit(self.path).path
        doc_match = re.fullmatch(r"/api/documents/([^/]+)", path)
        if doc_match:
            deleted = self.service.delete_document(doc_match.group(1))
            if not deleted:
                return self._error(HTTPStatus.NOT_FOUND, "Document not found.")
            return self._json(HTTPStatus.OK, {"deleted": True})

        bundle_match = re.fullmatch(r"/api/bundles/([^/]+)", path)
        if bundle_match:
            def delete_bundle():
                self.service.delete_bundle(bundle_match.group(1))
                return {"deleted": True}
            return self._respond(delete_bundle)

        detach_match = re.fullmatch(r"/api/bundles/([^/]+)/documents/([^/]+)", path)
        if detach_match:
            return self._respond(
                lambda: {"bundle": self.service.detach_document(*detach_match.groups())}
            )

        conv_match = re.fullmatch(r"/api/conversations/([^/]+)", path)
        if conv_match:
            conv_id = conv_match.group(1)
            try:
                receipt = self.service.delete_conversation(conv_id)
                if not receipt or (isinstance(receipt, dict) and receipt.get("status") == "NOT_FOUND"):
                    return self._error(HTTPStatus.NOT_FOUND, "Conversation not found.")
                return self._json(HTTPStatus.OK, {"deleted": True, "receipt": receipt})
            except Exception as error:
                LOGGER.exception("Deletion failed for conversation %s: %s", conv_id, error)
                return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"Deletion failed: {error}")

        return self._error(HTTPStatus.NOT_FOUND, "Endpoint not found.")

    def _upload(self, conversation_id=None):
        try:
            content_type = self.headers.get("Content-Type", "")
            if not content_type.lower().startswith("multipart/form-data;"):
                return self._error(
                    HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                    "Upload a document using multipart/form-data."
                )
            body = self._read_body()
            envelope = (
                f"Content-Type: {content_type}\r\n"
                "MIME-Version: 1.0\r\n\r\n"
            ).encode("ascii") + body
            message = BytesParser(policy=policy.default).parsebytes(envelope)
            upload = None
            form_conversation_id = None
            role = None
            for part in message.iter_parts():
                if part.get_filename():
                    upload = part
                elif part.get_param("name", header="content-disposition") == "conversation_id":
                    form_conversation_id = part.get_payload(decode=True).decode("utf-8", errors="ignore").strip()
                elif part.get_param("name", header="content-disposition") == "role":
                    role = part.get_payload(decode=True).decode("utf-8", errors="ignore").strip() or None
            self.service.validate_role(role)

            if upload is None:
                return self._error(HTTPStatus.BAD_REQUEST, "No document file was provided.")

            filename = upload.get_filename()
            content = upload.get_payload(decode=True) or b""

            parsed_query = parse_qs(urlsplit(self.path).query)
            is_async = parsed_query.get("async", ["false"])[0].casefold() in ("true", "1", "yes")
            final_conv_id = conversation_id or parsed_query.get("conversation_id", [None])[0] or form_conversation_id

            if is_async:
                job = DEFAULT_JOB_MANAGER.submit(
                    "document_ingestion",
                    lambda cb: self.service.ingest_document(
                        filename, content, conversation_id=final_conv_id, role=role, progress_callback=cb
                    )
                )
                return self._json(HTTPStatus.ACCEPTED, {"job": job.to_dict()})

            document = self.service.ingest_document(
                filename,
                content,
                conversation_id=final_conv_id,
                role=role
            )
            return self._json(HTTPStatus.CREATED, {"document": document})
        except PayloadTooLargeError as error:
            return self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, str(error))
        except ValueError as error:
            return self._error(HTTPStatus.BAD_REQUEST, str(error))
        except Exception as error:
            LOGGER.exception("Upload processing failed: %s", error)
            return self._error(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                f"Document could not be processed: {error}"
            )

    def _respond(self, action, status=HTTPStatus.OK):
        try:
            return self._json(status, action())
        except PayloadTooLargeError as error:
            return self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, str(error))
        except ValueError as error:
            return self._error(HTTPStatus.BAD_REQUEST, str(error))
        except KeyError as error:
            return self._error(HTTPStatus.NOT_FOUND, str(error).strip("'"))
        except Exception:
            LOGGER.exception("Request processing failed")
            return self._error(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "The request could not be completed."
            )

    def _read_json(self):
        content_type = self.headers.get("Content-Type", "")
        if not content_type.lower().startswith("application/json"):
            raise ValueError("Content-Type must be application/json.")
        raw = self._read_body()
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("Request body must be valid JSON.") from error
        if not isinstance(value, dict):
            raise ValueError("Request JSON must be an object.")
        return value

    def _read_body(self):
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError as error:
            raise ValueError("Invalid Content-Length header.") from error
        if content_length <= 0:
            raise ValueError("Request body is empty.")
        if content_length > self.service.settings.max_upload_bytes + 1024 * 1024:
            raise PayloadTooLargeError(
                "Request body exceeds the configured size limit."
            )
        body = self.rfile.read(content_length)
        if len(body) != content_length:
            raise ValueError("Request body ended unexpectedly.")
        return body

    @staticmethod
    def _body_document_ids(body):
        document_ids = body.get("document_ids")
        if document_ids is None:
            return None
        if (
            not isinstance(document_ids, list)
            or not all(isinstance(item, str) and item for item in document_ids)
        ):
            raise ValueError("document_ids must be an array of non-empty strings.")
        return document_ids

    @staticmethod
    def _query_document_ids(query):
        params = parse_qs(query)
        document_ids = params.get("document_id")
        return document_ids or None

    def _serve_pdf(self, document_id):
        try:
            path = self.service.get_pdf_path(document_id)
        except FileNotFoundError as error:
            return self._error(HTTPStatus.NOT_FOUND, str(error))
        if path is None:
            return self._error(HTTPStatus.NOT_FOUND, "Document not found.")
        content = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Content-Disposition", 'inline; filename="document.pdf"')
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def _serve_image(self, document_id, image_id):
        path = self.service.get_image_path(document_id, image_id)
        if path is None or not path.is_file():
            return self._error(HTTPStatus.NOT_FOUND, "Image not found.")
        content = path.read_bytes()
        content_type = mimetypes.guess_type(path.name)[0] or "image/png"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def _serve_static(self, path):
        relative = "index.html" if path in {"/", ""} else path.lstrip("/")
        target = (WEB_ROOT / relative).resolve()
        if WEB_ROOT.resolve() not in target.parents and target != WEB_ROOT.resolve():
            return self._error(HTTPStatus.NOT_FOUND, "Page not found.")
        if not target.is_file():
            return self._error(HTTPStatus.NOT_FOUND, "Page not found.")
        content = target.read_bytes()
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def _json(self, status, value):
        content = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def _error(self, status, message):
        return self._json(status, {"error": message})

    def log_message(self, format_string, *args):
        LOGGER.info("%s - %s", self.address_string(), format_string % args)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the CrossLens AI local server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    handler = type(
        "ConfiguredCrossLensHandler",
        (CrossLensHandler,),
        {"service": CrossLensService(Settings.from_environment())}
    )
    server = ThreadingHTTPServer((args.host, args.port), handler)
    LOGGER.info("CrossLens AI listening on http://%s:%s", args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOGGER.info("Shutting down CrossLens AI")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
