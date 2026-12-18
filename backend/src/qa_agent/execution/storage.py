import hashlib
import re
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel

from qa_agent.persistence.execution_models import Artifact

FILES = {
    "screenshot": ("screenshot.png", "image/png", 4 * 1024 * 1024),
    "trace": ("trace.zip", "application/zip", 12 * 1024 * 1024),
    "console": ("console.json", "application/json", 128 * 1024),
}


class SavedArtifact(BaseModel):
    kind: str
    storage_key: str
    media_type: str
    byte_size: int
    checksum: str


class EvidenceStorage:
    def __init__(self, root: Path):
        self.root = root.resolve()

    def path(self, key: str) -> Path:
        if re.fullmatch(r"[0-9a-f]{32}", key) is None:
            raise ValueError("Invalid storage key")
        return self.root / key

    def store(self, kind: str, path: Path) -> SavedArtifact:
        _, media_type, cap = FILES[kind]
        with path.open("rb") as source:
            data = source.read(cap + 1)
        if not data or len(data) > cap:
            raise ValueError("Evidence is empty or exceeds its size limit")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        key = uuid4().hex
        target = self.path(key)
        with target.open("xb") as output:
            output.write(data)
        return SavedArtifact(
            kind=kind,
            storage_key=key,
            media_type=media_type,
            byte_size=len(data),
            checksum=hashlib.sha256(data).hexdigest(),
        )

    def content_path(self, artifact: Artifact) -> Path:
        return self.path(artifact.storage_key)
