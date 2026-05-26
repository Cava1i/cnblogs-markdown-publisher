from __future__ import annotations

import json
import mimetypes
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .markdown import detect_text_encoding


BLOG_BACKEND_API = "https://write.cnblogs.com/api"
OPENAPI_API = "https://api.cnblogs.com/api"
MARKDOWN_EXTENSIONS = {".md", ".mkd", ".markdown"}
HTML_EXTENSIONS = {".htm", ".html"}
POST_TYPE_BLOG_POST = 1
POST_TYPE_ARTICLE = 2
POST_TYPE_ALIASES = {
    "1": POST_TYPE_BLOG_POST,
    "blogpost": POST_TYPE_BLOG_POST,
    "blog_post": POST_TYPE_BLOG_POST,
    "post": POST_TYPE_BLOG_POST,
    "posts": POST_TYPE_BLOG_POST,
    "suibi": POST_TYPE_BLOG_POST,
    "随笔": POST_TYPE_BLOG_POST,
    "2": POST_TYPE_ARTICLE,
    "article": POST_TYPE_ARTICLE,
    "articles": POST_TYPE_ARTICLE,
    "wenzhang": POST_TYPE_ARTICLE,
    "文章": POST_TYPE_ARTICLE,
}
POST_SETTING_FIELDS = {
    "accessPermission",
    "description",
    "displayOnHomePage",
    "entryName",
    "featuredImage",
    "inSiteCandidate",
    "inSiteHome",
    "isAllowComments",
    "isPinned",
    "password",
    "siteCategoryId",
}


class CnblogsApiError(RuntimeError):
    """Raised when the cnblogs backend API rejects a request."""


IMAGE_UPLOAD_QUOTA_PHRASES = (
    "1天只能上传",
    "一天只能上传",
    "每天只能上传",
    "上传 500 张图片",
    "上传 1000 张图片",
)
UNSUPPORTED_IMAGE_PHRASES = (
    "只能上传图片文件",
    "无效的图片",
    "invalid image",
)


def is_image_upload_quota_error(error: BaseException) -> bool:
    text = str(error).lower()
    return "http 403" in text and any(phrase.lower() in text for phrase in IMAGE_UPLOAD_QUOTA_PHRASES)


def is_unsupported_image_upload_error(error: BaseException) -> bool:
    text = str(error).lower()
    return any(phrase.lower() in text for phrase in UNSUPPORTED_IMAGE_PHRASES)


def is_non_retryable_image_upload_error(error: BaseException) -> bool:
    return is_image_upload_quota_error(error) or is_unsupported_image_upload_error(error)


def describe_image_upload_failure(file_path: Path, error: BaseException) -> str:
    if is_image_upload_quota_error(error):
        return (
            "博客园当天图片上传额度已用完，软件已停止后续图片上传。"
            "已经成功上传并写入 upload-manifest.json 的图片，下次会自动复用；"
            "请等额度恢复后再继续上传。"
        )
    if is_unsupported_image_upload_error(error):
        if file_path.suffix.casefold() == ".webp":
            return (
                f"博客园接口未接受 WebP 图片：{file_path.name}。"
                "请先把这张图转换为 PNG/JPG，或删除/替换 Markdown 中对应图片后再上传。"
            )
        return (
            f"博客园接口认为这不是可上传图片：{file_path.name}。"
            "请检查文件是否损坏、扩展名是否和真实图片格式一致。"
        )
    return f"{file_path.name} 上传失败：{error}"


@dataclass(frozen=True)
class PostCategory:
    category_id: int
    title: str
    display_name: str


@dataclass(frozen=True)
class PostTag:
    tag_id: int
    name: str


@dataclass(frozen=True)
class PostSummary:
    post_id: int
    title: str
    is_published: bool = False
    is_draft: bool = False
    post_type: int = POST_TYPE_BLOG_POST

    @property
    def status_text(self) -> str:
        if self.is_published:
            return "已发布"
        if self.is_draft:
            return "草稿"
        return "未发布"

    @property
    def type_text(self) -> str:
        return post_type_label(self.post_type)


@dataclass(frozen=True)
class PostListResult:
    items: list[PostSummary]
    total_count: int
    page_index: int
    page_size: int


class CnblogsPostClient:
    def __init__(
        self,
        token: str,
        *,
        base_url: str = BLOG_BACKEND_API,
        opener: Callable[..., Any] | None = None,
        timeout: int = 30,
    ) -> None:
        self.token = token
        self.base_url = base_url.rstrip("/")
        self.opener = opener or urllib.request.urlopen
        self.timeout = timeout

    def get_post(self, post_id: int) -> dict[str, Any]:
        response = self._request("GET", f"/posts/{post_id}")
        return _extract_post(response)

    def get_template(self) -> dict[str, Any]:
        return self.get_post(-1)

    def update(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/posts", payload)

    def list_posts(
        self,
        *,
        page_index: int = 1,
        page_size: int = 20,
        category_id: int | None = None,
        search: str = "",
        post_type: int | str = POST_TYPE_BLOG_POST,
    ) -> PostListResult:
        normalized_post_type = normalize_post_type(post_type)
        query = urllib.parse.urlencode(
            {
                "t": str(normalized_post_type),
                "p": str(page_index),
                "s": str(page_size),
                "search": search,
                "cid": "" if category_id is None else str(category_id),
            }
        )
        response = self._request("GET", f"/posts/list?{query}")
        return parse_post_list(response, default_post_type=normalized_post_type)

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            method=method,
        )
        request.add_header("Accept", "application/json")
        request.add_header("Authorization", f"Bearer {self.token}")
        if len(self.token) == 64:
            request.add_header("Authorization-Type", "pat")
        if data is not None:
            request.add_header("Content-Type", "application/json")

        try:
            response = self.opener(request, timeout=self.timeout)
            body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise CnblogsApiError(f"HTTP {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise CnblogsApiError(str(exc.reason)) from exc

        if not body:
            return {}
        try:
            return json.loads(body)
        except json.JSONDecodeError as exc:
            raise CnblogsApiError(f"Invalid JSON response: {body}") from exc


class CnblogsCategoryClient:
    def __init__(
        self,
        token: str,
        *,
        base_url: str = BLOG_BACKEND_API,
        opener: Callable[..., Any] | None = None,
        timeout: int = 30,
    ) -> None:
        self.token = token
        self.base_url = base_url.rstrip("/")
        self.opener = opener or urllib.request.urlopen
        self.timeout = timeout

    def get_categories(self, post_type: int | str = POST_TYPE_BLOG_POST) -> list[PostCategory]:
        normalized_post_type = normalize_post_type(post_type)
        response = self._request("GET", f"/v2/blog-category-types/{normalized_post_type}/categories")
        return flatten_categories(response)

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            method=method,
        )
        request.add_header("Accept", "application/json")
        request.add_header("Authorization", f"Bearer {self.token}")
        if len(self.token) == 64:
            request.add_header("Authorization-Type", "pat")
        if data is not None:
            request.add_header("Content-Type", "application/json")

        try:
            response = self.opener(request, timeout=self.timeout)
            body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise CnblogsApiError(f"HTTP {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise CnblogsApiError(str(exc.reason)) from exc

        if not body:
            return {}
        try:
            return json.loads(body)
        except json.JSONDecodeError as exc:
            raise CnblogsApiError(f"Invalid JSON response: {body}") from exc


class CnblogsImageClient:
    def __init__(
        self,
        token: str,
        *,
        base_url: str = BLOG_BACKEND_API,
        opener: Callable[..., Any] | None = None,
        timeout: int = 30,
    ) -> None:
        self.token = token
        self.base_url = base_url.rstrip("/")
        self.opener = opener or urllib.request.urlopen
        self.timeout = timeout

    def new_media_object(self, file_path: Path) -> str:
        return self.upload_image(file_path)

    def upload_image(self, file_path: Path) -> str:
        if not file_path.exists():
            raise FileNotFoundError(f"文件不存在：{file_path}")
        if not file_path.is_file():
            raise ValueError(f"不是文件：{file_path}")

        boundary = f"----cnblog-tool-{uuid.uuid4().hex}"
        mime_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        filename = _safe_multipart_filename(file_path.name)
        data = b"".join(
            [
                f"--{boundary}\r\n".encode("utf-8"),
                (
                    'Content-Disposition: form-data; name="image"; '
                    f'filename="{filename}"\r\n'
                ).encode("utf-8"),
                f"Content-Type: {mime_type}\r\n\r\n".encode("utf-8"),
                file_path.read_bytes(),
                b"\r\n",
                f"--{boundary}--\r\n".encode("utf-8"),
            ]
        )
        request = urllib.request.Request(
            f"{self.base_url}/posts/body/images",
            data=data,
            method="POST",
        )
        request.add_header("Accept", "application/json, text/plain, */*")
        request.add_header("Authorization", f"Bearer {self.token}")
        if len(self.token) == 64:
            request.add_header("Authorization-Type", "pat")
        request.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")

        try:
            response = self.opener(request, timeout=self.timeout)
            body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise CnblogsApiError(f"HTTP {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise CnblogsApiError(str(exc.reason)) from exc

        return _extract_image_url(body)


class CnblogsTagClient:
    def __init__(
        self,
        token: str,
        *,
        base_url: str = BLOG_BACKEND_API,
        opener: Callable[..., Any] | None = None,
        timeout: int = 30,
    ) -> None:
        self.token = token
        self.base_url = base_url.rstrip("/")
        self.opener = opener or urllib.request.urlopen
        self.timeout = timeout

    def get_tags(self) -> list[PostTag]:
        response = self._request("GET", "/tags/list")
        return flatten_tags(response)

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            method=method,
        )
        request.add_header("Accept", "application/json")
        request.add_header("Authorization", f"Bearer {self.token}")
        if len(self.token) == 64:
            request.add_header("Authorization-Type", "pat")
        if data is not None:
            request.add_header("Content-Type", "application/json")

        try:
            response = self.opener(request, timeout=self.timeout)
            body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise CnblogsApiError(f"HTTP {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise CnblogsApiError(str(exc.reason)) from exc

        if not body:
            return {}
        try:
            return json.loads(body)
        except json.JSONDecodeError as exc:
            raise CnblogsApiError(f"Invalid JSON response: {body}") from exc


def flatten_categories(payload: Any) -> list[PostCategory]:
    raw_categories = payload.get("categories", []) if isinstance(payload, dict) else payload
    categories: list[PostCategory] = []

    def visit(items: Any, parents: list[str]) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_id = item.get("categoryId")
            if raw_id is None:
                raw_id = item.get("id")
            if raw_id is None:
                continue
            try:
                category_id = int(raw_id)
            except (TypeError, ValueError):
                continue

            title = str(
                item.get("title")
                or item.get("name")
                or item.get("categoryName")
                or category_id
            )
            path_parts = [*parents, title]
            categories.append(
                PostCategory(
                    category_id=category_id,
                    title=title,
                    display_name=" / ".join(path_parts),
                )
            )
            visit(item.get("children") or item.get("childCategories") or [], path_parts)

    visit(raw_categories, [])
    return categories


def flatten_tags(payload: Any) -> list[PostTag]:
    raw_tags = payload.get("tags", []) if isinstance(payload, dict) else payload
    tags: list[PostTag] = []
    if not isinstance(raw_tags, list):
        return tags
    for item in raw_tags:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id")
        if raw_id is None:
            raw_id = item.get("tagId")
        name = item.get("name") or item.get("tagName")
        if raw_id is None or not name:
            continue
        try:
            tag_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        tags.append(PostTag(tag_id=tag_id, name=str(name)))
    return tags


def parse_post_list(
    payload: Any,
    *,
    default_post_type: int | str = POST_TYPE_BLOG_POST,
) -> PostListResult:
    raw_items = payload.get("postList", []) if isinstance(payload, dict) else []
    items: list[PostSummary] = []
    normalized_default_post_type = normalize_post_type(default_post_type)
    if isinstance(raw_items, list):
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            raw_id = item.get("id")
            if raw_id is None:
                raw_id = item.get("postId")
            if raw_id is None:
                continue
            try:
                post_id = int(raw_id)
            except (TypeError, ValueError):
                continue
            items.append(
                PostSummary(
                    post_id=post_id,
                    title=str(item.get("title") or post_id),
                    is_published=bool(item.get("isPublished")),
                    is_draft=bool(item.get("isDraft")),
                    post_type=_post_type_from_payload(item, normalized_default_post_type),
                )
            )
    return PostListResult(
        items=items,
        total_count=_int_from_payload(payload, "postsCount", len(items)),
        page_index=_int_from_payload(payload, "pageIndex", 1),
        page_size=_int_from_payload(payload, "pageSize", len(items)),
    )


def build_post_payload(
    file_path: Path,
    *,
    title: str | None = None,
    post_id: int = -1,
    category_ids: list[int] | None = None,
    tag_names: list[str] | None = None,
    publish: bool | None = None,
    post_settings: dict[str, Any] | None = None,
    base_post: dict[str, Any] | None = None,
    post_type: int | str = POST_TYPE_BLOG_POST,
) -> dict[str, Any]:
    if not file_path.exists():
        raise FileNotFoundError(f"文件不存在：{file_path}")

    suffix = file_path.suffix.lower()
    if suffix not in MARKDOWN_EXTENSIONS | HTML_EXTENSIONS:
        raise ValueError("格式错误，只支持 Markdown 或 html 文件")

    content = file_path.read_text(encoding=detect_text_encoding(file_path))
    if content == "":
        raise ValueError("博文内容不能为空")

    payload = default_post_payload()
    if base_post:
        payload.update(base_post)
    target_post_type = normalize_post_type(post_type)
    current_post_type = _post_type_from_payload(payload, POST_TYPE_BLOG_POST)

    payload["id"] = post_id
    payload["title"] = title or _default_title(file_path, payload)
    payload["postBody"] = content
    payload["isMarkdown"] = suffix in MARKDOWN_EXTENSIONS
    payload["postType"] = target_post_type
    payload["changePostType"] = current_post_type != target_post_type
    payload.setdefault("categoryIds", [])
    if category_ids is not None:
        payload["categoryIds"] = category_ids
    if tag_names is not None:
        payload["tags"] = tag_names
    if post_settings:
        unknown_fields = sorted(set(post_settings) - POST_SETTING_FIELDS)
        if unknown_fields:
            raise ValueError(f"不支持的博文设置字段：{', '.join(unknown_fields)}")
        payload.update(post_settings)

    if publish is True:
        payload["isDraft"] = False
        payload["isPublished"] = True
    elif publish is False or post_id < 0:
        payload["isDraft"] = True
        payload["isPublished"] = False

    return payload


def default_post_payload() -> dict[str, Any]:
    return {
        "id": -1,
        "author": "",
        "autoDesc": "",
        "blogId": -1,
        "blogTeamIds": [],
        "canChangeCreatedTime": False,
        "categoryIds": [],
        "changeCreatedTime": False,
        "changePostType": False,
        "description": "",
        "featuredImage": "",
        "displayOnHomePage": True,
        "entryName": "",
        "inSiteCandidate": False,
        "inSiteHome": False,
        "includeInMainSyndication": False,
        "ip": "",
        "isAllowComments": True,
        "isDraft": True,
        "isMarkdown": True,
        "isOnlyForRegisterUser": False,
        "isPinned": False,
        "isPublished": False,
        "isUpdateDateAdded": False,
        "password": "",
        "postBody": "",
        "postType": 1,
        "accessPermission": 0,
        "removeScript": True,
        "tags": [],
        "title": "",
    }


def normalize_post_type(value: int | str | None) -> int:
    if value is None:
        return POST_TYPE_BLOG_POST
    if isinstance(value, int) and not isinstance(value, bool):
        if value in {POST_TYPE_BLOG_POST, POST_TYPE_ARTICLE}:
            return value
        raise ValueError("发布类型必须是 随笔/BlogPost 或 文章/Article")

    normalized = str(value).strip().replace("-", "_").casefold()
    if normalized == "":
        return POST_TYPE_BLOG_POST
    try:
        numeric_value = int(normalized)
    except ValueError:
        numeric_value = None
    if numeric_value in {POST_TYPE_BLOG_POST, POST_TYPE_ARTICLE}:
        return numeric_value
    if normalized in POST_TYPE_ALIASES:
        return POST_TYPE_ALIASES[normalized]
    raise ValueError("发布类型必须是 随笔/BlogPost 或 文章/Article")


def post_type_label(post_type: int | str | None) -> str:
    return "文章" if normalize_post_type(post_type) == POST_TYPE_ARTICLE else "随笔"


def _post_type_from_payload(payload: dict[str, Any], default: int) -> int:
    for key in ("postType", "PostType"):
        if key in payload:
            try:
                return normalize_post_type(payload.get(key))
            except ValueError:
                return default
    return default


def parse_category_ids(value: str | None) -> list[int] | None:
    if value is None or value.strip() == "":
        return None
    try:
        return [int(item.strip()) for item in value.split(",") if item.strip()]
    except ValueError as exc:
        raise ValueError("分类 ID 必须是以英文逗号分隔的整数") from exc


def parse_tag_names(value: str | None) -> list[str] | None:
    if value is None or value.strip() == "":
        return None
    names = [item.strip() for item in value.split(",") if item.strip()]
    too_long = [name for name in names if len(name) > 50]
    if too_long:
        raise ValueError("标签长度不能超过 50 个字符")

    unique_names: list[str] = []
    seen: set[str] = set()
    for name in names:
        key = name.casefold()
        if key not in seen:
            seen.add(key)
            unique_names.append(name)
    return unique_names or None


def _default_title(file_path: Path, payload: dict[str, Any]) -> str:
    current_title = str(payload.get("title") or "").strip()
    current_id = int(payload.get("id") or -1)
    if current_id > 0 and current_title:
        return current_title
    return file_path.stem


def _extract_post(response: dict[str, Any]) -> dict[str, Any]:
    post = response.get("blogPost") or response.get("post") or response
    if not isinstance(post, dict):
        raise CnblogsApiError("Invalid post response")
    return post


def _int_from_payload(payload: Any, key: str, default: int) -> int:
    if not isinstance(payload, dict):
        return default
    try:
        return int(payload.get(key, default))
    except (TypeError, ValueError):
        return default


def _extract_image_url(body: str) -> str:
    body = body.strip()
    if not body:
        raise CnblogsApiError("Empty image upload response")
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return body.strip('"')

    if isinstance(payload, str):
        return payload
    if isinstance(payload, dict):
        for key in ("url", "URL", "imageUrl", "image_url", "src"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value
    raise CnblogsApiError(f"Invalid image upload response: {body}")


def _safe_multipart_filename(file_name: str) -> str:
    return file_name.replace("\\", "_").replace('"', "_")
