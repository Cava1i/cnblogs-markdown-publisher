from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


MANIFEST_FILE_NAME = "upload-manifest.json"


@dataclass
class UploadManifest:
    bundle_dir: Path
    entries: dict[str, dict[str, str]] = field(default_factory=dict)

    @classmethod
    def load(cls, bundle_dir: Path) -> "UploadManifest":
        bundle_dir = bundle_dir.resolve()
        path = bundle_dir / MANIFEST_FILE_NAME
        if not path.exists():
            return cls(bundle_dir)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls(bundle_dir)
        entries = payload.get("images", {}) if isinstance(payload, dict) else {}
        if not isinstance(entries, dict):
            entries = {}
        valid_entries = {
            str(key): value
            for key, value in entries.items()
            if isinstance(value, dict)
            and isinstance(value.get("sha256"), str)
            and isinstance(value.get("url"), str)
        }
        return cls(bundle_dir, valid_entries)

    def lookup(self, image_path: Path) -> str | None:
        if not image_path.exists():
            return None
        current_sha256 = _file_sha256(image_path)
        entry = self.entries.get(self._key(image_path))
        if entry is not None and entry["sha256"] == current_sha256:
            return entry["url"]
        for entry in self.entries.values():
            if entry["sha256"] == current_sha256:
                return entry["url"]
        return None

    def remember(self, image_path: Path, url: str) -> None:
        self.entries[self._key(image_path)] = {
            "sha256": _file_sha256(image_path),
            "url": url,
        }
        self.save()

    def forget(self, image_path: Path) -> bool:
        key = self._key(image_path)
        if key not in self.entries:
            return False
        del self.entries[key]
        self.save()
        return True

    def save(self) -> Path:
        self.bundle_dir.mkdir(parents=True, exist_ok=True)
        path = self.bundle_dir / MANIFEST_FILE_NAME
        temp_path = path.with_suffix(".tmp")
        payload: dict[str, Any] = {"images": self.entries}
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_path.replace(path)
        return path

    def _key(self, image_path: Path) -> str:
        resolved = image_path.resolve()
        try:
            return resolved.relative_to(self.bundle_dir).as_posix()
        except ValueError:
            return resolved.as_posix()


def _file_sha256(file_path: Path) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
