from __future__ import annotations

import hashlib
import json
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote

from .associations import PostAssociationStore
from .bundle import UploadBundle, default_upload_root, prepare_upload_bundle, remove_bundle_image
from .config import default_config_path, load_config, reset_config, save_connection_settings
from .manifest import UploadManifest
from .markdown import process_markdown_file
from .metaweblog import MetaWeblogClient
from .post import (
    CnblogsApiError,
    CnblogsCategoryClient,
    CnblogsImageClient,
    CnblogsPostClient,
    CnblogsTagClient,
    build_post_payload,
    describe_image_upload_failure,
    is_image_upload_quota_error,
    is_non_retryable_image_upload_error,
    is_unsupported_image_upload_error,
    normalize_post_type,
    post_type_label,
)


class BridgeFailure(RuntimeError):
    def __init__(self, code: str, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details


_BUNDLES: dict[str, UploadBundle] = {}
_BUNDLE_POST_TYPES: dict[str, int] = {}
_JOBS: dict[str, threading.Event] = {}
_JOB_BUNDLES: dict[str, str] = {}
_JOBS_LOCK = threading.Lock()
_WRITE_LOCK = threading.Lock()


def main() -> int:
    _configure_stdio()
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError as exc:
            _write_json(
                {
                    "id": "",
                    "ok": False,
                    "error": {
                        "code": "VALIDATION_ERROR",
                        "message": f"Invalid JSON request: {exc}",
                    },
                }
            )
            continue

        request_id = str(request.get("id") or "")
        method = str(request.get("method") or "")
        params = request.get("params") or {}
        try:
            data = _dispatch(method, params if isinstance(params, dict) else {})
        except Exception as exc:  # pragma: no cover - exercised through Electron.
            _write_response(request_id, error=_error_from_exception(exc))
        else:
            _write_response(request_id, data=data)
    return 0


def _dispatch(method: str, params: dict[str, Any]) -> Any:
    handlers: dict[str, Callable[[dict[str, Any]], Any]] = {
        "app.getInitialState": _get_initial_state,
        "config.get": lambda _params: _public_config(),
        "config.save": _save_config,
        "config.reset": _reset_config,
        "bundle.prepare": _prepare_markdown,
        "bundle.deleteAssets": _delete_assets,
        "remote.listPosts": _list_posts,
        "remote.listTags": _list_tags,
        "remote.listCategories": _list_categories,
        "publish.start": _start_publish,
        "publish.cancel": _cancel_publish,
    }
    handler = handlers.get(method)
    if handler is None:
        raise BridgeFailure("VALIDATION_ERROR", f"Unknown bridge method: {method}")
    return handler(params)


def _get_initial_state(_params: dict[str, Any]) -> dict[str, Any]:
    return {
        "config": _public_config(),
        "uploadRoot": str(default_upload_root().resolve()),
    }


def _public_config() -> dict[str, Any]:
    try:
        config = load_config()
    except FileNotFoundError:
        return {
            "blogId": "",
            "username": "",
            "hasAccessToken": False,
            "imageWorkers": 4,
            "configPath": str(default_config_path()),
        }
    return {
        "blogId": config.blog_id,
        "username": config.username,
        "hasAccessToken": bool(config.access_token),
        "imageWorkers": config.image_workers,
        "configPath": str(default_config_path()),
    }


def _save_config(params: dict[str, Any]) -> dict[str, Any]:
    access_token = params.get("accessToken")
    if isinstance(access_token, str) and not access_token.strip():
        access_token = None
    image_workers = params.get("imageWorkers")
    save_connection_settings(
        blog_id=_optional_str(params.get("blogId")),
        username=_optional_str(params.get("username")),
        token=_optional_str(access_token),
        image_workers=int(image_workers) if image_workers is not None else None,
    )
    return _public_config()


def _reset_config(_params: dict[str, Any]) -> None:
    reset_config()
    return None


def _prepare_markdown(params: dict[str, Any]) -> dict[str, Any]:
    source_path = _required_path(params.get("path"))
    post_type = _post_type_int(params.get("postType"))
    upload_root = default_upload_root()
    _ensure_no_active_bundle_dir(upload_root.resolve() / source_path.resolve().stem)
    bundle = prepare_upload_bundle(source_path, upload_root)
    bundle_id = uuid.uuid4().hex
    _BUNDLES[bundle_id] = bundle
    _BUNDLE_POST_TYPES[bundle_id] = post_type
    return _serialize_bundle(bundle_id)


def _delete_assets(params: dict[str, Any]) -> dict[str, Any]:
    bundle_id = _required_str(params.get("bundleId"), "bundleId")
    _ensure_bundle_not_publishing(bundle_id)
    bundle = _bundle_for_id(bundle_id)
    asset_ids = params.get("assetIds")
    if not isinstance(asset_ids, list) or not asset_ids:
        raise BridgeFailure("VALIDATION_ERROR", "assetIds must be a non-empty array")

    source_by_asset_id = {
        _asset_id("local", source): source
        for source in bundle.copied_images
    }
    manifest = UploadManifest.load(bundle.bundle_dir)
    for asset_id in asset_ids:
        source = source_by_asset_id.get(str(asset_id))
        if source is None:
            continue
        target_path = remove_bundle_image(bundle, source)
        manifest.forget(target_path)
    return _serialize_bundle(bundle_id)


def _list_posts(params: dict[str, Any]) -> list[dict[str, Any]]:
    config = _load_config_with_token()
    post_type = _post_type_int(params.get("postType"))
    search = str(params.get("search") or "")
    client = CnblogsPostClient(config.access_token)
    page_size = 50
    page_index = 1
    total_count = 0
    posts = []
    while True:
        result = client.list_posts(
            page_index=page_index,
            page_size=page_size,
            search=search,
            post_type=post_type,
        )
        if page_index == 1:
            total_count = result.total_count
        posts.extend(result.items)
        if not result.items or len(result.items) < page_size:
            break
        if total_count > 0 and len(posts) >= total_count:
            break
        page_index += 1
        if page_index > 200:
            raise BridgeFailure(
                "CNBLOGS_API_ERROR",
                "Remote post list exceeded 200 pages; narrow the search and retry.",
            )

    unique = []
    seen_ids: set[int] = set()
    for post in posts:
        if post.post_id in seen_ids:
            continue
        seen_ids.add(post.post_id)
        unique.append(
            {
                "postId": post.post_id,
                "title": post.title,
                "isPublished": post.is_published,
                "isDraft": post.is_draft,
                "postType": _post_type_key(post.post_type),
                "statusText": post.status_text,
                "typeText": post.type_text,
            }
        )
    return unique


def _list_tags(_params: dict[str, Any]) -> list[dict[str, Any]]:
    config = _load_config_with_token()
    tags = CnblogsTagClient(config.access_token).get_tags()
    return [{"tagId": tag.tag_id, "name": tag.name} for tag in tags]


def _list_categories(params: dict[str, Any]) -> list[dict[str, Any]]:
    config = _load_config_with_token()
    post_type = _post_type_int(params.get("postType"))
    categories = CnblogsCategoryClient(config.access_token).get_categories(post_type)
    return [
        {
            "categoryId": category.category_id,
            "title": category.title,
            "displayName": category.display_name,
        }
        for category in categories
    ]


def _start_publish(params: dict[str, Any]) -> dict[str, str]:
    bundle_id = _required_str(params.get("bundleId"), "bundleId")
    _bundle_for_id(bundle_id)
    job_id = uuid.uuid4().hex
    cancel_event = threading.Event()
    with _JOBS_LOCK:
        if bundle_id in _JOB_BUNDLES.values():
            raise BridgeFailure("VALIDATION_ERROR", "Publish is already running for this Markdown bundle")
        _JOBS[job_id] = cancel_event
        _JOB_BUNDLES[job_id] = bundle_id
    thread = threading.Thread(
        target=_run_publish_job,
        args=(job_id, params, cancel_event),
        name=f"electron-publish-{job_id[:8]}",
        daemon=True,
    )
    try:
        thread.start()
    except Exception:
        with _JOBS_LOCK:
            _JOBS.pop(job_id, None)
            _JOB_BUNDLES.pop(job_id, None)
        raise
    return {"jobId": job_id}


def _cancel_publish(params: dict[str, Any]) -> None:
    job_id = _required_str(params.get("jobId"), "jobId")
    with _JOBS_LOCK:
        cancel_event = _JOBS.get(job_id)
    if cancel_event is not None:
        cancel_event.set()
    return None


def _run_publish_job(job_id: str, params: dict[str, Any], cancel_event: threading.Event) -> None:
    try:
        bundle_id = _required_str(params.get("bundleId"), "bundleId")
        bundle = _bundle_for_id(bundle_id)
        post_type = _post_type_int(params.get("postType"))
        title = str(params.get("title") or bundle.source_path.stem)
        post_id = int(params.get("postId") or -1)
        publish = bool(params.get("publish"))
        image_workers = _clamp_int(params.get("imageWorkers"), 1, 8, 4)
        category_ids = _optional_int_list(params.get("categoryIds"))
        tag_names = _optional_str_list(params.get("tagNames"))
        post_settings = params.get("settings")
        if post_settings is not None and not isinstance(post_settings, dict):
            raise BridgeFailure("VALIDATION_ERROR", "settings must be an object")
        if isinstance(post_settings, dict) and post_settings.get("inSiteCandidate") and post_settings.get("inSiteHome"):
            raise BridgeFailure("VALIDATION_ERROR", "inSiteCandidate and inSiteHome cannot both be true")

        _emit_progress(job_id, 5, "Reading config")
        config = _load_config_with_token()

        total_images = len(bundle.copied_images)
        metaweblog_fallback = MetaWeblogClient(config) if config.has_metaweblog_credentials else None
        manifest = UploadManifest.load(bundle.bundle_dir)
        cached_image_urls: dict[Path, str] = {}
        path_asset_ids: dict[Path, list[str]] = {}

        for source, relative_path in bundle.copied_images.items():
            image_path = (bundle.bundle_dir / unquote(relative_path)).resolve()
            path_asset_ids.setdefault(image_path, []).append(_asset_id("local", source))
            cached_url = manifest.lookup(image_path)
            if cached_url is not None:
                cached_image_urls[image_path] = cached_url

        upload_needed = max(total_images - len(cached_image_urls), 0)
        active_workers = min(image_workers, upload_needed or total_images or 1)
        _emit_log(
            job_id,
            f"Image upload plan: reuse {len(cached_image_urls)}, upload {upload_needed}, workers {active_workers}.",
        )

        progress_lock = threading.Lock()
        manifest_lock = threading.Lock()
        fallback_lock = threading.Lock()
        completed_images = 0

        def mark_done() -> int:
            nonlocal completed_images
            with progress_lock:
                completed_images += 1
                done = completed_images
            percent = 10 + round(done * 60 / max(total_images, 1))
            _emit_progress(job_id, percent, "Uploading images")
            return done

        def emit_asset(path: Path, status: str, url: str | None = None) -> None:
            for asset_id in path_asset_ids.get(path.resolve(), []):
                _emit_event(
                    "publish.assetStatus",
                    job_id,
                    {"assetId": asset_id, "status": status, "url": url or ""},
                )

        def upload_image(path: Path) -> str:
            if cancel_event.is_set():
                raise BridgeFailure("CANCELLED", "Publish job was cancelled")

            resolved_path = path.resolve()
            cached_url = cached_image_urls.get(resolved_path)
            if cached_url is not None:
                done = mark_done()
                emit_asset(resolved_path, "uploaded", cached_url)
                _emit_log(job_id, f"Reused uploaded image {done}/{total_images}: {path.name}")
                return cached_url

            emit_asset(resolved_path, "uploading")
            _emit_log(job_id, f"Starting image upload: {path.name}")
            image_client = CnblogsImageClient(config.access_token)
            try:
                url = _upload_with_retry_quiet(
                    resolved_path,
                    image_client,
                    retry_on=lambda exc: not is_non_retryable_image_upload_error(exc),
                )
            except Exception as exc:
                if is_image_upload_quota_error(exc):
                    emit_asset(resolved_path, "failed")
                    raise BridgeFailure("IMAGE_UPLOAD_QUOTA", describe_image_upload_failure(path, exc)) from exc
                if metaweblog_fallback is None:
                    emit_asset(resolved_path, "failed")
                    raise BridgeFailure(_image_error_code(exc), describe_image_upload_failure(path, exc)) from exc
                _emit_log(job_id, f"PAT image upload failed, trying MetaWeblog: {path.name}")
                try:
                    with fallback_lock:
                        url = _upload_with_retry_quiet(
                            resolved_path,
                            metaweblog_fallback,
                            retry_on=lambda fallback_exc: not is_non_retryable_image_upload_error(fallback_exc),
                        )
                except Exception as fallback_exc:
                    emit_asset(resolved_path, "failed")
                    raise BridgeFailure(
                        _image_error_code(fallback_exc),
                        describe_image_upload_failure(path, fallback_exc),
                    ) from fallback_exc

            with manifest_lock:
                manifest.remember(resolved_path, url)
            done = mark_done()
            emit_asset(resolved_path, "uploaded", url)
            _emit_log(job_id, f"Uploaded image {done}/{total_images}: {path.name}")
            return url

        _emit_progress(job_id, 10, "Preparing markdown")
        processed = process_markdown_file(bundle.markdown_path, upload_image, max_workers=image_workers)
        if cancel_event.is_set():
            raise BridgeFailure("CANCELLED", "Publish job was cancelled")

        target_label = post_type_label(post_type)
        _emit_progress(job_id, 75, f"Uploading {target_label}")
        post_client = CnblogsPostClient(config.access_token)
        base_post = post_client.get_post(post_id) if post_id > 0 else None
        payload = build_post_payload(
            processed.output_path,
            title=title,
            post_id=post_id,
            category_ids=category_ids,
            tag_names=tag_names,
            publish=publish,
            post_settings=post_settings,
            base_post=base_post,
            post_type=post_type,
        )
        _emit_progress(job_id, 85, f"Submitting {target_label}")
        response = post_client.update(payload)
        response_post_id = response.get("id") or response.get("postId") or payload.get("id")
        response_title = response.get("title") or payload.get("title")
        try:
            mapped_post_id = int(response_post_id)
        except (TypeError, ValueError):
            mapped_post_id = -1
        if mapped_post_id > 0:
            PostAssociationStore.load().remember(
                bundle.source_path,
                post_id=mapped_post_id,
                title=str(response_title or title),
                post_type=post_type,
            )

        result = {
            "postId": mapped_post_id,
            "title": str(response_title or title),
            "postType": _post_type_key(post_type),
            "published": publish,
            "url": _build_post_result_url(config, mapped_post_id, response),
        }
        _emit_progress(job_id, 100, "Done")
        _emit_event("publish.succeeded", job_id, {"result": result})
    except Exception as exc:  # pragma: no cover - exercised through Electron.
        _emit_event("publish.failed", job_id, {"error": _error_from_exception(exc)})
    finally:
        with _JOBS_LOCK:
            _JOBS.pop(job_id, None)
            _JOB_BUNDLES.pop(job_id, None)


def _serialize_bundle(bundle_id: str) -> dict[str, Any]:
    bundle = _bundle_for_id(bundle_id)
    post_type = _BUNDLE_POST_TYPES.get(bundle_id, normalize_post_type("blogpost"))
    manifest = UploadManifest.load(bundle.bundle_dir)

    copied_images = []
    for source, relative_path in bundle.copied_images.items():
        image_path = (bundle.bundle_dir / unquote(relative_path)).resolve()
        url = manifest.lookup(image_path)
        copied_images.append(
            {
                "id": _asset_id("local", source),
                "source": source,
                "displayName": Path(source).name or source,
                "kind": "local",
                "status": "uploaded" if url else "pending",
                "path": str(image_path),
                "url": url or "",
            }
        )

    skipped_images = [
        {
            "id": _asset_id("skipped", source),
            "source": source,
            "displayName": source,
            "kind": "skipped",
            "status": "skipped",
            "url": source if source.startswith(("http://", "https://")) else "",
        }
        for source in bundle.skipped_images
    ]

    missing_images = [
        {
            "id": _asset_id("missing", source),
            "source": source,
            "displayName": source,
            "kind": "missing",
            "status": "missing",
        }
        for source in bundle.missing_images
    ]

    payload: dict[str, Any] = {
        "bundleId": bundle_id,
        "sourcePath": str(bundle.source_path),
        "markdownPath": str(bundle.markdown_path),
        "bundleDir": str(bundle.bundle_dir),
        "assetsDir": str(bundle.assets_dir),
        "copiedImages": copied_images,
        "skippedImages": skipped_images,
        "missingImages": missing_images,
    }
    association = PostAssociationStore.load().lookup(bundle.source_path, post_type=post_type)
    if association is not None:
        payload["association"] = {
            "postId": association.post_id,
            "title": association.title,
            "postType": _post_type_key(association.post_type),
            "contentMatches": association.content_matches,
        }
    return payload


def _upload_with_retry_quiet(
    file_path: Path,
    client: Any,
    retries: int = 3,
    retry_on: Callable[[Exception], bool] | None = None,
) -> str:
    last_error: Exception | None = None
    for attempt in range(1, retries + 2):
        try:
            return client.new_media_object(file_path)
        except Exception as exc:  # pragma: no cover - depends on live network.
            last_error = exc
            if attempt > retries or (retry_on is not None and not retry_on(exc)):
                break
            time.sleep(min(attempt, 3))
    raise RuntimeError(f"Upload failed: {last_error}") from last_error


def _load_config_with_token() -> Any:
    try:
        config = load_config()
    except FileNotFoundError as exc:
        raise BridgeFailure("CONFIG_NOT_FOUND", "Config is not set") from exc
    if not config.access_token:
        raise BridgeFailure("TOKEN_MISSING", "Access token is not set")
    return config


def _build_post_result_url(config: Any, post_id: int, response: dict[str, Any]) -> str:
    for key in ("url", "URL", "postUrl", "post_url", "link", "href"):
        value = response.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    blog_url = str(getattr(config, "blog_url", "") or "").rstrip("/")
    return f"{blog_url}/p/{post_id}.html" if blog_url and post_id > 0 else ""


def _post_type_int(value: Any) -> int:
    return normalize_post_type(value or "blogpost")


def _post_type_key(value: Any) -> str:
    return "article" if normalize_post_type(value) == normalize_post_type("article") else "blogpost"


def _bundle_for_id(bundle_id: str) -> UploadBundle:
    bundle = _BUNDLES.get(bundle_id)
    if bundle is None:
        raise BridgeFailure("VALIDATION_ERROR", f"Unknown bundleId: {bundle_id}")
    return bundle


def _ensure_bundle_not_publishing(bundle_id: str) -> None:
    with _JOBS_LOCK:
        active = bundle_id in _JOB_BUNDLES.values()
    if active:
        raise BridgeFailure("VALIDATION_ERROR", "Publish is running; wait before changing image assets")


def _ensure_no_active_bundle_dir(bundle_dir: Path) -> None:
    target_dir = bundle_dir.resolve()
    with _JOBS_LOCK:
        active_bundle_ids = set(_JOB_BUNDLES.values())
    for bundle_id in active_bundle_ids:
        bundle = _BUNDLES.get(bundle_id)
        if bundle is not None and bundle.bundle_dir.resolve() == target_dir:
            raise BridgeFailure("VALIDATION_ERROR", "Publish is running; wait before replacing this Markdown bundle")


def _asset_id(kind: str, source: str) -> str:
    digest = hashlib.sha1(f"{kind}:{source}".encode("utf-8")).hexdigest()
    return f"{kind}_{digest[:16]}"


def _required_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BridgeFailure("VALIDATION_ERROR", f"{field} is required")
    return value.strip()


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        return str(value)
    return value.strip() or None


def _required_path(value: Any) -> Path:
    raw_path = _required_str(value, "path")
    return Path(raw_path)


def _optional_int_list(value: Any) -> list[int] | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise BridgeFailure("VALIDATION_ERROR", "Expected an integer array")
    result = [int(item) for item in value]
    return result or None


def _optional_str_list(value: Any) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise BridgeFailure("VALIDATION_ERROR", "Expected a string array")
    result = [str(item).strip() for item in value if str(item).strip()]
    return result or None


def _clamp_int(value: Any, minimum: int, maximum: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def _image_error_code(error: BaseException) -> str:
    if is_image_upload_quota_error(error):
        return "IMAGE_UPLOAD_QUOTA"
    if is_unsupported_image_upload_error(error):
        return "IMAGE_UNSUPPORTED"
    return "CNBLOGS_API_ERROR"


def _error_from_exception(error: BaseException) -> dict[str, Any]:
    if isinstance(error, BridgeFailure):
        payload = {"code": error.code, "message": str(error)}
        if error.details is not None:
            payload["details"] = error.details
        return payload
    if isinstance(error, FileNotFoundError):
        return {"code": "FILE_NOT_FOUND", "message": str(error)}
    if isinstance(error, ValueError):
        text = str(error)
        code = "UNSUPPORTED_FILE_TYPE" if "Markdown" in text or "html" in text else "VALIDATION_ERROR"
        return {"code": code, "message": text}
    if isinstance(error, CnblogsApiError):
        return {"code": "CNBLOGS_API_ERROR", "message": str(error)}
    return {"code": "INTERNAL_ERROR", "message": str(error)}


def _write_response(request_id: str, data: Any = None, error: dict[str, Any] | None = None) -> None:
    if error is not None:
        _write_json({"id": request_id, "ok": False, "error": error})
        return
    _write_json({"id": request_id, "ok": True, "data": data})


def _emit_log(job_id: str, message: str) -> None:
    _emit_event("publish.log", job_id, {"message": message})


def _emit_progress(job_id: str, percent: int, stage: str) -> None:
    _emit_event("publish.progress", job_id, {"percent": percent, "stage": stage})


def _emit_event(event: str, job_id: str, payload: dict[str, Any]) -> None:
    _write_json({"event": event, "jobId": job_id, "payload": payload})


def _write_json(payload: dict[str, Any]) -> None:
    with _WRITE_LOCK:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def _configure_stdio() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
