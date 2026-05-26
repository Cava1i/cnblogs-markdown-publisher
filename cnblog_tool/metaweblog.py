from __future__ import annotations

import mimetypes
import time
import xmlrpc.client
from pathlib import Path
from typing import Callable

from .config import BlogConnectionInfo


class MetaWeblogClient:
    def __init__(self, config: BlogConnectionInfo) -> None:
        self.config = config
        self.proxy = xmlrpc.client.ServerProxy(config.metaweblog_url)

    def new_media_object(self, file_path: Path) -> str:
        mime_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        payload = {
            "name": file_path.name,
            "type": mime_type,
            "bits": xmlrpc.client.Binary(file_path.read_bytes()),
        }
        response = self.proxy.metaWeblog.newMediaObject(
            self.config.blog_id,
            self.config.username,
            self.config.access_token,
            payload,
        )
        return response.get("url") or response.get("URL")


def upload_with_retry(
    file_path: Path,
    client: MetaWeblogClient,
    retries: int = 3,
    retry_on: Callable[[Exception], bool] | None = None,
) -> str:
    last_error: Exception | None = None
    for attempt in range(1, retries + 2):
        try:
            return client.new_media_object(file_path)
        except Exception as exc:  # pragma: no cover - exercised against real API.
            last_error = exc
            if attempt > retries or (retry_on is not None and not retry_on(exc)):
                break
            print(f"上传失败，正在重试 {attempt}，异常：{exc}")
            time.sleep(min(attempt, 3))
    raise RuntimeError(f"上传失败,异常：{last_error}") from last_error
