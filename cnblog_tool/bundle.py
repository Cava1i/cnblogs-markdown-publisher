from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, unquote

from .markdown import (
    detect_text_encoding,
    remove_image_sources,
    resolve_image_path,
    rewrite_image_sources,
    should_skip_image_source,
)
MARKDOWN_EXTENSIONS = {".md", ".mkd", ".markdown"}


@dataclass
class UploadBundle:
    source_path: Path
    bundle_dir: Path
    markdown_path: Path
    assets_dir: Path
    copied_images: dict[str, str] = field(default_factory=dict)
    skipped_images: list[str] = field(default_factory=list)
    missing_images: list[str] = field(default_factory=list)


def default_upload_root() -> Path:
    return Path.cwd() / "upload"


def prepare_upload_bundle(
    markdown_path: Path,
    upload_root: Path | None = None,
) -> UploadBundle:
    markdown_path = markdown_path.resolve()
    if not markdown_path.exists():
        raise FileNotFoundError(f"文件不存在：{markdown_path}")
    if markdown_path.suffix.lower() not in MARKDOWN_EXTENSIONS:
        raise ValueError("只支持 Markdown 文件")

    upload_root = (upload_root or default_upload_root()).resolve()
    bundle_dir = upload_root / markdown_path.stem
    assets_dir = bundle_dir / "assets"
    output_path = bundle_dir / f"{markdown_path.stem}-upload{markdown_path.suffix}"
    if assets_dir.exists():
        shutil.rmtree(assets_dir)
    assets_dir.mkdir(parents=True, exist_ok=True)

    encoding = detect_text_encoding(markdown_path)
    content = markdown_path.read_text(encoding=encoding)
    result = UploadBundle(
        source_path=markdown_path,
        bundle_dir=bundle_dir,
        markdown_path=output_path,
        assets_dir=assets_dir,
    )
    replacements: dict[str, str] = {}
    copied_by_path: dict[Path, str] = {}

    def copy_or_get_replacement(source: str) -> str:
        if source in replacements:
            return replacements[source]
        if should_skip_image_source(source):
            result.skipped_images.append(source)
            return source

        image_path = resolve_image_path(markdown_path.parent, source)
        if not image_path.exists() or not image_path.is_file():
            result.missing_images.append(source)
            return source

        resolved_image_path = image_path.resolve()
        existing_relative_path = copied_by_path.get(resolved_image_path)
        if existing_relative_path is not None:
            replacements[source] = existing_relative_path
            result.copied_images[source] = existing_relative_path
            return existing_relative_path

        destination = _asset_destination_for_image(assets_dir, image_path)
        if image_path.suffix.casefold() == ".webp":
            _convert_webp_to_png(image_path, destination)
        else:
            shutil.copy2(image_path, destination)
        relative_path = _markdown_relative_path(destination, bundle_dir)
        copied_by_path[resolved_image_path] = relative_path
        replacements[source] = relative_path
        result.copied_images[source] = relative_path
        return relative_path

    converted = rewrite_image_sources(content, copy_or_get_replacement)
    output_path.write_text(converted, encoding=encoding)
    return result


def remove_bundle_image(bundle: UploadBundle, source: str) -> Path:
    relative_path = bundle.copied_images.get(source)
    if relative_path is None:
        raise ValueError("只能删除已经复制到 upload 目录的本地图片")

    target_path = (bundle.bundle_dir / unquote(relative_path)).resolve()
    assets_dir = bundle.assets_dir.resolve()
    try:
        target_path.relative_to(assets_dir)
    except ValueError as exc:
        raise ValueError("只能删除 upload/assets 目录中的图片") from exc

    encoding = detect_text_encoding(bundle.markdown_path)
    content = bundle.markdown_path.read_text(encoding=encoding)
    content = remove_image_sources(content, {relative_path})
    bundle.markdown_path.write_text(content, encoding=encoding)

    if target_path.exists():
        if not target_path.is_file():
            raise ValueError(f"目标不是图片文件：{target_path}")
        target_path.unlink()
    del bundle.copied_images[source]
    return target_path


def _unique_destination(assets_dir: Path, file_name: str) -> Path:
    candidate = assets_dir / file_name
    if not candidate.exists():
        return candidate

    stem = candidate.stem
    suffix = candidate.suffix
    counter = 2
    while True:
        candidate = assets_dir / f"{stem}-{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def _asset_destination_for_image(assets_dir: Path, image_path: Path) -> Path:
    file_name = f"{image_path.stem}.png" if image_path.suffix.casefold() == ".webp" else image_path.name
    return _unique_destination(assets_dir, file_name)


def _convert_webp_to_png(source: Path, destination: Path) -> None:
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError as exc:  # pragma: no cover - dependency is declared.
        raise RuntimeError("WebP 转 PNG 需要 Pillow 依赖，请重新运行 setup_venv.bat。") from exc

    try:
        with Image.open(source) as image:
            if image.mode not in {"RGB", "RGBA", "L", "LA"}:
                image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
            image.save(destination, format="PNG")
    except UnidentifiedImageError as exc:
        raise ValueError(f"无法识别 WebP 图片：{source}") from exc
    except OSError as exc:
        raise ValueError(f"WebP 转 PNG 失败：{source}，{exc}") from exc


def _markdown_relative_path(destination: Path, bundle_dir: Path) -> str:
    relative = destination.relative_to(bundle_dir).as_posix()
    return quote(relative, safe="/")
