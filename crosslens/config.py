import os
from dataclasses import dataclass
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _configured_path(name, default):
    value = os.getenv(name)
    path = Path(value).expanduser() if value else default
    return path if path.is_absolute() else PROJECT_ROOT / path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    processed_dir: Path
    database_path: Path
    ollama_url: str
    llm_model: str
    embedding_model: str
    max_upload_bytes: int
    vision_model: str = "qwen3.5:4b"

    @classmethod
    def from_environment(cls):
        data_dir = _configured_path(
            "CROSSLENS_DATA_DIR",
            PROJECT_ROOT / "data"
        )
        processed_dir = _configured_path(
            "CROSSLENS_PROCESSED_DIR",
            data_dir / "processed_documents"
        )
        database_path = _configured_path(
            "CROSSLENS_DATABASE",
            data_dir / "crosslens.sqlite3"
        )
        try:
            max_upload_bytes = int(
                os.getenv("CROSSLENS_MAX_UPLOAD_BYTES", str(50 * 1024 * 1024))
            )
        except ValueError as error:
            raise ValueError("CROSSLENS_MAX_UPLOAD_BYTES must be an integer") from error
        if max_upload_bytes <= 0:
            raise ValueError("CROSSLENS_MAX_UPLOAD_BYTES must be positive")

        return cls(
            data_dir=data_dir,
            processed_dir=processed_dir,
            database_path=database_path,
            ollama_url=os.getenv(
                "OLLAMA_BASE_URL",
                "http://localhost:11434"
            ).rstrip("/"),
            llm_model=os.getenv("OLLAMA_MODEL", "qwen3.5:4b"),
            embedding_model=os.getenv(
                "OLLAMA_EMBEDDING_MODEL",
                "nomic-embed-text"
            ),
            max_upload_bytes=max_upload_bytes,
            vision_model=os.getenv("OLLAMA_VISION_MODEL") or os.getenv("OLLAMA_MODEL", "qwen3.5:4b")
        )
