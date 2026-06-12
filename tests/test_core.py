import base64
import json
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from cnblog_tool.bundle import prepare_upload_bundle, remove_bundle_image
from cnblog_tool.config import (
    BlogConnectionInfo,
    default_config_path,
    default_user_data_dir,
    load_config,
    save_api_token,
    save_connection_settings,
    save_config,
    save_image_workers,
    save_metaweblog_token,
)
from cnblog_tool.markdown import detect_text_encoding, extract_image_sources, process_markdown_file
from cnblog_tool.post import (
    CnblogsCategoryClient,
    CnblogsImageClient,
    CnblogsPostClient,
    CnblogsTagClient,
    POST_TYPE_ARTICLE,
    POST_TYPE_BLOG_POST,
    build_post_payload,
    describe_image_upload_failure,
    flatten_categories,
    flatten_tags,
    is_image_upload_quota_error,
    is_non_retryable_image_upload_error,
    is_unsupported_image_upload_error,
    normalize_post_type,
    parse_tag_names,
    PostTag,
    post_type_label,
)
from cnblog_tool.tea import decrypt, encrypt
from cnblog_tool.manifest import UploadManifest
from cnblog_tool.associations import PostAssociationStore, default_associations_path
from cnblog_tool.metaweblog import upload_with_retry


def test_tea_encrypt_decrypt_round_trip_even_and_odd_lengths():
    key = bytes([21, 52, 33, 78, 52, 45])

    for plaintext in (b"token", "博客园".encode("utf-8")):
        encrypted = encrypt(plaintext, key)

        assert encrypted != plaintext
        assert decrypt(encrypted, key) == plaintext


def test_extract_image_sources_matches_markdown_images_only():
    content = """
![local](images/a.png)
![remote](https://example.com/b.png)
[plain link](images/not-image.png)
![encoded](images/my%20photo.jpg)
![[WEB入门——信息搜集-13.png]]
"""

    assert extract_image_sources(content) == [
        "WEB入门——信息搜集-13.png",
        "images/my%20photo.jpg",
        "https://example.com/b.png",
        "images/a.png",
    ]


def test_process_markdown_file_uploads_local_images_and_skips_remote(tmp_path):
    markdown = tmp_path / "post.md"
    image_dir = tmp_path / "images"
    image_dir.mkdir()
    (image_dir / "a.png").write_bytes(b"png")
    (image_dir / "my photo.jpg").write_bytes(b"jpg")
    markdown.write_text(
        "![a](images/a.png)\n"
        "![remote](https://example.com/b.png)\n"
        "![encoded](images/my%20photo.jpg)\n",
        encoding="utf-8",
    )
    uploaded = []

    def fake_upload(path: Path) -> str:
        uploaded.append(path.name)
        return f"https://cdn.example/{path.name}"

    result = process_markdown_file(markdown, fake_upload)

    assert uploaded == ["my photo.jpg", "a.png"]
    assert result.image_count == 3
    assert result.output_path == tmp_path / "post-cnblog.md"
    output = result.output_path.read_text(encoding="utf-8")
    assert "https://cdn.example/a.png" in output
    assert "https://example.com/b.png" in output
    assert "https://cdn.example/my photo.jpg" in output


def test_process_markdown_handles_html_images_without_rewriting_plain_text(tmp_path):
    markdown = tmp_path / "post.md"
    image_dir = tmp_path / "images"
    image_dir.mkdir()
    (image_dir / "a.png").write_bytes(b"png")
    markdown.write_text(
        "Keep this literal: images/a.png\n"
        '<img src="images/a.png" alt="html">\n'
        "![markdown](images/a.png)\n",
        encoding="utf-8",
    )
    uploaded = []

    def fake_upload(path: Path) -> str:
        uploaded.append(path.name)
        return "https://cdn.example/a.png"

    result = process_markdown_file(markdown, fake_upload)

    output = result.output_path.read_text(encoding="utf-8")
    assert uploaded == ["a.png"]
    assert result.image_count == 2
    assert "Keep this literal: images/a.png" in output
    assert '<img src="https://cdn.example/a.png" alt="html">' in output
    assert "![markdown](https://cdn.example/a.png)" in output


def test_process_markdown_file_can_upload_images_concurrently(tmp_path):
    markdown = tmp_path / "post.md"
    image_dir = tmp_path / "images"
    image_dir.mkdir()
    for name in ("a.png", "b.png", "c.png"):
        (image_dir / name).write_bytes(name.encode("utf-8"))
    markdown.write_text(
        "![a](images/a.png)\n![b](images/b.png)\n![c](images/c.png)\n",
        encoding="utf-8",
    )
    barrier = threading.Barrier(3)
    active = 0
    max_active = 0
    lock = threading.Lock()

    def fake_upload(path: Path) -> str:
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        try:
            barrier.wait(timeout=1)
        except threading.BrokenBarrierError:
            pass
        finally:
            with lock:
                active -= 1
        return f"https://cdn.example/{path.name}"

    result = process_markdown_file(markdown, fake_upload, max_workers=3)

    output = result.output_path.read_text(encoding="utf-8")
    assert max_active == 3
    assert "https://cdn.example/a.png" in output
    assert "https://cdn.example/b.png" in output
    assert "https://cdn.example/c.png" in output


def test_process_markdown_file_stops_scheduling_after_concurrent_upload_failure(tmp_path):
    markdown = tmp_path / "post.md"
    image_dir = tmp_path / "images"
    image_dir.mkdir()
    for name in ("a.png", "b.png", "c.png"):
        (image_dir / name).write_bytes(name.encode("utf-8"))
    markdown.write_text(
        "![a](images/a.png)\n![b](images/b.png)\n![c](images/c.png)\n",
        encoding="utf-8",
    )
    started: list[str] = []
    lock = threading.Lock()
    failure_started = threading.Event()

    def fake_upload(path: Path) -> str:
        with lock:
            started.append(path.name)
        if path.name == "c.png":
            failure_started.set()
            raise RuntimeError("upload failed")
        failure_started.wait(timeout=1)
        time.sleep(0.05)
        return f"https://cdn.example/{path.name}"

    with pytest.raises(RuntimeError, match="upload failed"):
        process_markdown_file(markdown, fake_upload, max_workers=2)

    assert "c.png" in started
    assert "a.png" not in started


def test_prepare_upload_bundle_copies_images_and_rewrites_markdown(tmp_path):
    source_dir = tmp_path / "source"
    image_dir = source_dir / "images"
    source_dir.mkdir()
    image_dir.mkdir()
    (image_dir / "a.png").write_bytes(b"png")
    (image_dir / "my photo.jpg").write_bytes(b"jpg")
    (image_dir / "space name.png").write_bytes(b"space")
    markdown = source_dir / "post.md"
    markdown.write_text(
        "![a](images/a.png)\n"
        "![remote](https://example.com/b.png)\n"
        "![encoded](images/my%20photo.jpg)\n"
        "![space](images/space name.png)\n"
        "![missing](images/missing.png)\n",
        encoding="utf-8",
    )

    result = prepare_upload_bundle(markdown, tmp_path / "upload")

    assert result.bundle_dir == tmp_path / "upload" / "post"
    assert result.markdown_path == tmp_path / "upload" / "post" / "post-upload.md"
    assert (result.assets_dir / "a.png").read_bytes() == b"png"
    assert (result.assets_dir / "my photo.jpg").read_bytes() == b"jpg"
    assert (result.assets_dir / "space name.png").read_bytes() == b"space"
    output = result.markdown_path.read_text(encoding="utf-8")
    assert "![a](assets/a.png)" in output
    assert "https://example.com/b.png" in output
    assert "![encoded](assets/my%20photo.jpg)" in output
    assert "![space](assets/space%20name.png)" in output
    assert "![missing](images/missing.png)" in output
    assert result.copied_images == {
        "images/a.png": "assets/a.png",
        "images/my%20photo.jpg": "assets/my%20photo.jpg",
        "images/space name.png": "assets/space%20name.png",
    }
    assert result.skipped_images == ["https://example.com/b.png"]
    assert result.missing_images == ["images/missing.png"]


def test_prepare_upload_bundle_copies_obsidian_embed_from_attachments_dir(tmp_path):
    source_dir = tmp_path / "ctfshow"
    attachment_dir = source_dir / "附件"
    source_dir.mkdir()
    attachment_dir.mkdir()
    (attachment_dir / "WEB入门——信息搜集-13.png").write_bytes(b"obsidian-png")
    markdown = source_dir / "post.md"
    markdown.write_text("before\n![[WEB入门——信息搜集-13.png]]\nafter\n", encoding="utf-8")

    result = prepare_upload_bundle(markdown, tmp_path / "upload")

    assert (result.assets_dir / "WEB入门——信息搜集-13.png").read_bytes() == b"obsidian-png"
    output = result.markdown_path.read_text(encoding="utf-8")
    assert "![WEB入门——信息搜集-13.png](assets/WEB%E5%85%A5%E9%97%A8%E2%80%94%E2%80%94%E4%BF%A1%E6%81%AF%E6%90%9C%E9%9B%86-13.png)" in output
    assert result.copied_images == {
        "WEB入门——信息搜集-13.png": "assets/WEB%E5%85%A5%E9%97%A8%E2%80%94%E2%80%94%E4%BF%A1%E6%81%AF%E6%90%9C%E9%9B%86-13.png",
    }
    assert result.missing_images == []


def test_prepare_upload_bundle_supports_obsidian_embed_alias(tmp_path):
    source_dir = tmp_path / "ctfshow"
    attachment_dir = source_dir / "附件"
    source_dir.mkdir()
    attachment_dir.mkdir()
    (attachment_dir / "diagram.png").write_bytes(b"diagram")
    markdown = source_dir / "post.md"
    markdown.write_text("![[diagram.png|信息搜集流程图]]\n", encoding="utf-8")

    result = prepare_upload_bundle(markdown, tmp_path / "upload")

    output = result.markdown_path.read_text(encoding="utf-8")
    assert "![信息搜集流程图](assets/diagram.png)" in output
    assert result.copied_images == {"diagram.png": "assets/diagram.png"}


def test_prepare_upload_bundle_converts_webp_to_png_and_rewrites_markdown(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    source_dir = tmp_path / "source"
    image_dir = source_dir / "images"
    source_dir.mkdir()
    image_dir.mkdir()
    webp_path = image_dir / "cover image.webp"
    Image.new("RGB", (2, 2), color=(10, 20, 30)).save(webp_path, format="WEBP")
    markdown = source_dir / "post.md"
    markdown.write_text(
        "![cover](images/cover%20image.webp)\n"
        '<img src="images/cover image.webp" alt="cover">\n',
        encoding="utf-8",
    )

    result = prepare_upload_bundle(markdown, tmp_path / "upload")

    png_path = result.assets_dir / "cover image.png"
    assert png_path.exists()
    assert not (result.assets_dir / "cover image.webp").exists()
    with Image.open(png_path) as converted:
        assert converted.format == "PNG"
    output = result.markdown_path.read_text(encoding="utf-8")
    assert "assets/cover%20image.png" in output
    assert ".webp" not in output
    assert result.copied_images == {
        "images/cover%20image.webp": "assets/cover%20image.png",
        "images/cover image.webp": "assets/cover%20image.png",
    }


def test_prepare_upload_bundle_rebuilds_assets_without_duplicate_files(tmp_path):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    (source_dir / "a.png").write_bytes(b"png")
    markdown = source_dir / "post.md"
    markdown.write_text("![image](a.png)\n", encoding="utf-8")
    upload_root = tmp_path / "upload"

    prepare_upload_bundle(markdown, upload_root)
    second = prepare_upload_bundle(markdown, upload_root)

    assert [path.name for path in second.assets_dir.iterdir()] == ["a.png"]
    assert "assets/a.png" in second.markdown_path.read_text(encoding="utf-8")


def test_remove_bundle_image_deletes_upload_copy_and_markdown_reference(tmp_path):
    source_dir = tmp_path / "source"
    image_dir = source_dir / "images"
    source_dir.mkdir()
    image_dir.mkdir()
    (image_dir / "a.png").write_bytes(b"png")
    (image_dir / "b.png").write_bytes(b"png")
    markdown = source_dir / "post.md"
    markdown.write_text(
        "![a](images/a.png)\n"
        '<img src="images/b.png" alt="b">\n',
        encoding="utf-8",
    )
    bundle = prepare_upload_bundle(markdown, tmp_path / "upload")

    removed = remove_bundle_image(bundle, "images/a.png")

    assert removed == bundle.assets_dir / "a.png"
    assert not removed.exists()
    assert bundle.copied_images == {"images/b.png": "assets/b.png"}
    output = bundle.markdown_path.read_text(encoding="utf-8")
    assert "assets/a.png" not in output
    assert '<img src="assets/b.png" alt="b">' in output


def test_remove_bundle_image_removes_reference_image_and_definition(tmp_path):
    source_dir = tmp_path / "source"
    image_dir = source_dir / "images"
    source_dir.mkdir()
    image_dir.mkdir()
    (image_dir / "cover.png").write_bytes(b"png")
    markdown = source_dir / "post.md"
    markdown.write_text(
        "before\n"
        "![cover][hero]\n"
        "after\n\n"
        '[hero]: images/cover.png "cover"\n',
        encoding="utf-8",
    )
    bundle = prepare_upload_bundle(markdown, tmp_path / "upload")

    remove_bundle_image(bundle, "images/cover.png")

    output = bundle.markdown_path.read_text(encoding="utf-8")
    assert "![cover][hero]" not in output
    assert "[hero]:" not in output
    assert "before" in output
    assert "after" in output


def test_detect_text_encoding_accepts_standard_utf16_bom(tmp_path):
    markdown = tmp_path / "utf16.md"
    markdown.write_text("# 标题", encoding="utf-16")

    assert detect_text_encoding(markdown) == "utf-16"


def test_blog_connection_info_uses_cnblogs_metaweblog_urls():
    config = BlogConnectionInfo.from_credentials(
        blog_id="stulzq",
        username="alice",
        password="secret",
    )

    assert config.blog_url == "https://www.cnblogs.com/stulzq"
    assert config.metaweblog_url == "https://rpc.cnblogs.com/metaweblog/stulzq"
    assert config.blog_id == "stulzq"
    assert config.username == "alice"
    assert config.password == "secret"


def test_save_and_load_config_encrypts_access_token(tmp_path):
    config_path = tmp_path / "dotnet-cnblog.config.json"
    config = BlogConnectionInfo.from_credentials("stulzq", "alice", "secret")

    save_config(config, config_path)
    raw = config_path.read_text(encoding="utf-8")
    loaded = load_config(config_path)

    assert "secret" not in raw
    assert json.loads(raw)["AccessToken"].startswith("dpapi:")
    assert loaded == config


def test_save_and_load_config_uses_one_access_token_field(tmp_path):
    config_path = tmp_path / "dotnet-cnblog.config.json"
    config = BlogConnectionInfo.from_credentials(
        "stulzq",
        "alice",
        "metaweblog-token",
        api_token="pat-token",
    )

    save_config(config, config_path)
    raw = config_path.read_text(encoding="utf-8")
    loaded = load_config(config_path)

    assert "pat-token" not in raw
    raw_payload = json.loads(raw)
    assert raw_payload["AccessToken"].startswith("dpapi:")
    assert "Password" not in raw_payload
    assert "ApiToken" not in raw_payload
    assert loaded.password == "pat-token"
    assert loaded.api_token == "pat-token"


def test_load_config_migrates_legacy_encrypted_secrets_to_dpapi(tmp_path):
    config_path = tmp_path / "config.json"
    key = bytes([21, 52, 33, 78, 52, 45])
    legacy_password = base64.b64encode(encrypt(b"legacy-meta", key)).decode("ascii")
    legacy_token = base64.b64encode(encrypt(b"legacy-pat", key)).decode("ascii")
    config_path.write_text(
        json.dumps(
            {
                "BlogUrl": "https://www.cnblogs.com/example-blog",
                "MetaWeblogUrl": "https://rpc.cnblogs.com/metaweblog/example-blog",
                "BlogId": "example-blog",
                "Username": "example-user",
                "Password": legacy_password,
                "ApiToken": legacy_token,
            }
        ),
        encoding="utf-8",
    )

    config = load_config(config_path)
    migrated = json.loads(config_path.read_text(encoding="utf-8"))

    assert config.password == "legacy-meta"
    assert config.api_token == "legacy-pat"
    assert migrated["AccessToken"].startswith("dpapi:")
    assert "Password" not in migrated
    assert "ApiToken" not in migrated


def test_save_api_token_updates_unified_access_token(tmp_path):
    config_path = tmp_path / "config.json"
    config = BlogConnectionInfo.from_credentials("example-blog", "example-user", "meta-token")
    save_config(config, config_path)

    save_api_token("pat-token", config_path)
    raw = config_path.read_text(encoding="utf-8")
    loaded = load_config(config_path)

    assert loaded.blog_id == "example-blog"
    assert loaded.username == "example-user"
    assert loaded.password == "pat-token"
    assert loaded.api_token == "pat-token"
    assert "pat-token" not in raw


def test_save_metaweblog_token_updates_unified_access_token(tmp_path):
    config_path = tmp_path / "config.json"
    config = BlogConnectionInfo.from_credentials(
        "example-blog",
        "example-user",
        "old-meta-token",
        api_token="pat-token",
    )
    save_config(config, config_path)

    save_metaweblog_token("new-meta-token", config_path)
    raw = config_path.read_text(encoding="utf-8")
    loaded = load_config(config_path)

    assert loaded.blog_id == "example-blog"
    assert loaded.username == "example-user"
    assert loaded.password == "new-meta-token"
    assert loaded.api_token == "new-meta-token"
    assert "new-meta-token" not in raw


def test_save_image_workers_preserves_credentials_and_clamps_value(tmp_path):
    config_path = tmp_path / "config.json"
    config = BlogConnectionInfo.from_credentials(
        "example-blog",
        "example-user",
        "meta-token",
        api_token="pat-token",
        image_workers=2,
    )
    save_config(config, config_path)

    save_image_workers(99, config_path)
    loaded = load_config(config_path)
    raw = json.loads(config_path.read_text(encoding="utf-8"))

    assert loaded.password == "pat-token"
    assert loaded.api_token == "pat-token"
    assert loaded.image_workers == 8
    assert raw["ImageUploadWorkers"] == 8


def test_post_type_helpers_accept_blogpost_and_article_aliases():
    assert normalize_post_type("blogpost") == POST_TYPE_BLOG_POST
    assert normalize_post_type("随笔") == POST_TYPE_BLOG_POST
    assert normalize_post_type("article") == POST_TYPE_ARTICLE
    assert normalize_post_type("文章") == POST_TYPE_ARTICLE
    assert post_type_label(POST_TYPE_ARTICLE) == "文章"


def test_build_post_payload_uses_file_content_and_safe_draft_defaults(tmp_path):
    markdown = tmp_path / "hello.md"
    markdown.write_text("# Hello\n\nBody", encoding="utf-8")

    payload = build_post_payload(markdown, title=None, category_ids=[1, 2])

    assert payload["id"] == -1
    assert payload["title"] == "hello"
    assert payload["postBody"] == "# Hello\n\nBody"
    assert payload["isMarkdown"] is True
    assert payload["isDraft"] is True
    assert payload["isPublished"] is False
    assert payload["postType"] == 1
    assert payload["categoryIds"] == [1, 2]


def test_build_post_payload_can_publish_as_article(tmp_path):
    markdown = tmp_path / "hello.md"
    markdown.write_text("# Hello", encoding="utf-8")

    payload = build_post_payload(markdown, post_type="article")

    assert payload["postType"] == POST_TYPE_ARTICLE
    assert payload["changePostType"] is True


def test_build_post_payload_marks_existing_post_type_change(tmp_path):
    markdown = tmp_path / "hello.md"
    markdown.write_text("# Hello", encoding="utf-8")

    payload = build_post_payload(
        markdown,
        post_id=123,
        base_post={"id": 123, "title": "Hello", "postType": "BlogPost"},
        post_type="Article",
    )

    assert payload["postType"] == POST_TYPE_ARTICLE
    assert payload["changePostType"] is True


def test_build_post_payload_includes_selected_tag_names(tmp_path):
    markdown = tmp_path / "hello.md"
    markdown.write_text("# Hello", encoding="utf-8")

    payload = build_post_payload(markdown, tag_names=["Python", "Markdown"])

    assert payload["tags"] == ["Python", "Markdown"]


def test_build_post_payload_applies_advanced_post_settings(tmp_path):
    markdown = tmp_path / "hello.md"
    markdown.write_text("# Hello", encoding="utf-8")

    payload = build_post_payload(
        markdown,
        post_settings={
            "accessPermission": 8,
            "description": "Short summary",
            "displayOnHomePage": False,
            "entryName": "hello-post",
            "featuredImage": "https://img.example/cover.png",
            "inSiteCandidate": True,
            "inSiteHome": False,
            "isAllowComments": False,
            "isPinned": True,
            "password": "read-secret",
            "siteCategoryId": 123,
        },
    )

    assert payload["accessPermission"] == 8
    assert payload["description"] == "Short summary"
    assert payload["displayOnHomePage"] is False
    assert payload["entryName"] == "hello-post"
    assert payload["featuredImage"] == "https://img.example/cover.png"
    assert payload["inSiteCandidate"] is True
    assert payload["inSiteHome"] is False
    assert payload["isAllowComments"] is False
    assert payload["isPinned"] is True
    assert payload["password"] == "read-secret"
    assert payload["siteCategoryId"] == 123


def test_build_post_payload_rejects_unknown_post_setting(tmp_path):
    markdown = tmp_path / "hello.md"
    markdown.write_text("# Hello", encoding="utf-8")

    with pytest.raises(ValueError, match="不支持的博文设置字段"):
        build_post_payload(markdown, post_settings={"unexpected": True})


def test_post_client_updates_post_with_pat_authorization_header():
    captured = {}

    class FakeResponse:
        def read(self) -> bytes:
            return b'{"id": 42, "title": "Hello"}'

        def getcode(self) -> int:
            return 200

    def fake_open(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["headers"] = dict(request.header_items())
        captured["body"] = request.data.decode("utf-8")
        captured["timeout"] = timeout
        return FakeResponse()

    token = "a" * 64
    client = CnblogsPostClient(token, opener=fake_open)

    response = client.update({"id": -1, "title": "Hello", "postBody": "Body"})

    assert response["id"] == 42
    assert captured["url"] == "https://write.cnblogs.com/api/posts"
    assert captured["method"] == "POST"
    assert captured["headers"]["Authorization"] == f"Bearer {token}"
    assert captured["headers"]["Authorization-type"] == "pat"
    assert captured["headers"]["Content-type"] == "application/json"
    assert captured["body"] == '{"id": -1, "title": "Hello", "postBody": "Body"}'
    assert captured["timeout"] == 30


def test_post_client_lists_posts_with_search_query():
    captured = {}

    class FakeResponse:
        def read(self) -> bytes:
            return (
                b'{"postList": ['
                b'{"id": 101, "title": "One", "isPublished": true, "isDraft": false},'
                b'{"postId": 102, "title": "Draft", "isPublished": false, "isDraft": true}'
                b'], "postsCount": 2, "pageIndex": 1, "pageSize": 20}'
            )

    def fake_open(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["headers"] = dict(request.header_items())
        captured["timeout"] = timeout
        return FakeResponse()

    client = CnblogsPostClient("a" * 64, opener=fake_open)

    result = client.list_posts(page_index=1, page_size=20, search="py qt")

    parsed = urlparse(captured["url"])
    query = parse_qs(parsed.query)
    assert parsed.path == "/api/posts/list"
    assert query["t"] == ["1"]
    assert query["p"] == ["1"]
    assert query["s"] == ["20"]
    assert query["search"] == ["py qt"]
    assert result.total_count == 2
    assert [(item.post_id, item.title, item.status_text) for item in result.items] == [
        (101, "One", "已发布"),
        (102, "Draft", "草稿"),
    ]


def test_post_client_lists_articles_with_type_query():
    captured = {}

    class FakeResponse:
        def read(self) -> bytes:
            return b'{"postList": [{"id": 201, "title": "Article", "postType": "Article"}], "postsCount": 1}'

    def fake_open(request, timeout):
        captured["url"] = request.full_url
        return FakeResponse()

    client = CnblogsPostClient("a" * 64, opener=fake_open)

    result = client.list_posts(search="guide", post_type="article")

    parsed = urlparse(captured["url"])
    query = parse_qs(parsed.query)
    assert parsed.path == "/api/posts/list"
    assert query["t"] == ["2"]
    assert query["search"] == ["guide"]
    assert [(item.post_id, item.title, item.type_text) for item in result.items] == [
        (201, "Article", "文章"),
    ]


def test_cnblogs_api_openers_are_serialized_to_avoid_windows_ssl_crash():
    active_calls = 0
    max_active_calls = 0
    lock = threading.Lock()

    class FakeResponse:
        def read(self) -> bytes:
            return b'{"postList": [], "postsCount": 0}'

    def fake_open(request, timeout):
        nonlocal active_calls, max_active_calls
        with lock:
            active_calls += 1
            max_active_calls = max(max_active_calls, active_calls)
        try:
            time.sleep(0.02)
            return FakeResponse()
        finally:
            with lock:
                active_calls -= 1

    clients = [
        CnblogsPostClient("a" * 64, opener=fake_open),
        CnblogsPostClient("a" * 64, opener=fake_open),
    ]
    threads = [threading.Thread(target=client.list_posts) for client in clients]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert max_active_calls == 1


def test_category_client_fetches_and_flattens_blog_categories():
    captured = {}

    class FakeResponse:
        def read(self) -> bytes:
            return (
                b'{"categories": ['
                b'{"categoryId": 10, "title": "Python", "children": ['
                b'{"categoryId": 11, "title": "Markdown"}'
                b"]},"
                b'{"categoryId": 20, "title": "Security"}'
                b"]}"
            )

        def getcode(self) -> int:
            return 200

    def fake_open(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["headers"] = dict(request.header_items())
        captured["timeout"] = timeout
        return FakeResponse()

    client = CnblogsCategoryClient("b" * 64, opener=fake_open)

    categories = client.get_categories()

    assert captured["url"] == "https://write.cnblogs.com/api/v2/blog-category-types/1/categories"
    assert captured["method"] == "GET"
    assert captured["headers"]["Authorization"] == f"Bearer {'b' * 64}"
    assert captured["headers"]["Authorization-type"] == "pat"
    assert [(item.category_id, item.title, item.display_name) for item in categories] == [
        (10, "Python", "Python"),
        (11, "Markdown", "Python / Markdown"),
        (20, "Security", "Security"),
    ]


def test_category_client_fetches_article_categories_with_type_path():
    captured = {}

    class FakeResponse:
        def read(self) -> bytes:
            return b'{"categories": []}'

    def fake_open(request, timeout):
        captured["url"] = request.full_url
        return FakeResponse()

    client = CnblogsCategoryClient("b" * 64, opener=fake_open)

    assert client.get_categories("article") == []
    assert captured["url"] == "https://write.cnblogs.com/api/v2/blog-category-types/2/categories"


def test_image_client_uploads_image_with_pat_multipart_body(tmp_path):
    captured = {}
    image = tmp_path / "a.png"
    image.write_bytes(b"png-data")

    class FakeResponse:
        def read(self) -> bytes:
            return b"https://img.example/a.png"

    def fake_open(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["headers"] = dict(request.header_items())
        captured["body"] = request.data
        captured["timeout"] = timeout
        return FakeResponse()

    token = "c" * 64
    client = CnblogsImageClient(token, opener=fake_open)

    url = client.upload_image(image)

    assert url == "https://img.example/a.png"
    assert captured["url"] == "https://write.cnblogs.com/api/posts/body/images"
    assert captured["method"] == "POST"
    assert captured["headers"]["Authorization"] == f"Bearer {token}"
    assert captured["headers"]["Authorization-type"] == "pat"
    assert captured["headers"]["Content-type"].startswith("multipart/form-data; boundary=")
    assert b'name="image"; filename="a.png"' in captured["body"]
    assert b"Content-Type: image/png" in captured["body"]
    assert b"png-data" in captured["body"]


def test_image_upload_error_helpers_classify_quota_and_unsupported_files():
    quota_error = RuntimeError('HTTP 403: {"detail":"1天只能上传 500 张图片"}')
    unsupported_error = RuntimeError('HTTP 400: {"detail":"只能上传图片文件"}')

    assert is_image_upload_quota_error(quota_error)
    assert is_non_retryable_image_upload_error(quota_error)
    assert is_unsupported_image_upload_error(unsupported_error)
    assert is_non_retryable_image_upload_error(unsupported_error)
    assert "额度已用完" in describe_image_upload_failure(Path("a.png"), quota_error)
    assert "WebP" in describe_image_upload_failure(Path("a.webp"), unsupported_error)


def test_upload_with_retry_can_skip_non_retryable_errors(tmp_path):
    image = tmp_path / "a.png"
    image.write_bytes(b"png")
    attempts = 0

    class BadClient:
        def new_media_object(self, file_path: Path) -> str:
            nonlocal attempts
            attempts += 1
            raise RuntimeError('HTTP 403: {"detail":"1天只能上传 500 张图片"}')

    with pytest.raises(RuntimeError, match="上传失败"):
        upload_with_retry(image, BadClient(), retries=3, retry_on=lambda exc: False)

    assert attempts == 1


def test_tag_client_fetches_and_flattens_tags():
    captured = {}

    class FakeResponse:
        def read(self) -> bytes:
            return b'{"tags": [{"id": 1, "name": "Python"}, {"tagId": 2, "tagName": "Markdown"}]}'

    def fake_open(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["headers"] = dict(request.header_items())
        captured["timeout"] = timeout
        return FakeResponse()

    client = CnblogsTagClient("d" * 64, opener=fake_open)

    tags = client.get_tags()

    assert captured["url"] == "https://write.cnblogs.com/api/tags/list"
    assert captured["method"] == "GET"
    assert captured["headers"]["Authorization"] == f"Bearer {'d' * 64}"
    assert captured["headers"]["Authorization-type"] == "pat"
    assert [(tag.tag_id, tag.name) for tag in tags] == [(1, "Python"), (2, "Markdown")]


def test_flatten_tags_accepts_plain_list_payload():
    tags = flatten_tags(
        [
            {"id": 1, "name": "Python"},
            {"tagId": 2, "tagName": "Markdown"},
            {"name": "NoId"},
        ]
    )

    assert [(tag.tag_id, tag.name) for tag in tags] == [(1, "Python"), (2, "Markdown")]


def test_parse_tag_names_deduplicates_and_validates_length():
    assert parse_tag_names(None) is None
    assert parse_tag_names(" Python,Markdown,python ") == ["Python", "Markdown"]

    try:
        parse_tag_names("x" * 51)
    except ValueError as exc:
        assert "标签长度" in str(exc)
    else:
        raise AssertionError("Expected tag length validation error")


def test_flatten_categories_accepts_plain_list_payload_and_name_fields():
    categories = flatten_categories(
        [
            {
                "id": 1,
                "name": "Root",
                "childCategories": [{"id": 2, "name": "Child"}],
            }
        ]
    )

    assert [(item.category_id, item.title, item.display_name) for item in categories] == [
        (1, "Root", "Root"),
        (2, "Child", "Root / Child"),
    ]


def test_default_config_path_uses_appdata(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))

    assert default_user_data_dir() == tmp_path / "Roaming" / "cnblogs-markdown-publisher"
    assert default_config_path() == tmp_path / "Roaming" / "cnblogs-markdown-publisher" / "config.json"
    assert default_associations_path() == tmp_path / "Roaming" / "cnblogs-markdown-publisher" / "post-associations.json"
    assert default_user_data_dir().exists()


def test_save_config_creates_default_appdata_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    config = BlogConnectionInfo.from_credentials("example-blog", "example-user", "meta-token")

    config_path = save_config(config)

    assert config_path == tmp_path / "Roaming" / "cnblogs-markdown-publisher" / "config.json"
    assert config_path.exists()
    assert load_config() == config


def test_save_api_token_creates_default_config_when_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))

    config_path = save_api_token("pat-token")
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    loaded = load_config()

    assert config_path == tmp_path / "Roaming" / "cnblogs-markdown-publisher" / "config.json"
    assert raw["AccessToken"].startswith("dpapi:")
    assert "Password" not in raw
    assert "ApiToken" not in raw
    assert loaded.api_token == "pat-token"
    assert loaded.password == "pat-token"
    assert loaded.blog_id == ""


def test_save_image_workers_creates_default_config_when_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))

    config_path = save_image_workers(6)
    loaded = load_config()

    assert config_path.exists()
    assert loaded.image_workers == 6
    assert loaded.api_token == ""
    assert loaded.password == ""


def test_save_connection_settings_creates_full_config_when_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))

    config_path = save_connection_settings(
        blog_id="example-blog",
        username="example-user",
        token="access-token",
        image_workers=7,
    )
    loaded = load_config()
    raw = json.loads(config_path.read_text(encoding="utf-8"))

    assert config_path == tmp_path / "Roaming" / "cnblogs-markdown-publisher" / "config.json"
    assert loaded.blog_url == "https://www.cnblogs.com/example-blog"
    assert loaded.metaweblog_url == "https://rpc.cnblogs.com/metaweblog/example-blog"
    assert loaded.blog_id == "example-blog"
    assert loaded.username == "example-user"
    assert loaded.password == "access-token"
    assert loaded.api_token == "access-token"
    assert loaded.image_workers == 7
    assert raw["AccessToken"].startswith("dpapi:")
    assert "Password" not in raw
    assert "ApiToken" not in raw


def test_save_connection_settings_preserves_existing_values_for_omitted_fields(tmp_path):
    config_path = tmp_path / "config.json"
    original = BlogConnectionInfo.from_credentials(
        "example-blog",
        "example-user",
        "meta-token",
        api_token="pat-token",
        image_workers=2,
    )
    save_config(original, config_path)

    save_connection_settings(token="new-access-token", image_workers=5, path=config_path)
    loaded = load_config(config_path)

    assert loaded.blog_id == "example-blog"
    assert loaded.username == "example-user"
    assert loaded.password == "new-access-token"
    assert loaded.api_token == "new-access-token"
    assert loaded.image_workers == 5


def test_upload_manifest_reuses_uploaded_image_only_while_content_matches(tmp_path):
    bundle_dir = tmp_path / "post"
    assets_dir = bundle_dir / "assets"
    assets_dir.mkdir(parents=True)
    image = assets_dir / "a.png"
    image.write_bytes(b"first")

    manifest = UploadManifest.load(bundle_dir)
    manifest.remember(image, "https://img.example/a.png")
    reloaded = UploadManifest.load(bundle_dir)

    assert reloaded.lookup(image) == "https://img.example/a.png"

    image.write_bytes(b"changed")

    assert reloaded.lookup(image) is None


def test_upload_manifest_reuses_uploaded_image_by_content_hash(tmp_path):
    bundle_dir = tmp_path / "post"
    assets_dir = bundle_dir / "assets"
    assets_dir.mkdir(parents=True)
    image = assets_dir / "a.png"
    renamed = assets_dir / "renamed.png"
    image.write_bytes(b"same-content")
    renamed.write_bytes(b"same-content")

    manifest = UploadManifest.load(bundle_dir)
    manifest.remember(image, "https://img.example/a.png")
    reloaded = UploadManifest.load(bundle_dir)

    assert reloaded.lookup(renamed) == "https://img.example/a.png"


def test_upload_manifest_forget_removes_cached_image(tmp_path):
    bundle_dir = tmp_path / "post"
    assets_dir = bundle_dir / "assets"
    assets_dir.mkdir(parents=True)
    image = assets_dir / "a.png"
    image.write_bytes(b"first")

    manifest = UploadManifest.load(bundle_dir)
    manifest.remember(image, "https://img.example/a.png")

    assert manifest.forget(image) is True
    assert UploadManifest.load(bundle_dir).lookup(image) is None
    assert manifest.forget(image) is False


def test_post_association_store_matches_same_source_file_after_content_changes(tmp_path):
    store_path = tmp_path / "post-associations.json"
    source = tmp_path / "post.md"
    source.write_text("# First", encoding="utf-8")

    store = PostAssociationStore.load(store_path)
    store.remember(source, post_id=123, title="First")
    reloaded = PostAssociationStore.load(store_path)
    match = reloaded.lookup(source)

    assert match is not None
    assert match.post_id == 123
    assert match.title == "First"

    source.write_text("# Changed", encoding="utf-8")

    changed = reloaded.lookup(source)

    assert changed is not None
    assert changed.post_id == 123
    assert changed.content_matches is False


def test_post_association_store_keeps_blogpost_and_article_ids_separate(tmp_path):
    store_path = tmp_path / "post-associations.json"
    source = tmp_path / "post.md"
    source.write_text("# First", encoding="utf-8")

    store = PostAssociationStore.load(store_path)
    store.remember(source, post_id=123, title="First", post_type="blogpost")
    store.remember(source, post_id=456, title="Article", post_type="article")
    reloaded = PostAssociationStore.load(store_path)

    blogpost = reloaded.lookup(source, post_type="随笔")
    article = reloaded.lookup(source, post_type="文章")

    assert blogpost is not None
    assert article is not None
    assert blogpost.post_id == 123
    assert blogpost.post_type == POST_TYPE_BLOG_POST
    assert article.post_id == 456
    assert article.post_type == POST_TYPE_ARTICLE


def test_electron_bridge_result_url_prefers_response_url_and_falls_back():
    from cnblog_tool.electron_bridge import _build_post_result_url

    config = BlogConnectionInfo.from_credentials(
        "example-blog",
        "example-user",
        "access-token",
    )

    assert (
        _build_post_result_url(config, 42, {"url": "https://www.cnblogs.com/example-blog/p/custom.html"})
        == "https://www.cnblogs.com/example-blog/p/custom.html"
    )
    assert _build_post_result_url(config, 42, {}) == "https://www.cnblogs.com/example-blog/p/42.html"


def test_electron_bridge_blocks_bundle_mutation_while_publish_is_active(tmp_path):
    import cnblog_tool.electron_bridge as bridge
    from cnblog_tool.bundle import UploadBundle

    bundle_id = "bundle-active"
    job_id = "job-active"
    bundle = UploadBundle(
        source_path=tmp_path / "post.md",
        bundle_dir=tmp_path / "upload" / "post",
        markdown_path=tmp_path / "upload" / "post" / "post-upload.md",
        assets_dir=tmp_path / "upload" / "post" / "assets",
    )
    bridge._BUNDLES[bundle_id] = bundle
    with bridge._JOBS_LOCK:
        bridge._JOBS[job_id] = threading.Event()
        bridge._JOB_BUNDLES[job_id] = bundle_id

    try:
        with pytest.raises(bridge.BridgeFailure, match="Publish is running"):
            bridge._ensure_bundle_not_publishing(bundle_id)
        with pytest.raises(bridge.BridgeFailure, match="Publish is running"):
            bridge._ensure_no_active_bundle_dir(bundle.bundle_dir)
    finally:
        bridge._BUNDLES.pop(bundle_id, None)
        with bridge._JOBS_LOCK:
            bridge._JOBS.pop(job_id, None)
            bridge._JOB_BUNDLES.pop(job_id, None)


def test_electron_bridge_emits_failed_asset_status_when_image_upload_fails(monkeypatch, tmp_path):
    import cnblog_tool.electron_bridge as bridge

    source_dir = tmp_path / "source"
    image_dir = source_dir / "images"
    source_dir.mkdir()
    image_dir.mkdir()
    (image_dir / "bad.png").write_bytes(b"not-image")
    markdown = source_dir / "post.md"
    markdown.write_text("![bad](images/bad.png)\n", encoding="utf-8")
    bundle = prepare_upload_bundle(markdown, tmp_path / "upload")
    bundle_id = "bundle-failed-image"
    bridge._BUNDLES[bundle_id] = bundle

    class BadImageClient:
        def __init__(self, _token: str) -> None:
            pass

        def new_media_object(self, _path: Path) -> str:
            raise RuntimeError('HTTP 400: {"detail":"只能上传图片文件"}')

    events = []
    config = BlogConnectionInfo(
        blog_url="",
        metaweblog_url="",
        blog_id="",
        username="",
        password="access-token",
        api_token="access-token",
    )
    monkeypatch.setattr(bridge, "_load_config_with_token", lambda: config)
    monkeypatch.setattr(bridge, "CnblogsImageClient", BadImageClient)
    monkeypatch.setattr(bridge, "_emit_event", lambda event, job_id, payload: events.append((event, job_id, payload)))

    try:
        bridge._run_publish_job(
            "job-failed-image",
            {
                "bundleId": bundle_id,
                "postType": "blogpost",
                "title": "Post",
                "publish": False,
                "imageWorkers": 1,
            },
            threading.Event(),
        )
    finally:
        bridge._BUNDLES.pop(bundle_id, None)

    asset_events = [payload for event, _job_id, payload in events if event == "publish.assetStatus"]
    assert any(payload["status"] == "uploading" for payload in asset_events)
    assert any(payload["status"] == "failed" for payload in asset_events)
    assert any(event == "publish.failed" for event, _job_id, _payload in events)


def test_electron_bridge_uploads_images_concurrently(monkeypatch, tmp_path):
    import cnblog_tool.electron_bridge as bridge

    source_dir = tmp_path / "source"
    image_dir = source_dir / "images"
    source_dir.mkdir()
    image_dir.mkdir()
    for name in ("a.png", "b.png", "c.png"):
        (image_dir / name).write_bytes(name.encode("utf-8"))
    markdown = source_dir / "post.md"
    markdown.write_text(
        "![a](images/a.png)\n![b](images/b.png)\n![c](images/c.png)\n",
        encoding="utf-8",
    )
    bundle = prepare_upload_bundle(markdown, tmp_path / "upload")
    bundle_id = "bundle-concurrent-images"
    bridge._BUNDLES[bundle_id] = bundle

    barrier = threading.Barrier(3)
    lock = threading.Lock()
    active = 0
    max_active = 0

    class SlowImageClient:
        def __init__(self, _token: str) -> None:
            pass

        def new_media_object(self, path: Path) -> str:
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            try:
                barrier.wait(timeout=2)
                return f"https://cdn.example/{path.name}"
            finally:
                with lock:
                    active -= 1

    class GoodPostClient:
        def __init__(self, _token: str) -> None:
            pass

        def update(self, payload: dict[str, object]) -> dict[str, object]:
            return {"id": payload.get("id", 42), "title": payload.get("title", "Post")}

    config = BlogConnectionInfo(
        blog_url="https://www.cnblogs.com/example",
        metaweblog_url="",
        blog_id="",
        username="",
        password="access-token",
        api_token="access-token",
    )
    events = []
    monkeypatch.setattr(bridge, "_load_config_with_token", lambda: config)
    monkeypatch.setattr(bridge, "CnblogsImageClient", SlowImageClient)
    monkeypatch.setattr(bridge, "CnblogsPostClient", GoodPostClient)
    monkeypatch.setattr(bridge.PostAssociationStore, "load", classmethod(lambda cls: PostAssociationStore(tmp_path / "post-associations.json")))
    monkeypatch.setattr(bridge, "_emit_event", lambda event, job_id, payload: events.append((event, job_id, payload)))

    try:
        bridge._run_publish_job(
            "job-concurrent-images",
            {
                "bundleId": bundle_id,
                "postType": "blogpost",
                "title": "Post",
                "publish": False,
                "imageWorkers": 3,
            },
            threading.Event(),
        )
    finally:
        bridge._BUNDLES.pop(bundle_id, None)

    assert max_active == 3
    assert any(event == "publish.succeeded" for event, _job_id, _payload in events)
