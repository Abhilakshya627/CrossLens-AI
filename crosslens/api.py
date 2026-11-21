import argparse
import json
import logging
import mimetypes
import re
from email import policy
from email.parser import BytesParser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .config import PROJECT_ROOT, Settings
from .service import CrossLensService, PayloadTooLargeError


WEB_ROOT = PROJECT_ROOT / "web"
LOGGER = logging.getLogger("crosslens.api")


class CrossLensHandler(BaseHTTPRequestHandler):
    service = None

    def do_GET(self):
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        if path == "/api/health":
            return self._json(HTTPStatus.OK, self.service.health())
        if path == "/api/documents":
            return self._json(HTTPStatus.OK, {"documents": self.service.list_documents()})
        if path == "/api/evidence/graph":
            try:
                document_ids = self._query_document_ids(parsed.query)
                return self._json(
                    HTTPStatus.OK,
                    self.service.graph(document_ids=document_ids)
                )
            except ValueError as error:
                return self._error(HTTPStatus.BAD_REQUEST, str(error))
        if path == "/api/search":
            query = parse_qs(parsed.query).get("q", [""])[0]
            try:
                document_ids = self._query_document_ids(parsed.query)
                chunks, retrieval = self.service.retrieve(
                    query,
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
        if path == "/api/documents":
            return self._upload()
        if path in {"/api/chat", "/api/verify"}:
            try:
                body = self._read_json()
                document_ids = self._body_document_ids(body)
                if path == "/api/chat":
                    result = self.service.chat(
                        body.get("query"),
                        document_ids=document_ids,
                        conversation_id=body.get("conversation_id")
                    )
                else:
                    result = self.service.verify(
                        body.get("claim"),
                        document_ids=document_ids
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

    def do_DELETE(self):
        match = re.fullmatch(r"/api/documents/([^/]+)", urlsplit(self.path).path)
        if not match:
            return self._error(HTTPStatus.NOT_FOUND, "Endpoint not found.")
        deleted = self.service.delete_document(match.group(1))
        if not deleted:
            return self._error(HTTPStatus.NOT_FOUND, "Document not found.")
        return self._json(HTTPStatus.OK, {"deleted": True})

    def _upload(self):
        try:
            content_type = self.headers.get("Content-Type", "")
            if not content_type.lower().startswith("multipart/form-data;"):
                return self._error(
                    HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                    "Upload a PDF using multipart/form-data."
                )
            body = self._read_body()
            envelope = (
                f"Content-Type: {content_type}\r\n"
                "MIME-Version: 1.0\r\n\r\n"
            ).encode("ascii") + body
            message = BytesParser(policy=policy.default).parsebytes(envelope)
            upload = next(
                (
                    part for part in message.iter_parts()
                    if part.get_filename()
                ),
                None
            )
            if upload is None:
                return self._error(HTTPStatus.BAD_REQUEST, "No PDF file was provided.")
            document = self.service.ingest_pdf(
                upload.get_filename(),
                upload.get_payload(decode=True) or b""
            )
            return self._json(HTTPStatus.CREATED, {"document": document})
        except PayloadTooLargeError as error:
            return self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, str(error))
        except ValueError as error:
            return self._error(HTTPStatus.BAD_REQUEST, str(error))
        except Exception as error:
            LOGGER.exception("Upload processing failed")
            return self._error(
                HTTPStatus.UNPROCESSABLE_ENTITY,
                str(error) or "The PDF could not be processed."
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
