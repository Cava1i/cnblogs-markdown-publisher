from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import default_user_data_dir
from .post import POST_TYPE_BLOG_POST, normalize_post_type


ASSOCIATIONS_FILE_NAME = "post-associations.json"


@dataclass(frozen=True)
class PostAssociation:
    source_path: Path
    post_id: int
    title: str
    post_type: int
    saved_sha256: str
    current_sha256: str | None = None

    @property
    def content_matches(self) -> bool:
        return self.current_sha256 is not None and self.current_sha256 == self.saved_sha256


@dataclass
class PostAssociationStore:
    path: Path
    entries: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> "PostAssociationStore":
        store_path = (path or default_associations_path()).resolve()
        if not store_path.exists():
            return cls(store_path)
        try:
            payload = json.loads(store_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls(store_path)
        entries = payload.get("posts", {}) if isinstance(payload, dict) else {}
        if not isinstance(entries, dict):
            entries = {}
        valid_entries = {
            str(key): value
            for key, value in entries.items()
            if isinstance(value, dict)
            and value.get("post_id") is not None
            and isinstance(value.get("sha256"), str)
        }
        return cls(store_path, valid_entries)

    def lookup(
        self,
        source_path: Path,
        *,
        post_type: int | str = POST_TYPE_BLOG_POST,
    ) -> PostAssociation | None:
        normalized_post_type = normalize_post_type(post_type)
        key = self._key(source_path, normalized_post_type)
        entry = self.entries.get(key)
        if entry is None:
            legacy_key = self._legacy_key(source_path)
            if normalized_post_type != POST_TYPE_BLOG_POST or key == legacy_key:
                return None
            entry = self.entries.get(legacy_key)
            key = legacy_key
        if entry is None:
            return None
        try:
            post_id = int(entry["post_id"])
        except (TypeError, ValueError):
            return None
        try:
            entry_post_type = normalize_post_type(entry.get("post_type", POST_TYPE_BLOG_POST))
        except ValueError:
            return None
        if entry_post_type != normalized_post_type:
            return None
        current_sha256 = _file_sha256(source_path) if source_path.exists() else None
        return PostAssociation(
            source_path=source_path.resolve(),
            post_id=post_id,
            title=str(entry.get("title") or ""),
            post_type=entry_post_type,
            saved_sha256=str(entry["sha256"]),
            current_sha256=current_sha256,
        )

    def remember(
        self,
        source_path: Path,
        *,
        post_id: int,
        title: str,
        post_type: int | str = POST_TYPE_BLOG_POST,
    ) -> None:
        if post_id <= 0:
            return
        normalized_post_type = normalize_post_type(post_type)
        self.entries[self._key(source_path, normalized_post_type)] = {
            "source_path": str(source_path.resolve()),
            "post_id": post_id,
            "title": title,
            "post_type": normalized_post_type,
            "sha256": _file_sha256(source_path) if source_path.exists() else "",
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self.save()

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_suffix(".tmp")
        payload: dict[str, Any] = {"posts": self.entries}
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_path.replace(self.path)
        return self.path

    def _key(self, source_path: Path, post_type: int) -> str:
        legacy_key = self._legacy_key(source_path)
        if post_type == POST_TYPE_BLOG_POST and legacy_key in self.entries:
            return legacy_key
        return f"{legacy_key}#postType={post_type}"

    def _legacy_key(self, source_path: Path) -> str:
        return source_path.resolve().as_posix().casefold()


def default_associations_path() -> Path:
    return default_user_data_dir(create=True) / ASSOCIATIONS_FILE_NAME


def _file_sha256(file_path: Path) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
