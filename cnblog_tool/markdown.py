from __future__ import annotations

import re
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlparse


INLINE_IMAGE_PATTERN = re.compile(r"!\[(?P<alt>[^\]]*)\]\((?P<body>[^)]*)\)")
OBSIDIAN_EMBED_PATTERN = re.compile(r"!\[\[(?P<target>[^\]]+)\]\]")
HTML_IMAGE_PATTERN = re.compile(
    r"(<img\b[^>]*?\bsrc\s*=\s*['\"])(?P<target>[^'\"]+)(['\"][^>]*>)",
    re.IGNORECASE,
)
REFERENCE_IMAGE_PATTERN = re.compile(r"!\[(?P<alt>[^\]]*)\]\[(?P<label>[^\]]*)\]")
REFERENCE_DEFINITION_PATTERN = re.compile(
    r"^(?P<prefix>[ \t]{0,3}\[(?P<label>[^\]]+)\]:[ \t]*)"
    r"(?P<target><[^>\n]+>|[^\s\n]+)(?P<suffix>[^\n]*)$",
    re.MULTILINE,
)


@dataclass
class ProcessResult:
    output_path: Path
    image_count: int
    uploaded: dict[str, str] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def extract_image_sources(content: str) -> list[str]:
    references: list[tuple[int, str]] = []
    for match in INLINE_IMAGE_PATTERN.finditer(content):
        source, _ = split_inline_body(match.group("body"))
        references.append((match.start(), source))
    for match in OBSIDIAN_EMBED_PATTERN.finditer(content):
        source, _ = split_obsidian_embed_target(match.group("target"))
        references.append((match.start(), source))
    for match in HTML_IMAGE_PATTERN.finditer(content):
        references.append((match.start(), match.group("target")))

    used_labels = _used_reference_labels(content)
    for match in REFERENCE_DEFINITION_PATTERN.finditer(content):
        if match.group("label").strip().casefold() in used_labels:
            references.append((match.start(), _strip_angle_brackets(match.group("target"))))

    references.sort(key=lambda item: item[0], reverse=True)
    return [source for _, source in references]


def rewrite_image_sources(content: str, replace_source: Callable[[str], str]) -> str:
    used_labels = _used_reference_labels(content)

    def replace_inline(match: re.Match[str]) -> str:
        source, title = split_inline_body(match.group("body"))
        return f"![{match.group('alt')}]({replace_source(source)}{title})"

    def replace_obsidian(match: re.Match[str]) -> str:
        source, alt = split_obsidian_embed_target(match.group("target"))
        replacement = replace_source(source)
        return f"![{alt}]({replacement})"

    def replace_html(match: re.Match[str]) -> str:
        return f"{match.group(1)}{replace_source(match.group('target'))}{match.group(3)}"

    def replace_definition(match: re.Match[str]) -> str:
        if match.group("label").strip().casefold() not in used_labels:
            return match.group(0)
        target = match.group("target")
        source = _strip_angle_brackets(target)
        replacement = replace_source(source)
        if target.startswith("<") and target.endswith(">"):
            replacement = f"<{replacement}>"
        return f"{match.group('prefix')}{replacement}{match.group('suffix')}"

    converted = INLINE_IMAGE_PATTERN.sub(replace_inline, content)
    converted = OBSIDIAN_EMBED_PATTERN.sub(replace_obsidian, converted)
    converted = HTML_IMAGE_PATTERN.sub(replace_html, converted)
    return REFERENCE_DEFINITION_PATTERN.sub(replace_definition, converted)


def remove_image_sources(content: str, sources: set[str]) -> str:
    remove_keys = {_source_compare_key(source) for source in sources}
    reference_labels: set[str] = set()

    for match in REFERENCE_DEFINITION_PATTERN.finditer(content):
        source = _strip_angle_brackets(match.group("target"))
        if _source_compare_key(source) in remove_keys:
            reference_labels.add(match.group("label").strip().casefold())

    def should_remove(source: str) -> bool:
        return _source_compare_key(source) in remove_keys

    def replace_inline(match: re.Match[str]) -> str:
        source, _ = split_inline_body(match.group("body"))
        return "" if should_remove(source) else match.group(0)

    def replace_obsidian(match: re.Match[str]) -> str:
        source, _ = split_obsidian_embed_target(match.group("target"))
        return "" if should_remove(source) else match.group(0)

    def replace_html(match: re.Match[str]) -> str:
        return "" if should_remove(match.group("target")) else match.group(0)

    def replace_reference_image(match: re.Match[str]) -> str:
        label = match.group("label").strip() or match.group("alt").strip()
        return "" if label.casefold() in reference_labels else match.group(0)

    def replace_reference_definition(match: re.Match[str]) -> str:
        label = match.group("label").strip().casefold()
        source = _strip_angle_brackets(match.group("target"))
        if label in reference_labels or should_remove(source):
            return ""
        return match.group(0)

    converted = INLINE_IMAGE_PATTERN.sub(replace_inline, content)
    converted = OBSIDIAN_EMBED_PATTERN.sub(replace_obsidian, converted)
    converted = HTML_IMAGE_PATTERN.sub(replace_html, converted)
    converted = REFERENCE_IMAGE_PATTERN.sub(replace_reference_image, converted)
    return REFERENCE_DEFINITION_PATTERN.sub(replace_reference_definition, converted)


def process_markdown_file(
    file_path: Path,
    upload: Callable[[Path], str],
    *,
    max_workers: int = 1,
) -> ProcessResult:
    if not file_path.exists():
        raise FileNotFoundError(f"文件不存在：{file_path}")

    encoding = detect_text_encoding(file_path)
    content = file_path.read_text(encoding=encoding)
    image_sources = extract_image_sources(content)
    replacements: dict[str, str] = {}
    skipped: list[str] = []
    missing: list[str] = []
    pending_uploads: list[tuple[str, Path]] = []
    pending_sources: set[str] = set()

    for source in image_sources:
        if should_skip_image_source(source):
            skipped.append(source)
            continue

        image_path = resolve_image_path(file_path.parent, source)
        if image_path.exists() and image_path.is_file():
            if source not in pending_sources:
                pending_sources.add(source)
                pending_uploads.append((source, image_path))
        else:
            missing.append(source)

    worker_count = max(1, min(max_workers, len(pending_uploads) or 1))
    if worker_count == 1:
        for source, image_path in pending_uploads:
            replacements[source] = upload(image_path)
    else:
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            next_upload_index = 0
            futures = {}

            def submit_next() -> None:
                nonlocal next_upload_index
                if next_upload_index >= len(pending_uploads):
                    return
                source, image_path = pending_uploads[next_upload_index]
                next_upload_index += 1
                futures[executor.submit(upload, image_path)] = source

            for _ in range(worker_count):
                submit_next()

            while futures:
                done, _pending = wait(futures, return_when=FIRST_COMPLETED)
                completed_count = 0
                for future in done:
                    source = futures.pop(future)
                    try:
                        replacements[source] = future.result()
                    except Exception:
                        for pending_future in futures:
                            pending_future.cancel()
                        raise
                    completed_count += 1
                for _ in range(completed_count):
                    submit_next()

    content = rewrite_image_sources(content, lambda source: replacements.get(source, source))

    output_path = file_path.with_name(f"{file_path.stem}-cnblog{file_path.suffix}")
    output_path.write_text(content, encoding=encoding)
    return ProcessResult(
        output_path=output_path,
        image_count=len(image_sources),
        uploaded=replacements,
        skipped=skipped,
        missing=missing,
    )


def split_inline_body(body: str) -> tuple[str, str]:
    body = body.strip()
    if body.startswith("<"):
        end = body.find(">")
        if end > 0:
            title = body[end + 1 :].strip()
            return body[1:end], f" {title}" if title else ""

    title_match = re.search(r"\s+(['\"]).*?\1\s*$", body)
    if title_match:
        return body[: title_match.start()].strip(), title_match.group(0)
    return body, ""


def split_obsidian_embed_target(target: str) -> tuple[str, str]:
    source, _, display = target.strip().partition("|")
    source = source.strip()
    display = display.strip()
    alt = display or re.split(r"[\\/]", source)[-1]
    return source, alt


def should_skip_image_source(source: str) -> bool:
    parsed = urlparse(source)
    return parsed.scheme.lower() in {"http", "https", "data"} or source.startswith("#")


def resolve_image_path(base_dir: Path, source: str) -> Path:
    parsed = urlparse(source)
    raw_path = unquote(parsed.path or source)
    image_path = Path(raw_path)
    if image_path.is_absolute():
        return image_path
    candidates = [(base_dir / image_path).resolve()]
    if image_path.parent == Path("."):
        candidates.append((base_dir / "附件" / image_path.name).resolve())
        candidates.append((base_dir / "attachments" / image_path.name).resolve())
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def detect_text_encoding(file_path: Path) -> str:
    data = file_path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf") or _is_utf8(data):
        return "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "utf-8"
    if data.startswith(b"\xfe\xff"):
        return "utf-16-be"
    if data.startswith(b"\xff\xfe"):
        return "utf-16"
    return "mbcs"


def _used_reference_labels(content: str) -> set[str]:
    labels: set[str] = set()
    for match in REFERENCE_IMAGE_PATTERN.finditer(content):
        label = match.group("label").strip() or match.group("alt").strip()
        labels.add(label.casefold())
    return labels


def _strip_angle_brackets(target: str) -> str:
    if target.startswith("<") and target.endswith(">"):
        return target[1:-1]
    return target


def _source_compare_key(source: str) -> str:
    parsed = urlparse(source)
    raw_path = parsed.path or source
    return unquote(raw_path).replace("\\", "/")


def _is_utf8(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True
