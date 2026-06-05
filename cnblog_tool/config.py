from __future__ import annotations

import base64
import ctypes
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from ctypes import wintypes

from .tea import decrypt


CONFIG_FILE_NAME = "config.json"
APP_DATA_DIR_NAME = "cnblogs-markdown-publisher"
ENCRYPT_KEY = bytes([21, 52, 33, 78, 52, 45])
DPAPI_PREFIX = "dpapi:"
CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


@dataclass
class BlogConnectionInfo:
    blog_url: str
    metaweblog_url: str
    blog_id: str
    username: str
    password: str
    api_token: str = ""
    image_workers: int = 4

    @classmethod
    def from_credentials(
        cls,
        blog_id: str,
        username: str,
        password: str,
        api_token: str | None = None,
        image_workers: int = 4,
    ) -> "BlogConnectionInfo":
        access_token = password if api_token is None else api_token
        return cls(
            blog_url=f"https://www.cnblogs.com/{blog_id}",
            metaweblog_url=f"https://rpc.cnblogs.com/metaweblog/{blog_id}",
            blog_id=blog_id,
            username=username,
            password=password,
            api_token=access_token,
            image_workers=_normalize_image_workers(image_workers),
        )

    @classmethod
    def from_json(cls, payload: dict[str, Any]) -> "BlogConnectionInfo":
        image_workers = payload.get("ImageUploadWorkers") or payload.get("image_workers", 4)
        access_token = payload.get("AccessToken") or payload.get("access_token", "")
        return cls(
            blog_url=payload.get("BlogUrl") or payload.get("blog_url", ""),
            metaweblog_url=payload.get("MetaWeblogUrl")
            or payload.get("metaweblog_url", ""),
            blog_id=payload.get("BlogId") or payload.get("blog_id", ""),
            username=payload.get("Username") or payload.get("username", ""),
            password=payload.get("Password") or payload.get("password") or access_token,
            api_token=payload.get("ApiToken") or payload.get("api_token") or access_token,
            image_workers=_normalize_image_workers(image_workers),
        )

    def to_json(self) -> dict[str, str | int]:
        return {
            "BlogUrl": self.blog_url,
            "MetaWeblogUrl": self.metaweblog_url,
            "BlogId": self.blog_id,
            "Username": self.username,
            "AccessToken": self.access_token,
            "ImageUploadWorkers": _normalize_image_workers(self.image_workers),
        }

    @property
    def access_token(self) -> str:
        return self.api_token or self.password

    @property
    def has_metaweblog_credentials(self) -> bool:
        return bool(self.blog_id and self.username and self.access_token)


def default_user_data_dir(*, create: bool = False) -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        base_dir = Path(appdata)
    elif os.name == "nt":
        base_dir = Path.home() / "AppData" / "Roaming"
    else:
        base_dir = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    data_dir = base_dir / APP_DATA_DIR_NAME
    if create:
        data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def default_config_path(*, create_parent: bool = False) -> Path:
    return default_user_data_dir(create=create_parent) / CONFIG_FILE_NAME


def save_config(config: BlogConnectionInfo, path: Path | None = None) -> Path:
    config_path = path or default_config_path(create_parent=True)
    encrypted_access_token = encrypt_secret(config.access_token) if config.access_token else ""
    payload = BlogConnectionInfo(
        config.blog_url,
        config.metaweblog_url,
        config.blog_id,
        config.username,
        encrypted_access_token,
        encrypted_access_token,
        _normalize_image_workers(config.image_workers),
    ).to_json()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return config_path


def load_config(path: Path | None = None) -> BlogConnectionInfo:
    config_path = path or default_config_path(create_parent=True)
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    config = BlogConnectionInfo.from_json(payload)
    password = decrypt_secret(config.password) if config.password else ""
    api_token = decrypt_secret(config.api_token) if config.api_token else ""
    if password and not api_token:
        api_token = password
    if api_token and not password:
        password = api_token
    loaded = BlogConnectionInfo(
        config.blog_url,
        config.metaweblog_url,
        config.blog_id,
        config.username,
        password,
        api_token,
        _normalize_image_workers(config.image_workers),
    )
    if "AccessToken" not in payload or _is_legacy_secret(config.password) or _is_legacy_secret(config.api_token):
        save_config(loaded, config_path)
    return loaded


def reset_config(path: Path | None = None) -> None:
    config_path = path or default_config_path(create_parent=True)
    if config_path.exists():
        config_path.unlink()


def save_api_token(api_token: str, path: Path | None = None) -> Path:
    config = _load_config_or_empty(path)
    config.api_token = api_token
    config.password = api_token
    return save_config(config, path)


def save_metaweblog_token(password: str, path: Path | None = None) -> Path:
    config = _load_config_or_empty(path)
    config.password = password
    config.api_token = password
    return save_config(config, path)


def save_image_workers(image_workers: int, path: Path | None = None) -> Path:
    config = _load_config_or_empty(path)
    config.image_workers = _normalize_image_workers(image_workers)
    return save_config(config, path)


def save_connection_settings(
    *,
    blog_id: str | None = None,
    username: str | None = None,
    token: str | None = None,
    password: str | None = None,
    api_token: str | None = None,
    image_workers: int | None = None,
    path: Path | None = None,
) -> Path:
    config = _load_config_or_empty(path)
    if blog_id is not None:
        config.blog_id = blog_id.strip()
        config.blog_url = f"https://www.cnblogs.com/{config.blog_id}" if config.blog_id else ""
        config.metaweblog_url = f"https://rpc.cnblogs.com/metaweblog/{config.blog_id}" if config.blog_id else ""
    if username is not None:
        config.username = username.strip()
    access_token = token
    if access_token is None and api_token is not None:
        access_token = api_token
    if access_token is None and password is not None:
        access_token = password
    if access_token is not None:
        config.password = access_token
        config.api_token = access_token
    if image_workers is not None:
        config.image_workers = _normalize_image_workers(image_workers)
    return save_config(config, path)


def _load_config_or_empty(path: Path | None = None) -> BlogConnectionInfo:
    try:
        return load_config(path)
    except FileNotFoundError:
        return BlogConnectionInfo("", "", "", "", "")


def _normalize_image_workers(value: Any) -> int:
    try:
        workers = int(value)
    except (TypeError, ValueError):
        return 4
    return max(1, min(workers, 8))


def encrypt_secret(value: str) -> str:
    protected = _protect_with_dpapi(value.encode("utf-8"))
    return DPAPI_PREFIX + base64.b64encode(protected).decode("ascii")


def decrypt_secret(value: str) -> str:
    if value.startswith(DPAPI_PREFIX):
        protected = base64.b64decode(value[len(DPAPI_PREFIX) :])
        return _unprotect_with_dpapi(protected).decode("utf-8")
    encrypted = base64.b64decode(value)
    return decrypt(encrypted, ENCRYPT_KEY).decode("utf-8")


def _is_legacy_secret(value: str) -> bool:
    return bool(value) and not value.startswith(DPAPI_PREFIX)


def _protect_with_dpapi(value: bytes) -> bytes:
    crypt32, kernel32 = _windows_crypto_apis()
    input_blob, input_buffer = _make_blob(value)
    output_blob = _DataBlob()
    if not crypt32.CryptProtectData(
        ctypes.byref(input_blob),
        "cnblogs-markdown-publisher credentials",
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(output_blob),
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        kernel32.LocalFree(output_blob.pbData)
        del input_buffer


def _unprotect_with_dpapi(value: bytes) -> bytes:
    crypt32, kernel32 = _windows_crypto_apis()
    input_blob, input_buffer = _make_blob(value)
    output_blob = _DataBlob()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(input_blob),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(output_blob),
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        kernel32.LocalFree(output_blob.pbData)
        del input_buffer


def _windows_crypto_apis() -> tuple[Any, Any]:
    if os.name != "nt":
        raise RuntimeError("系统凭据保护仅支持 Windows，请在 Windows 上保存配置。")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    return crypt32, kernel32


def _make_blob(value: bytes) -> tuple[_DataBlob, Any]:
    buffer = ctypes.create_string_buffer(value)
    blob = _DataBlob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    return blob, buffer
