from __future__ import annotations

import os
import re
import sys
import threading
from pathlib import Path
from urllib.parse import unquote, urlparse

try:
    from PyQt5.QtCore import QThread, Qt, pyqtSignal
    from PyQt5.QtGui import QDragEnterEvent, QDropEvent, QFont
    from PyQt5.QtWidgets import (
        QAbstractItemView,
        QApplication,
        QButtonGroup,
        QCheckBox,
        QComboBox,
        QFileDialog,
        QFrame,
        QGridLayout,
        QHeaderView,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMessageBox,
        QPushButton,
        QProgressBar,
        QRadioButton,
        QScrollArea,
        QSpinBox,
        QListWidget,
        QListWidgetItem,
        QTableWidget,
        QTableWidgetItem,
        QTextEdit,
        QVBoxLayout,
        QWidget,
    )

    ALIGN_CENTER = Qt.AlignCenter
    CHECKED = Qt.Checked
    UNCHECKED = Qt.Unchecked
    USER_ROLE = Qt.UserRole
    ITEM_IS_USER_CHECKABLE = Qt.ItemIsUserCheckable
    NO_EDIT_TRIGGERS = QAbstractItemView.NoEditTriggers
    SELECT_ROWS = QAbstractItemView.SelectRows
    SINGLE_SELECTION = QAbstractItemView.SingleSelection
    EXTENDED_SELECTION = QAbstractItemView.ExtendedSelection
    STRETCH = QHeaderView.Stretch
    RESIZE_TO_CONTENTS = QHeaderView.ResizeToContents
    FRAME_NO_SHAPE = QFrame.NoFrame
    MESSAGE_BOX_YES = QMessageBox.Yes
    MESSAGE_BOX_NO = QMessageBox.No
    QT_MAJOR = 5
except ImportError as exc:  # pragma: no cover - depends on local GUI runtime.
    try:
        from PyQt6.QtCore import QThread, Qt, pyqtSignal
        from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QFont
        from PyQt6.QtWidgets import (
            QAbstractItemView,
            QApplication,
            QButtonGroup,
            QCheckBox,
            QComboBox,
            QFileDialog,
            QFrame,
            QGridLayout,
            QHeaderView,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QMainWindow,
            QMessageBox,
            QPushButton,
            QProgressBar,
            QRadioButton,
            QScrollArea,
            QSpinBox,
            QListWidget,
            QListWidgetItem,
            QTableWidget,
            QTableWidgetItem,
            QTextEdit,
            QVBoxLayout,
            QWidget,
        )

        ALIGN_CENTER = Qt.AlignmentFlag.AlignCenter
        CHECKED = Qt.CheckState.Checked
        UNCHECKED = Qt.CheckState.Unchecked
        USER_ROLE = Qt.ItemDataRole.UserRole
        ITEM_IS_USER_CHECKABLE = Qt.ItemFlag.ItemIsUserCheckable
        NO_EDIT_TRIGGERS = QAbstractItemView.EditTrigger.NoEditTriggers
        SELECT_ROWS = QAbstractItemView.SelectionBehavior.SelectRows
        SINGLE_SELECTION = QAbstractItemView.SelectionMode.SingleSelection
        EXTENDED_SELECTION = QAbstractItemView.SelectionMode.ExtendedSelection
        STRETCH = QHeaderView.ResizeMode.Stretch
        RESIZE_TO_CONTENTS = QHeaderView.ResizeMode.ResizeToContents
        FRAME_NO_SHAPE = QFrame.Shape.NoFrame
        MESSAGE_BOX_YES = QMessageBox.StandardButton.Yes
        MESSAGE_BOX_NO = QMessageBox.StandardButton.No
        QT_MAJOR = 6
    except ImportError:
        raise SystemExit("请先安装 PyQt5 或 PyQt6：pip install PyQt5") from exc

from .bundle import UploadBundle, default_upload_root, prepare_upload_bundle, remove_bundle_image
from .associations import PostAssociationStore
from .config import default_config_path, load_config, save_connection_settings
from .manifest import UploadManifest
from .markdown import process_markdown_file
from .metaweblog import MetaWeblogClient, upload_with_retry
from .post import (
    CnblogsCategoryClient,
    CnblogsImageClient,
    CnblogsPostClient,
    CnblogsTagClient,
    POST_TYPE_ARTICLE,
    POST_TYPE_BLOG_POST,
    PostCategory,
    PostSummary,
    PostTag,
    build_post_payload,
    describe_image_upload_failure,
    is_image_upload_quota_error,
    is_non_retryable_image_upload_error,
    parse_category_ids,
    parse_tag_names,
    post_type_label,
)


class DropArea(QFrame):
    file_dropped = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        self.setObjectName("dropArea")
        layout = QVBoxLayout(self)
        layout.setAlignment(ALIGN_CENTER)
        layout.setSpacing(6)
        layout.setContentsMargins(20, 24, 20, 24)
        self.title = QLabel("拖拽 Markdown 文件到这里")
        self.title.setObjectName("dropTitle")
        self.subtitle = QLabel("会自动创建 upload 副本并复制本地图片")
        self.subtitle.setObjectName("dropSubtitle")
        self.badge = QLabel("MD")
        self.badge.setObjectName("dropBadge")
        self.title.setAlignment(ALIGN_CENTER)
        self.subtitle.setAlignment(ALIGN_CENTER)
        self.badge.setAlignment(ALIGN_CENTER)
        self.title.setMinimumWidth(560)
        self.subtitle.setMinimumWidth(560)
        self.title.setWordWrap(False)
        self.subtitle.setWordWrap(False)
        layout.addWidget(self.badge)
        layout.addWidget(self.title)
        layout.addWidget(self.subtitle)

    def set_file_ready(self, source_path: Path, markdown_path: Path) -> None:
        self.setProperty("state", "ready")
        self.badge.setText("OK")
        self.title.setText(source_path.name)
        self.subtitle.setText(f"已生成上传副本：{markdown_path.name}")
        self.title.setToolTip(str(source_path))
        self.subtitle.setToolTip(str(markdown_path))

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.file_dropped.emit(Path(url.toLocalFile()))
                event.acceptProposedAction()
                return


class UploadWorker(QThread):
    progress = pyqtSignal(str)
    percent = pyqtSignal(int)
    succeeded = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(
        self,
        bundle: UploadBundle,
        *,
        title: str,
        post_id: int,
        category_ids: list[int] | None,
        tag_names: list[str] | None,
        publish: bool,
        post_type: int,
        post_settings: dict[str, object] | None = None,
        image_workers: int = 4,
    ) -> None:
        super().__init__()
        self.bundle = bundle
        self.title = title
        self.post_id = post_id
        self.category_ids = category_ids
        self.tag_names = tag_names
        self.publish = publish
        self.post_type = post_type
        self.post_settings = post_settings
        self.image_workers = max(1, min(image_workers, 8))

    def run(self) -> None:
        try:
            self.percent.emit(5)
            self.progress.emit("正在读取配置...")
            config = load_config()
            if not config.access_token:
                raise ValueError("未设置博客园访问令牌，请先在界面中保存 Token")

            total_images = len(self.bundle.copied_images)
            self.progress.emit("正在上传图片并生成 cnblog 副本...")
            image_client = CnblogsImageClient(config.access_token)
            metaweblog_fallback = MetaWeblogClient(config) if config.has_metaweblog_credentials else None
            manifest = UploadManifest.load(self.bundle.bundle_dir)
            cached_image_urls: dict[Path, str] = {}
            for relative_path in self.bundle.copied_images.values():
                image_path = (self.bundle.bundle_dir / unquote(relative_path)).resolve()
                cached_url = manifest.lookup(image_path)
                if cached_url is not None:
                    cached_image_urls[image_path] = cached_url
            upload_needed = max(total_images - len(cached_image_urls), 0)
            self.progress.emit(
                f"图片上传计划：复用 {len(cached_image_urls)} 张，实际上传 {upload_needed} 张"
            )

            progress_lock = threading.Lock()
            manifest_lock = threading.Lock()
            fallback_lock = threading.Lock()
            abort_uploads = threading.Event()
            started_images = 0
            uploaded_images = 0

            def next_started_index() -> int:
                nonlocal started_images
                with progress_lock:
                    started_images += 1
                    return started_images

            def mark_image_done() -> int:
                nonlocal uploaded_images
                with progress_lock:
                    uploaded_images += 1
                    done = uploaded_images
                self.percent.emit(10 + round(done * 60 / max(total_images, 1)))
                return done

            def upload_image(path: Path) -> str:
                if abort_uploads.is_set():
                    raise RuntimeError("图片上传已停止：检测到不可恢复的图片上传错误。")
                index = next_started_index()
                cached_url = cached_image_urls.get(path.resolve())
                if cached_url is not None:
                    done = mark_image_done()
                    self.progress.emit(f"复用已上传图片 {done}/{total_images}：{path.name}")
                    return cached_url
                self.progress.emit(f"开始上传图片 {index}/{total_images}：{path.name}")
                try:
                    url = upload_with_retry(
                        path,
                        image_client,
                        retry_on=lambda exc: not is_non_retryable_image_upload_error(exc),
                    )
                except Exception as exc:
                    if is_image_upload_quota_error(exc):
                        abort_uploads.set()
                        raise RuntimeError(describe_image_upload_failure(path, exc)) from exc
                    if metaweblog_fallback is None:
                        raise RuntimeError(describe_image_upload_failure(path, exc)) from exc
                    self.progress.emit(f"PAT 图片上传失败，改用 MetaWeblog：{describe_image_upload_failure(path, exc)}")
                    try:
                        with fallback_lock:
                            url = upload_with_retry(
                                path,
                                metaweblog_fallback,
                                retry_on=lambda exc: not is_non_retryable_image_upload_error(exc),
                            )
                    except Exception as fallback_exc:
                        if is_image_upload_quota_error(fallback_exc):
                            abort_uploads.set()
                        fallback_message = describe_image_upload_failure(path, fallback_exc)
                        raise RuntimeError(f"{fallback_message}\nPAT 错误：{exc}") from fallback_exc
                with manifest_lock:
                    manifest.remember(path, url)
                done = mark_image_done()
                self.progress.emit(f"图片上传完成 {done}/{total_images}：{path.name}")
                return url

            if total_images > 1 and self.image_workers > 1:
                self.progress.emit(f"图片并发上传已启用：{min(self.image_workers, total_images)} 个任务")
            processed = process_markdown_file(
                self.bundle.markdown_path,
                upload_image,
                max_workers=self.image_workers,
            )
            self.percent.emit(75)

            target_label = post_type_label(self.post_type)
            self.progress.emit(f"正在上传{target_label}...")
            self.percent.emit(85)
            post_client = CnblogsPostClient(config.access_token)
            base_post = post_client.get_post(self.post_id) if self.post_id > 0 else None
            payload = build_post_payload(
                processed.output_path,
                title=self.title or self.bundle.source_path.stem,
                post_id=self.post_id,
                category_ids=self.category_ids,
                tag_names=self.tag_names,
                publish=self.publish,
                post_settings=self.post_settings,
                base_post=base_post,
                post_type=self.post_type,
            )
            response = post_client.update(payload)
            post_id = response.get("id") or payload.get("id")
            post_title = response.get("title") or payload.get("title")
            try:
                mapped_post_id = int(post_id)
            except (TypeError, ValueError):
                mapped_post_id = -1
            if mapped_post_id > 0:
                PostAssociationStore.load().remember(
                    self.bundle.source_path,
                    post_id=mapped_post_id,
                    title=str(post_title or self.title or self.bundle.source_path.stem),
                    post_type=self.post_type,
                )
            self.percent.emit(100)
            self.succeeded.emit(f"{target_label}上传成功：postId={post_id}, title={post_title}")
        except Exception as exc:  # pragma: no cover - exercised manually.
            self.failed.emit(str(exc))


class CategoryWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, post_type: int, request_id: int) -> None:
        super().__init__()
        self.post_type = post_type
        self.request_id = request_id

    def run(self) -> None:
        try:
            config = load_config()
            if not config.access_token:
                raise ValueError("未设置博客园访问令牌，请先在设置中保存 Token")
            categories = CnblogsCategoryClient(config.access_token).get_categories(self.post_type)
            self.succeeded.emit(categories)
        except Exception as exc:  # pragma: no cover - exercised manually.
            self.failed.emit(str(exc))


class TagWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, post_type: int, request_id: int) -> None:
        super().__init__()
        self.post_type = post_type
        self.request_id = request_id

    def run(self) -> None:
        try:
            config = load_config()
            if not config.access_token:
                raise ValueError("未设置博客园访问令牌，请先在设置中保存 Token")
            tags = CnblogsTagClient(config.access_token).get_tags()
            self.succeeded.emit(tags)
        except Exception as exc:  # pragma: no cover - exercised manually.
            self.failed.emit(str(exc))


class PostListWorker(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, query: str, post_type: int) -> None:
        super().__init__()
        self.query = query
        self.post_type = post_type

    def run(self) -> None:
        try:
            config = load_config()
            if not config.access_token:
                raise ValueError("未设置博客园访问令牌，请先在设置中保存 Token")
            result = CnblogsPostClient(config.access_token).list_posts(
                page_index=1,
                page_size=20,
                search=self.query,
                post_type=self.post_type,
            )
            self.succeeded.emit(result.items)
        except Exception as exc:  # pragma: no cover - exercised manually.
            self.failed.emit(str(exc))


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.bundle: UploadBundle | None = None
        self.worker: UploadWorker | None = None
        self.category_worker: CategoryWorker | None = None
        self.tag_worker: TagWorker | None = None
        self.post_list_worker: PostListWorker | None = None
        self._category_workers: list[CategoryWorker] = []
        self._tag_workers: list[TagWorker] = []
        self._category_request_id = 0
        self._tag_request_id = 0
        self.categories: list[PostCategory] = []
        self.tags: list[PostTag] = []
        self.posts: list[PostSummary] = []
        self.category_refresh_show_message = False
        self.tag_refresh_show_message = False
        self.upload_root = default_upload_root()
        self.setWindowTitle("cnblog-tool 上传助手")
        self.setMinimumSize(1080, 760)
        self.resize(1440, 920)
        self._build_ui()
        self.refresh_token_status()
        self.refresh_categories(show_message=False)
        self.refresh_tags(show_message=False)

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        root.setMinimumWidth(1040)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(30, 26, 30, 26)
        layout.setSpacing(18)

        header_row = QHBoxLayout()
        header_row.setSpacing(16)
        brand = QVBoxLayout()
        brand.setSpacing(4)
        header = QLabel("博客园 Markdown 上传助手")
        header.setObjectName("header")
        subtitle = QLabel("随笔 / 文章发布工作台")
        subtitle.setObjectName("subtitle")
        brand.addWidget(header)
        brand.addWidget(subtitle)
        header_row.addLayout(brand)
        header_row.addStretch(1)
        self.token_status = QLabel("")
        self.token_status.setObjectName("statusBadge")
        self.token_status.setProperty("state", "unknown")
        self.token_status.setMinimumHeight(42)
        header_row.addWidget(self.token_status)
        self.settings_button = QPushButton("设置")
        self.settings_button.setObjectName("toolbarButton")
        self.settings_button.setMinimumWidth(104)
        self.settings_button.clicked.connect(self.toggle_settings)
        header_row.addWidget(self.settings_button)
        layout.addLayout(header_row)

        self.settings_panel = QFrame()
        self.settings_panel.setObjectName("settingsPanel")
        self.settings_panel.setVisible(False)
        settings_layout = QGridLayout(self.settings_panel)
        settings_layout.setContentsMargins(20, 18, 20, 18)
        settings_layout.setHorizontalSpacing(16)
        settings_layout.setVerticalSpacing(14)
        settings_layout.setColumnStretch(1, 1)

        self.blog_id_input = QLineEdit()
        self.blog_id_input.setPlaceholderText("博客 ID，例如 stulzq")

        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText("博客园用户名")

        self.token_input = QLineEdit()
        self.token_input.setEchoMode(QLineEdit.EchoMode.Password if QT_MAJOR == 6 else QLineEdit.Password)
        self.token_input.setPlaceholderText("粘贴博客园访问令牌，留空则不修改")

        self.image_workers_input = QSpinBox()
        self.image_workers_input.setRange(1, 8)
        self.image_workers_input.setValue(4)
        self.image_workers_input.setSuffix(" 个任务")
        self.image_workers_input.setToolTip("图片上传并发数，网络不稳定时可调小")
        try:
            config = load_config()
            self.blog_id_input.setText(config.blog_id)
            self.username_input.setText(config.username)
            self.image_workers_input.setValue(config.image_workers)
        except Exception:
            pass

        self.save_settings_button = QPushButton("保存设置")
        self.save_settings_button.setObjectName("secondary")
        self.save_settings_button.setMinimumWidth(126)
        self.save_settings_button.clicked.connect(self.save_settings)

        settings_layout.addWidget(QLabel("博客 ID"), 0, 0)
        settings_layout.addWidget(self.blog_id_input, 0, 1)
        settings_layout.addWidget(QLabel("用户名"), 1, 0)
        settings_layout.addWidget(self.username_input, 1, 1)
        settings_layout.addWidget(QLabel("博客园访问令牌"), 2, 0)
        settings_layout.addWidget(self.token_input, 2, 1)
        settings_layout.addWidget(QLabel("图片并发上传数"), 3, 0)
        settings_layout.addWidget(self.image_workers_input, 3, 1)
        settings_layout.addWidget(self.save_settings_button, 4, 1)
        layout.addWidget(self.settings_panel)

        workspace = QHBoxLayout()
        workspace.setSpacing(20)

        document_panel = QFrame()
        document_panel.setObjectName("mainPanel")
        document_panel.setMinimumWidth(700)
        document_layout = QVBoxLayout(document_panel)
        document_layout.setContentsMargins(24, 22, 24, 22)
        document_layout.setSpacing(16)
        document_title = QLabel("文档与发布")
        document_title.setObjectName("panelTitle")
        document_layout.addWidget(document_title)

        self.drop_area = DropArea()
        self.drop_area.setMinimumHeight(196)
        self.drop_area.file_dropped.connect(self.prepare_file)
        document_layout.addWidget(self.drop_area)

        form = QGridLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(14)
        form.setColumnStretch(1, 1)
        self.title_input = QLineEdit()
        self.title_input.setPlaceholderText("默认使用 Markdown 文件名")
        self.post_id_input = QLineEdit()
        self.post_id_input.setPlaceholderText("留空则新建随笔")
        self.post_id_label = QLabel("已有博文 ID")
        form.addWidget(QLabel("标题"), 0, 0)
        form.addWidget(self.title_input, 0, 1)
        form.addWidget(self.post_id_label, 1, 0)
        form.addWidget(self.post_id_input, 1, 1)

        target_modes = QHBoxLayout()
        target_modes.setSpacing(10)
        self.blog_post_radio = QRadioButton("随笔")
        self.blog_post_radio.setObjectName("choicePill")
        self.blog_post_radio.setChecked(True)
        self.article_radio = QRadioButton("文章")
        self.article_radio.setObjectName("choicePill")
        self.post_type_group = QButtonGroup(self)
        self.post_type_group.setExclusive(True)
        self.post_type_group.addButton(self.blog_post_radio, POST_TYPE_BLOG_POST)
        self.post_type_group.addButton(self.article_radio, POST_TYPE_ARTICLE)
        self.blog_post_radio.toggled.connect(self.on_post_type_changed)
        self.article_radio.toggled.connect(self.on_post_type_changed)
        target_modes.addWidget(self.blog_post_radio)
        target_modes.addWidget(self.article_radio)
        target_modes.addStretch(1)
        form.addWidget(QLabel("发布目标"), 2, 0)
        form.addLayout(target_modes, 2, 1)

        publish_modes = QHBoxLayout()
        publish_modes.setSpacing(10)
        self.publish_radio = QRadioButton("直接发布")
        self.publish_radio.setObjectName("choicePill")
        self.publish_radio.setChecked(True)
        self.draft_radio = QRadioButton("保存草稿")
        self.draft_radio.setObjectName("choicePill")
        self.publish_mode_group = QButtonGroup(self)
        self.publish_mode_group.setExclusive(True)
        self.publish_mode_group.addButton(self.publish_radio, 1)
        self.publish_mode_group.addButton(self.draft_radio, 0)
        publish_modes.addWidget(self.publish_radio)
        publish_modes.addWidget(self.draft_radio)
        publish_modes.addStretch(1)
        form.addWidget(QLabel("提交方式"), 3, 0)
        form.addLayout(publish_modes, 3, 1)
        document_layout.addLayout(form)

        advanced_header = QHBoxLayout()
        self.advanced_button = QPushButton("高级发布设置")
        self.advanced_button.setObjectName("toolbarButton")
        self.advanced_button.setMinimumWidth(154)
        self.advanced_button.clicked.connect(self.toggle_advanced_settings)
        self.advanced_status = QLabel("摘要、题图、访问权限等")
        self.advanced_status.setObjectName("summary")
        advanced_header.addWidget(self.advanced_button)
        advanced_header.addWidget(self.advanced_status)
        advanced_header.addStretch(1)
        document_layout.addLayout(advanced_header)

        self.advanced_panel = QFrame()
        self.advanced_panel.setObjectName("advancedPanel")
        self.advanced_panel.setVisible(False)
        advanced_layout = QGridLayout(self.advanced_panel)
        advanced_layout.setContentsMargins(18, 16, 18, 16)
        advanced_layout.setHorizontalSpacing(16)
        advanced_layout.setVerticalSpacing(14)
        advanced_layout.setColumnStretch(1, 1)

        self.description_input = QTextEdit()
        self.description_input.setPlaceholderText("摘要/描述，留空则不修改")
        self.description_input.setMaximumHeight(104)
        self.featured_image_input = QLineEdit()
        self.featured_image_input.setPlaceholderText("题图 URL，留空则不修改")
        self.entry_name_input = QLineEdit()
        self.entry_name_input.setPlaceholderText("URL Slug，只能使用字母、数字、-、_")
        self.access_password_input = QLineEdit()
        self.access_password_input.setEchoMode(QLineEdit.EchoMode.Password if QT_MAJOR == 6 else QLineEdit.Password)
        self.access_password_input.setPlaceholderText("访问密码，留空则不修改")
        self.access_permission_input = QComboBox()
        self.access_permission_input.addItem("所有人可见", 0)
        self.access_permission_input.addItem("登录用户可见", 8)
        self.access_permission_input.addItem("仅自己可见", 268435456)
        self.site_category_input = QLineEdit()
        self.site_category_input.setPlaceholderText("网站分类 ID，留空则不投稿到网站分类")

        self.display_home_checkbox = QCheckBox("显示在博客主页")
        self.display_home_checkbox.setChecked(True)
        self.allow_comments_checkbox = QCheckBox("允许评论")
        self.allow_comments_checkbox.setChecked(True)
        self.pinned_checkbox = QCheckBox("置顶")
        self.in_site_candidate_checkbox = QCheckBox("投稿至首页候选区")
        self.in_site_home_checkbox = QCheckBox("投稿至博客园首页")
        self.in_site_candidate_checkbox.toggled.connect(self.on_in_site_candidate_toggled)
        self.in_site_home_checkbox.toggled.connect(self.on_in_site_home_toggled)

        advanced_layout.addWidget(QLabel("摘要"), 0, 0)
        advanced_layout.addWidget(self.description_input, 0, 1, 1, 3)
        advanced_layout.addWidget(QLabel("题图 URL"), 1, 0)
        advanced_layout.addWidget(self.featured_image_input, 1, 1, 1, 3)
        advanced_layout.addWidget(QLabel("URL Slug"), 2, 0)
        advanced_layout.addWidget(self.entry_name_input, 2, 1)
        advanced_layout.addWidget(QLabel("访问权限"), 2, 2)
        advanced_layout.addWidget(self.access_permission_input, 2, 3)
        advanced_layout.addWidget(QLabel("访问密码"), 3, 0)
        advanced_layout.addWidget(self.access_password_input, 3, 1)
        advanced_layout.addWidget(QLabel("网站分类 ID"), 3, 2)
        advanced_layout.addWidget(self.site_category_input, 3, 3)
        advanced_layout.addWidget(self.display_home_checkbox, 4, 0)
        advanced_layout.addWidget(self.allow_comments_checkbox, 4, 1)
        advanced_layout.addWidget(self.pinned_checkbox, 4, 2)
        advanced_layout.addWidget(self.in_site_candidate_checkbox, 5, 0, 1, 2)
        advanced_layout.addWidget(self.in_site_home_checkbox, 5, 2, 1, 2)
        document_layout.addWidget(self.advanced_panel)

        post_header = QHBoxLayout()
        self.post_header_title = QLabel("已有随笔")
        self.post_header_title.setObjectName("panelTitle")
        post_header.addWidget(self.post_header_title)
        post_header.addStretch(1)
        self.search_posts_button = QPushButton("搜索")
        self.search_posts_button.setObjectName("compactButton")
        self.search_posts_button.setMinimumWidth(86)
        self.search_posts_button.clicked.connect(self.search_posts)
        self.use_selected_post_button = QPushButton("使用选中")
        self.use_selected_post_button.setObjectName("compactButton")
        self.use_selected_post_button.setMinimumWidth(116)
        self.use_selected_post_button.clicked.connect(self.use_selected_post)
        post_header.addWidget(self.search_posts_button)
        post_header.addWidget(self.use_selected_post_button)
        document_layout.addLayout(post_header)

        self.post_search_input = QLineEdit()
        self.post_search_input.setPlaceholderText("搜索标题，选中后作为更新目标")
        self.post_search_input.returnPressed.connect(self.search_posts)
        self.post_table = QTableWidget(0, 3)
        self.post_table.setHorizontalHeaderLabels(["ID", "标题", "状态"])
        self.post_table.setEditTriggers(NO_EDIT_TRIGGERS)
        self.post_table.setSelectionBehavior(SELECT_ROWS)
        self.post_table.setSelectionMode(SINGLE_SELECTION)
        self.post_table.setAlternatingRowColors(True)
        self.post_table.verticalHeader().setVisible(False)
        self.post_table.verticalHeader().setDefaultSectionSize(46)
        self.post_table.horizontalHeader().setSectionResizeMode(0, RESIZE_TO_CONTENTS)
        self.post_table.horizontalHeader().setSectionResizeMode(1, STRETCH)
        self.post_table.horizontalHeader().setSectionResizeMode(2, RESIZE_TO_CONTENTS)
        self.post_table.setMaximumHeight(196)
        self.post_table.cellDoubleClicked.connect(lambda _row, _col: self.use_selected_post())
        self.post_status = QLabel("可搜索远程随笔并选择更新目标")
        self.post_status.setObjectName("summary")
        document_layout.addWidget(self.post_search_input)
        document_layout.addWidget(self.post_table)
        document_layout.addWidget(self.post_status)

        actions = QHBoxLayout()
        self.choose_button = QPushButton("选择文件")
        self.choose_button.setObjectName("toolbarButton")
        self.choose_button.setMinimumWidth(112)
        self.choose_button.clicked.connect(self.choose_file)
        self.open_button = QPushButton("打开 upload 目录")
        self.open_button.setObjectName("toolbarButton")
        self.open_button.setMinimumWidth(158)
        self.open_button.clicked.connect(self.open_upload_dir)
        self.upload_button = QPushButton("一键上传随笔")
        self.upload_button.setObjectName("primaryAction")
        self.upload_button.setMinimumWidth(142)
        self.upload_button.setEnabled(False)
        self.upload_button.clicked.connect(self.upload_current)
        actions.addWidget(self.choose_button)
        actions.addWidget(self.open_button)
        actions.addStretch(1)
        actions.addWidget(self.upload_button)
        document_layout.addLayout(actions)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("等待上传")
        self.progress_bar.setProperty("state", "idle")
        document_layout.addWidget(self.progress_bar)

        self.summary = QLabel(f"upload 目录：{self.upload_root}")
        self.summary.setObjectName("summary")
        self.summary.setWordWrap(True)
        document_layout.addWidget(self.summary)
        document_layout.addStretch(1)
        workspace.addWidget(document_panel, stretch=3)

        resource_panel = QFrame()
        resource_panel.setObjectName("sidePanel")
        resource_panel.setMinimumWidth(420)
        resource_layout = QVBoxLayout(resource_panel)
        resource_layout.setContentsMargins(24, 22, 24, 22)
        resource_layout.setSpacing(14)
        assets_header = QHBoxLayout()
        assets_title = QLabel("图片资源")
        assets_title.setObjectName("panelTitle")
        assets_header.addWidget(assets_title)
        assets_header.addStretch(1)
        self.delete_asset_button = QPushButton("删除选中")
        self.delete_asset_button.setObjectName("danger")
        self.delete_asset_button.setMinimumWidth(112)
        self.delete_asset_button.setEnabled(False)
        self.delete_asset_button.clicked.connect(self.delete_selected_assets)
        assets_header.addWidget(self.delete_asset_button)
        self.asset_status = QLabel("尚未选择文件")
        self.asset_status.setObjectName("summary")
        self.asset_table = QTableWidget(0, 2)
        self.asset_table.setHorizontalHeaderLabels(["路径", "状态"])
        self.asset_table.setEditTriggers(NO_EDIT_TRIGGERS)
        self.asset_table.setSelectionBehavior(SELECT_ROWS)
        self.asset_table.setSelectionMode(EXTENDED_SELECTION)
        self.asset_table.setAlternatingRowColors(True)
        self.asset_table.verticalHeader().setVisible(False)
        self.asset_table.verticalHeader().setDefaultSectionSize(46)
        self.asset_table.horizontalHeader().setSectionResizeMode(0, STRETCH)
        self.asset_table.horizontalHeader().setSectionResizeMode(1, RESIZE_TO_CONTENTS)
        self.asset_table.setMaximumHeight(224)
        self.asset_table.itemSelectionChanged.connect(self.update_asset_actions)
        resource_layout.addLayout(assets_header)
        resource_layout.addWidget(self.asset_status)
        resource_layout.addWidget(self.asset_table)
        asset_divider = QFrame()
        asset_divider.setObjectName("sectionDivider")
        asset_divider.setFixedHeight(1)
        resource_layout.addWidget(asset_divider)

        tag_header = QHBoxLayout()
        tag_title = QLabel("标签")
        tag_title.setObjectName("panelTitle")
        tag_header.addWidget(tag_title)
        tag_header.addStretch(1)
        self.refresh_tags_button = QPushButton("刷新")
        self.refresh_tags_button.setObjectName("compactButton")
        self.refresh_tags_button.setMinimumWidth(78)
        self.refresh_tags_button.clicked.connect(lambda: self.refresh_tags(show_message=True))
        self.clear_tags_button = QPushButton("清空")
        self.clear_tags_button.setObjectName("compactButton")
        self.clear_tags_button.setMinimumWidth(78)
        self.clear_tags_button.clicked.connect(self.clear_tags)
        tag_header.addWidget(self.refresh_tags_button)
        tag_header.addWidget(self.clear_tags_button)
        resource_layout.addLayout(tag_header)

        self.tag_filter_input = QLineEdit()
        self.tag_filter_input.setPlaceholderText("搜索标签")
        self.tag_filter_input.textChanged.connect(self.filter_tags)
        self.tag_list = QListWidget()
        self.tag_list.setAlternatingRowColors(True)
        self.tag_list.setSpacing(4)
        self.tag_list.setMaximumHeight(154)
        self.tag_status = QLabel("标签：未读取")
        self.tag_status.setObjectName("categoryStatus")
        self.tag_input = QLineEdit()
        self.tag_input.setPlaceholderText("新增/手填标签，多个用英文逗号分隔")
        resource_layout.addWidget(self.tag_filter_input)
        resource_layout.addWidget(self.tag_list)
        resource_layout.addWidget(self.tag_status)
        resource_layout.addWidget(self.tag_input)
        tag_divider = QFrame()
        tag_divider.setObjectName("sectionDivider")
        tag_divider.setFixedHeight(1)
        resource_layout.addWidget(tag_divider)

        category_header = QHBoxLayout()
        category_title = QLabel("分类")
        category_title.setObjectName("panelTitle")
        category_header.addWidget(category_title)
        category_header.addStretch(1)
        self.refresh_categories_button = QPushButton("刷新")
        self.refresh_categories_button.setObjectName("compactButton")
        self.refresh_categories_button.setMinimumWidth(78)
        self.refresh_categories_button.clicked.connect(lambda: self.refresh_categories(show_message=True))
        self.clear_categories_button = QPushButton("清空")
        self.clear_categories_button.setObjectName("compactButton")
        self.clear_categories_button.setMinimumWidth(78)
        self.clear_categories_button.clicked.connect(self.clear_categories)
        category_header.addWidget(self.refresh_categories_button)
        category_header.addWidget(self.clear_categories_button)
        resource_layout.addLayout(category_header)

        self.category_filter_input = QLineEdit()
        self.category_filter_input.setPlaceholderText("搜索分类")
        self.category_filter_input.textChanged.connect(self.filter_categories)
        self.category_list = QListWidget()
        self.category_list.setAlternatingRowColors(True)
        self.category_list.setSpacing(4)
        self.category_status = QLabel("分类：未读取")
        self.category_status.setObjectName("categoryStatus")
        self.category_input = QLineEdit()
        self.category_input.setPlaceholderText("高级选项：手填分类 ID，例如 1,2")
        resource_layout.addWidget(self.category_filter_input)
        resource_layout.addWidget(self.category_list, stretch=1)
        resource_layout.addWidget(self.category_status)
        resource_layout.addWidget(self.category_input)
        workspace.addWidget(resource_panel, stretch=2)
        layout.addLayout(workspace, stretch=1)

        detail_row = QHBoxLayout()
        self.details_button = QPushButton("查看处理详情")
        self.details_button.setObjectName("toolbarButton")
        self.details_button.setMinimumWidth(138)
        self.details_button.clicked.connect(self.toggle_details)
        detail_row.addWidget(self.details_button)
        detail_row.addStretch(1)
        self.watermark = QLabel("cnblog-tool Python")
        self.watermark.setObjectName("watermark")
        detail_row.addWidget(self.watermark)
        layout.addLayout(detail_row)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("处理和上传记录")
        self.log.setMaximumHeight(190)
        self.log.setVisible(False)
        layout.addWidget(self.log)

        scroll = QScrollArea()
        scroll.setObjectName("viewport")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(FRAME_NO_SHAPE)
        scroll.setWidget(root)
        self.setCentralWidget(scroll)
        self.setStyleSheet(
            """
            QMainWindow {
                background: #eef3f7;
            }
            QScrollArea#viewport {
                border: 0;
                background: #eef3f7;
            }
            QWidget#root {
                background: #eef3f7;
                color: #182234;
                font-family: "Microsoft YaHei UI", "Segoe UI";
                font-size: 18px;
            }
            QLabel {
                color: #243044;
                font-size: 18px;
            }
            QLabel#header {
                font-size: 36px;
                font-weight: 800;
                color: #111827;
            }
            QLabel#subtitle {
                color: #5f6f86;
                font-size: 17px;
            }
            QLabel#panelTitle {
                font-size: 22px;
                font-weight: 750;
                color: #111827;
                padding-bottom: 2px;
            }
            QLabel#watermark {
                color: #62748c;
                font-size: 16px;
                font-weight: 700;
                letter-spacing: 0;
                padding: 8px 2px;
            }
            QLabel#statusBadge {
                background: #ffffff;
                border: 1px solid #c8d4e2;
                border-radius: 8px;
                color: #334155;
                font-size: 16px;
                font-weight: 700;
                padding: 9px 16px;
            }
            QLabel#statusBadge[state="ready"] {
                background: #e9f8ef;
                border-color: #86d39d;
                color: #14532d;
            }
            QLabel#statusBadge[state="partial"] {
                background: #fff7e6;
                border-color: #f4bf64;
                color: #854d0e;
            }
            QLabel#statusBadge[state="error"] {
                background: #fff1f2;
                border-color: #fda4af;
                color: #be123c;
            }
            QFrame#mainPanel,
            QFrame#sidePanel,
            QFrame#settingsPanel,
            QFrame#advancedPanel {
                border: 1px solid #cbd7e6;
                border-radius: 8px;
                background: #ffffff;
            }
            QFrame#mainPanel {
                border-top: 4px solid #2764b0;
            }
            QFrame#sidePanel {
                border-top: 4px solid #2f7d62;
            }
            QFrame#settingsPanel {
                background: #f8fbff;
                border-top: 3px solid #6c82a0;
            }
            QFrame#advancedPanel {
                background: #fbfcff;
            }
            QFrame#dropArea {
                border: 2px dashed #6b8fc6;
                border-radius: 8px;
                background: #f6f9fd;
                min-height: 196px;
            }
            QFrame#dropArea[state="ready"] {
                border: 2px solid #2f7d62;
                background: #f2faf6;
            }
            QFrame#sectionDivider {
                background: #e4ecf4;
                border: 0;
                margin-top: 4px;
                margin-bottom: 4px;
            }
            QLabel#dropBadge {
                background: #e8f0fb;
                border: 1px solid #bdd0ea;
                border-radius: 8px;
                color: #1f4f85;
                font-size: 18px;
                font-weight: 900;
                padding: 8px 18px;
            }
            QFrame#dropArea[state="ready"] QLabel#dropBadge {
                background: #ddf4e8;
                border-color: #9fd6b5;
                color: #176242;
            }
            QLabel#dropTitle {
                font-size: 26px;
                font-weight: 800;
                color: #173b68;
            }
            QLabel#dropSubtitle {
                font-size: 18px;
                color: #53677f;
            }
            QLabel#summary,
            QLabel#categoryStatus {
                color: #53657a;
                font-size: 17px;
            }
            QLineEdit,
            QComboBox,
            QSpinBox,
            QTextEdit,
            QListWidget,
            QTableWidget {
                background: #fbfcfe;
                border: 1px solid #c6d2e1;
                border-radius: 6px;
                color: #172033;
                font-size: 18px;
                padding: 10px 12px;
                selection-background-color: #dceafe;
                selection-color: #172554;
            }
            QLineEdit:focus,
            QComboBox:focus,
            QSpinBox:focus,
            QTextEdit:focus,
            QListWidget:focus,
            QTableWidget:focus {
                border: 1px solid #2566b3;
                background: #ffffff;
            }
            QLineEdit,
            QComboBox,
            QSpinBox {
                min-height: 42px;
            }
            QComboBox {
                padding-right: 28px;
            }
            QComboBox::drop-down {
                border: 0;
                width: 30px;
            }
            QSpinBox::up-button,
            QSpinBox::down-button {
                width: 30px;
                border: 0;
                background: #eef4fb;
            }
            QTextEdit {
                line-height: 150%;
            }
            QTableWidget {
                padding: 0;
                gridline-color: #e6edf5;
                alternate-background-color: #f7f9fc;
                outline: 0;
            }
            QTableWidget::item {
                padding: 9px 12px;
                border: 0;
            }
            QTableWidget::item:selected {
                background: #e2eefc;
                color: #12335c;
            }
            QHeaderView::section {
                background: #eef3f8;
                border: 0;
                border-bottom: 1px solid #cdd8e6;
                color: #334155;
                font-size: 17px;
                padding: 11px;
                font-weight: 750;
            }
            QListWidget {
                padding: 6px;
                outline: 0;
                alternate-background-color: #f6f9fd;
            }
            QListWidget::item {
                border-radius: 6px;
                min-height: 40px;
                padding: 7px 10px;
                color: #243247;
            }
            QListWidget::item:hover {
                background: #edf5fb;
            }
            QListWidget::item:selected {
                background: #e2eefc;
                color: #12335c;
            }
            QProgressBar {
                background: #f8fafc;
                border: 1px solid #c6d2e1;
                border-radius: 6px;
                min-height: 36px;
                text-align: center;
                color: #1f2937;
                font-size: 17px;
                font-weight: 800;
            }
            QProgressBar::chunk {
                background: #2566b3;
                border-radius: 5px;
            }
            QProgressBar[state="success"]::chunk { background: #16a34a; }
            QProgressBar[state="failed"]::chunk { background: #dc2626; }
            QProgressBar[state="idle"]::chunk { background: #94a3b8; }
            QPushButton {
                background: #2566b3;
                color: white;
                border: 0;
                border-radius: 6px;
                font-size: 18px;
                min-height: 42px;
                padding: 10px 20px;
                font-weight: 750;
            }
            QPushButton:disabled {
                background: #cbd5e1;
                color: #f8fafc;
            }
            QPushButton:hover:!disabled {
                background: #1d5597;
            }
            QPushButton#primaryAction {
                background: #1f7a54;
                font-size: 19px;
                min-height: 50px;
                padding: 12px 28px;
            }
            QPushButton#primaryAction:hover:!disabled {
                background: #176242;
            }
            QPushButton#primaryAction:disabled {
                background: #b7c2cf;
                color: #ffffff;
            }
            QPushButton#secondary {
                background: #ffffff;
                border: 1px solid #b8c6d8;
                color: #243247;
                font-weight: 750;
            }
            QPushButton#secondary:hover:!disabled {
                background: #edf4fb;
                border-color: #7292bd;
            }
            QPushButton#secondary:disabled {
                background: #f1f5f9;
                color: #98a2b3;
            }
            QPushButton#toolbarButton,
            QPushButton#compactButton {
                background: #ffffff;
                border: 1px solid #b8c6d8;
                color: #243247;
                font-weight: 750;
            }
            QPushButton#toolbarButton {
                min-height: 40px;
                font-size: 17px;
                padding: 9px 18px;
            }
            QPushButton#compactButton {
                min-height: 34px;
                font-size: 16px;
                padding: 7px 13px;
            }
            QPushButton#toolbarButton:hover:!disabled,
            QPushButton#compactButton:hover:!disabled {
                background: #edf4fb;
                border-color: #7292bd;
            }
            QPushButton#toolbarButton:disabled,
            QPushButton#compactButton:disabled {
                background: #f1f5f9;
                color: #98a2b3;
            }
            QPushButton#danger {
                background: #fff6f4;
                border: 1px solid #efb1a6;
                color: #b42318;
                font-weight: 750;
                min-height: 34px;
                font-size: 16px;
                padding: 7px 13px;
            }
            QPushButton#danger:hover:!disabled {
                background: #ffebe6;
                border-color: #d97868;
            }
            QPushButton#danger:disabled {
                background: #f8fafc;
                border: 1px solid #d6dee9;
                color: #a0acba;
            }
            QRadioButton {
                spacing: 10px;
                color: #243247;
                font-size: 18px;
            }
            QRadioButton#choicePill {
                background: #f8fafc;
                border: 1px solid #c6d2e1;
                border-radius: 8px;
                color: #243247;
                font-weight: 750;
                min-height: 38px;
                padding: 7px 18px;
                spacing: 0;
            }
            QRadioButton#choicePill:hover {
                background: #edf4fb;
                border-color: #7f99bb;
            }
            QRadioButton#choicePill:checked {
                background: #173b68;
                border-color: #173b68;
                color: #ffffff;
            }
            QRadioButton#choicePill::indicator {
                width: 0px;
                height: 0px;
                border: 0px;
            }
            QCheckBox {
                spacing: 10px;
                color: #243247;
                font-size: 18px;
            }
            QCheckBox::indicator {
                width: 20px;
                height: 20px;
                border-radius: 4px;
            }
            QCheckBox::indicator:checked {
                background: #2563eb;
                border: 1px solid #2563eb;
            }
            QCheckBox::indicator:unchecked {
                background: #ffffff;
                border: 1px solid #98a8bc;
            }
            QScrollBar:vertical {
                background: #eef3f7;
                width: 13px;
                margin: 0;
            }
            QScrollBar::handle:vertical {
                background: #b7c5d4;
                border-radius: 6px;
                min-height: 42px;
            }
            QScrollBar::handle:vertical:hover {
                background: #8fa4bf;
            }
            QScrollBar::add-line:vertical,
            QScrollBar::sub-line:vertical {
                height: 0;
                border: 0;
            }
            """
        )

    def choose_file(self) -> None:
        file_name, _ = QFileDialog.getOpenFileName(
            self,
            "选择 Markdown 文件",
            str(Path.cwd()),
            "Markdown 文件 (*.md *.mkd *.markdown)",
        )
        if file_name:
            self.prepare_file(Path(file_name))

    def current_post_type(self) -> int:
        return POST_TYPE_ARTICLE if self.article_radio.isChecked() else POST_TYPE_BLOG_POST

    def current_post_type_label(self) -> str:
        return post_type_label(self.current_post_type())

    def on_post_type_changed(self, checked: bool) -> None:
        if not checked or not hasattr(self, "post_status"):
            return
        target_label = self.current_post_type_label()
        self.post_id_input.setPlaceholderText(f"留空则新建{target_label}")
        self.post_header_title.setText(f"已有{target_label}")
        self.post_search_input.setPlaceholderText(f"搜索{target_label}标题，选中后作为更新目标")
        self.upload_button.setText(f"一键上传{target_label}")
        self.posts = []
        self.post_table.setRowCount(0)
        if self.bundle is None:
            self.post_id_input.clear()
            self.post_status.setText(f"可搜索远程{target_label}并选择更新目标")
        else:
            self.apply_post_association()
        self.refresh_categories(show_message=False)
        self.refresh_tags(show_message=False)

    def prepare_file(self, path: Path) -> None:
        try:
            self.bundle = prepare_upload_bundle(path, self.upload_root)
        except Exception as exc:
            QMessageBox.warning(self, "处理失败", str(exc))
            return

        self.title_input.setText(self.bundle.source_path.stem)
        self.upload_button.setEnabled(True)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("等待上传")
        self.set_progress_state("idle")
        self.summary.setText(f"已生成副本：{self.bundle.markdown_path}")
        self.drop_area.set_file_ready(self.bundle.source_path, self.bundle.markdown_path)
        self.refresh_widget_style(self.drop_area)
        self.populate_asset_table()
        self.log.clear()
        self.apply_post_association()
        self.append_log(f"源文件：{self.bundle.source_path}")
        self.append_log(f"副本：{self.bundle.markdown_path}")
        self.append_log(f"图片目录：{self.bundle.assets_dir}")
        self.append_log(f"已复制图片：{len(self.bundle.copied_images)}")
        for source, target in self.bundle.copied_images.items():
            self.append_log(f"  {source} -> {target}")
        if self.bundle.skipped_images:
            self.append_log(f"跳过远程/Data URL 图片：{len(self.bundle.skipped_images)}")
        if self.bundle.missing_images:
            self.append_log(f"缺失图片：{', '.join(self.bundle.missing_images)}")
            self.set_details_visible(True)

    def apply_post_association(self) -> None:
        if self.bundle is None:
            return
        target_type = self.current_post_type()
        target_label = self.current_post_type_label()
        association = PostAssociationStore.load().lookup(
            self.bundle.source_path,
            post_type=target_type,
        )
        if association is None:
            self.post_id_input.clear()
            self.post_status.setText(f"{target_label}：未找到本地关联，可搜索远程{target_label}")
            return
        self.post_id_input.setText(str(association.post_id))
        if association.title and self.title_input.text().strip() == self.bundle.source_path.stem:
            self.title_input.setText(association.title)
        suffix = "" if association.content_matches else "，本地内容已变化"
        self.post_status.setText(f"{target_label}：已自动关联 ID {association.post_id}{suffix}")
        self.append_log(f"已自动关联远程{target_label}：{association.post_id}{suffix}")

    def search_posts(self) -> None:
        target_type = self.current_post_type()
        target_label = self.current_post_type_label()
        try:
            config = load_config()
        except Exception as exc:
            self.post_status.setText(f"{target_label}：配置不可用")
            QMessageBox.warning(self, "配置不可用", str(exc))
            return
        if not config.access_token:
            self.post_status.setText(f"{target_label}：请先保存博客园访问令牌")
            QMessageBox.warning(self, "缺少 Token", "请先在设置中保存博客园访问令牌。")
            return

        self.search_posts_button.setEnabled(False)
        self.post_status.setText(f"{target_label}：正在搜索...")
        self.post_list_worker = PostListWorker(self.post_search_input.text().strip(), target_type)
        self.post_list_worker.succeeded.connect(self.on_posts_loaded)
        self.post_list_worker.failed.connect(self.on_posts_failed)
        self.post_list_worker.finished.connect(lambda: self.search_posts_button.setEnabled(True))
        self.post_list_worker.start()

    def on_posts_loaded(self, posts: object) -> None:
        target_label = self.current_post_type_label()
        self.posts = list(posts) if isinstance(posts, list) else []
        self.post_table.setRowCount(len(self.posts))
        for row, post in enumerate(self.posts):
            id_item = QTableWidgetItem(str(post.post_id))
            id_item.setData(USER_ROLE, post.post_id)
            title_item = QTableWidgetItem(post.title)
            status_item = QTableWidgetItem(post.status_text)
            self.post_table.setItem(row, 0, id_item)
            self.post_table.setItem(row, 1, title_item)
            self.post_table.setItem(row, 2, status_item)
        if self.posts:
            self.post_status.setText(f"{target_label}：已找到 {len(self.posts)} 篇，双击或点“使用选中”")
            self.append_log(f"已搜索到{target_label}：{len(self.posts)} 篇")
        else:
            self.post_status.setText(f"{target_label}：没有匹配结果")

    def on_posts_failed(self, message: str) -> None:
        target_label = self.current_post_type_label()
        self.post_status.setText(f"{target_label}：搜索失败")
        self.append_log(f"搜索{target_label}失败：{message}")
        QMessageBox.warning(self, f"搜索{target_label}失败", message)

    def use_selected_post(self) -> None:
        target_label = self.current_post_type_label()
        row = self.post_table.currentRow()
        if row < 0:
            QMessageBox.information(self, f"未选择{target_label}", f"请先在{target_label}列表中选择一行。")
            return
        id_item = self.post_table.item(row, 0)
        title_item = self.post_table.item(row, 1)
        if id_item is None:
            return
        post_id = int(id_item.data(USER_ROLE) or id_item.text())
        self.post_id_input.setText(str(post_id))
        if title_item is not None and not self.title_input.text().strip():
            self.title_input.setText(title_item.text())
        self.post_status.setText(f"{target_label}：已选择更新 ID {post_id}")
        self.append_log(f"已选择更新{target_label}：{post_id}")

    def refresh_categories(self, show_message: bool = True) -> None:
        self.category_refresh_show_message = show_message
        self._category_request_id += 1
        request_id = self._category_request_id
        target_label = self.current_post_type_label()
        try:
            config = load_config()
        except Exception as exc:
            self.category_worker = None
            self.category_status.setText(f"{target_label}分类：配置不可用")
            self.refresh_categories_button.setEnabled(True)
            self.set_category_loading(False)
            if show_message:
                QMessageBox.warning(self, "配置不可用", str(exc))
            return
        if not config.access_token:
            self.category_worker = None
            self.category_status.setText(f"{target_label}分类：请先保存博客园访问令牌")
            self.refresh_categories_button.setEnabled(True)
            self.set_category_loading(False)
            if show_message:
                QMessageBox.warning(self, "缺少 Token", "请先在设置中保存博客园访问令牌。")
            return

        self.refresh_categories_button.setEnabled(False)
        self.set_category_loading(True)
        self.category_status.setText(f"{target_label}分类：正在读取...")
        worker = CategoryWorker(self.current_post_type(), request_id)
        self.category_worker = worker
        self._category_workers.append(worker)
        worker.succeeded.connect(self.on_categories_loaded)
        worker.failed.connect(self.on_categories_failed)
        worker.finished.connect(self.on_category_worker_finished)
        worker.start()

    def refresh_tags(self, show_message: bool = True) -> None:
        self.tag_refresh_show_message = show_message
        self._tag_request_id += 1
        request_id = self._tag_request_id
        target_label = self.current_post_type_label()
        try:
            config = load_config()
        except Exception as exc:
            self.tag_worker = None
            self.tag_status.setText(f"{target_label}标签：配置不可用")
            self.refresh_tags_button.setEnabled(True)
            self.set_tag_loading(False)
            if show_message:
                QMessageBox.warning(self, "配置不可用", str(exc))
            return
        if not config.access_token:
            self.tag_worker = None
            self.tag_status.setText(f"{target_label}标签：请先保存博客园访问令牌")
            self.refresh_tags_button.setEnabled(True)
            self.set_tag_loading(False)
            if show_message:
                QMessageBox.warning(self, "缺少 Token", "请先在设置中保存博客园访问令牌。")
            return

        self.refresh_tags_button.setEnabled(False)
        self.set_tag_loading(True)
        self.tag_status.setText(f"{target_label}标签：正在读取...")
        worker = TagWorker(self.current_post_type(), request_id)
        self.tag_worker = worker
        self._tag_workers.append(worker)
        worker.succeeded.connect(self.on_tags_loaded)
        worker.failed.connect(self.on_tags_failed)
        worker.finished.connect(self.on_tag_worker_finished)
        worker.start()

    def is_current_category_response(self) -> bool:
        worker = self.sender()
        return (
            worker is self.category_worker
            and getattr(worker, "request_id", None) == self._category_request_id
            and getattr(worker, "post_type", None) == self.current_post_type()
        )

    def is_current_tag_response(self) -> bool:
        worker = self.sender()
        return (
            worker is self.tag_worker
            and getattr(worker, "request_id", None) == self._tag_request_id
            and getattr(worker, "post_type", None) == self.current_post_type()
        )

    def on_category_worker_finished(self) -> None:
        worker = self.sender()
        if worker in self._category_workers:
            self._category_workers.remove(worker)
        if worker is self.category_worker:
            self.refresh_categories_button.setEnabled(True)
            self.set_category_loading(False)

    def on_tag_worker_finished(self) -> None:
        worker = self.sender()
        if worker in self._tag_workers:
            self._tag_workers.remove(worker)
        if worker is self.tag_worker:
            self.refresh_tags_button.setEnabled(True)
            self.set_tag_loading(False)

    def set_category_loading(self, loading: bool) -> None:
        enabled = not loading
        self.category_list.setEnabled(enabled)
        self.category_filter_input.setEnabled(enabled)
        self.category_input.setEnabled(enabled)
        self.clear_categories_button.setEnabled(enabled)

    def set_tag_loading(self, loading: bool) -> None:
        enabled = not loading
        self.tag_list.setEnabled(enabled)
        self.tag_filter_input.setEnabled(enabled)
        self.tag_input.setEnabled(enabled)
        self.clear_tags_button.setEnabled(enabled)

    def on_tags_loaded(self, tags: object) -> None:
        if not self.is_current_tag_response():
            return
        target_label = self.current_post_type_label()
        self.tags = list(tags) if isinstance(tags, list) else []
        checked_names = set(self.selected_tag_names(raise_on_error=False) or [])
        self.tag_list.clear()
        for tag in self.tags:
            item = QListWidgetItem(tag.name)
            item.setData(USER_ROLE, tag.name)
            item.setFlags(item.flags() | ITEM_IS_USER_CHECKABLE)
            item.setCheckState(CHECKED if tag.name in checked_names else UNCHECKED)
            item.setToolTip(f"{tag.name} / ID: {tag.tag_id}")
            self.tag_list.addItem(item)
        self.filter_tags(self.tag_filter_input.text())
        if self.tags:
            self.tag_status.setText(f"{target_label}标签：已读取 {len(self.tags)} 个")
            self.append_log(f"已读取{target_label}标签：{len(self.tags)} 个")
        else:
            self.tag_status.setText(f"{target_label}标签：未读取到标签")

    def on_tags_failed(self, message: str) -> None:
        if not self.is_current_tag_response():
            return
        target_label = self.current_post_type_label()
        self.tag_status.setText(f"{target_label}标签：读取失败")
        self.append_log(f"读取{target_label}标签失败：{message}")
        if self.tag_refresh_show_message:
            QMessageBox.warning(self, "读取标签失败", message)

    def clear_tags(self) -> None:
        self.tag_input.clear()
        for index in range(self.tag_list.count()):
            self.tag_list.item(index).setCheckState(UNCHECKED)

    def filter_tags(self, query: str) -> None:
        normalized = query.strip().casefold()
        for index in range(self.tag_list.count()):
            item = self.tag_list.item(index)
            item.setHidden(bool(normalized) and normalized not in item.text().casefold())

    def selected_tag_names(self, raise_on_error: bool = True) -> list[str] | None:
        try:
            tag_names = parse_tag_names(self.tag_input.text()) or []
        except ValueError:
            if raise_on_error:
                raise
            tag_names = []
        for index in range(self.tag_list.count()):
            item = self.tag_list.item(index)
            if item.checkState() == CHECKED:
                tag_names.append(str(item.data(USER_ROLE)))

        unique_names: list[str] = []
        seen: set[str] = set()
        for name in tag_names:
            key = name.casefold()
            if key not in seen:
                seen.add(key)
                unique_names.append(name)
        return unique_names or None

    def on_categories_loaded(self, categories: object) -> None:
        if not self.is_current_category_response():
            return
        target_label = self.current_post_type_label()
        self.categories = list(categories) if isinstance(categories, list) else []
        checked_ids = set(self.selected_category_ids(raise_on_error=False) or [])
        self.category_list.clear()
        for category in self.categories:
            item = QListWidgetItem(f"{category.display_name}  ({category.category_id})")
            item.setData(USER_ROLE, category.category_id)
            item.setFlags(item.flags() | ITEM_IS_USER_CHECKABLE)
            item.setCheckState(CHECKED if category.category_id in checked_ids else UNCHECKED)
            item.setToolTip(f"{category.display_name} / ID: {category.category_id}")
            self.category_list.addItem(item)
        self.filter_categories(self.category_filter_input.text())
        if self.categories:
            self.category_status.setText(f"{target_label}分类：已读取 {len(self.categories)} 个")
            self.append_log(f"已读取{target_label}分类：{len(self.categories)} 个")
        else:
            self.category_status.setText(f"{target_label}分类：未读取到分类")

    def on_categories_failed(self, message: str) -> None:
        if not self.is_current_category_response():
            return
        target_label = self.current_post_type_label()
        self.category_status.setText(f"{target_label}分类：读取失败")
        self.append_log(f"读取{target_label}分类失败：{message}")
        if self.category_refresh_show_message:
            QMessageBox.warning(self, "读取分类失败", message)

    def clear_categories(self) -> None:
        self.category_input.clear()
        for index in range(self.category_list.count()):
            self.category_list.item(index).setCheckState(UNCHECKED)

    def filter_categories(self, query: str) -> None:
        normalized = query.strip().casefold()
        for index in range(self.category_list.count()):
            item = self.category_list.item(index)
            item.setHidden(bool(normalized) and normalized not in item.text().casefold())

    def selected_category_ids(self, raise_on_error: bool = True) -> list[int] | None:
        try:
            manual_ids = parse_category_ids(self.category_input.text().strip()) or []
        except ValueError:
            if raise_on_error:
                raise
            manual_ids = []

        category_ids = list(manual_ids)
        for index in range(self.category_list.count()):
            item = self.category_list.item(index)
            if item.checkState() == CHECKED:
                category_ids.append(int(item.data(USER_ROLE)))

        unique_ids: list[int] = []
        seen: set[int] = set()
        for category_id in category_ids:
            if category_id not in seen:
                seen.add(category_id)
                unique_ids.append(category_id)
        return unique_ids or None

    def collect_post_settings(self) -> dict[str, object] | None:
        if self.advanced_panel.isHidden():
            return None

        entry_name = self.entry_name_input.text().strip()
        if entry_name and not re.fullmatch(r"[A-Za-z0-9_-]{1,150}", entry_name):
            raise ValueError("URL Slug 只能使用字母、数字、-、_，且不超过 150 个字符")

        site_category_text = self.site_category_input.text().strip()
        settings: dict[str, object] = {
            "accessPermission": int(self.access_permission_input.currentData()),
            "displayOnHomePage": self.display_home_checkbox.isChecked(),
            "inSiteCandidate": self.in_site_candidate_checkbox.isChecked(),
            "inSiteHome": self.in_site_home_checkbox.isChecked(),
            "isAllowComments": self.allow_comments_checkbox.isChecked(),
            "isPinned": self.pinned_checkbox.isChecked(),
        }
        if description := self.description_input.toPlainText().strip():
            settings["description"] = description
        if featured_image := self.featured_image_input.text().strip():
            parsed_featured_image = urlparse(featured_image)
            if parsed_featured_image.scheme not in {"http", "https"} or not parsed_featured_image.netloc:
                raise ValueError("题图 URL 必须是有效的 http/https 远程图片地址")
            settings["featuredImage"] = featured_image
        if entry_name:
            settings["entryName"] = entry_name
        if access_password := self.access_password_input.text().strip():
            settings["password"] = access_password
        if site_category_text:
            try:
                settings["siteCategoryId"] = int(site_category_text)
            except ValueError as exc:
                raise ValueError("网站分类 ID 必须是整数") from exc

        return settings

    def toggle_settings(self) -> None:
        visible = self.settings_panel.isHidden()
        self.settings_panel.setVisible(visible)
        self.settings_button.setText("收起设置" if visible else "设置")
        if visible:
            self.refresh_token_status()

    def toggle_advanced_settings(self) -> None:
        visible = self.advanced_panel.isHidden()
        self.advanced_panel.setVisible(visible)
        self.advanced_button.setText("收起高级设置" if visible else "高级发布设置")
        self.advanced_status.setText("高级设置会随下一次上传一起提交" if visible else "摘要、题图、访问权限等")

    def on_in_site_candidate_toggled(self, checked: bool) -> None:
        if checked and self.in_site_home_checkbox.isChecked():
            self.in_site_home_checkbox.setChecked(False)

    def on_in_site_home_toggled(self, checked: bool) -> None:
        if checked and self.in_site_candidate_checkbox.isChecked():
            self.in_site_candidate_checkbox.setChecked(False)

    def toggle_details(self) -> None:
        self.set_details_visible(not self.log.isVisible())

    def set_details_visible(self, visible: bool) -> None:
        self.log.setVisible(visible)
        self.details_button.setText("收起处理详情" if visible else "查看处理详情")

    def refresh_widget_style(self, widget: QWidget) -> None:
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()

    def set_progress_state(self, state: str) -> None:
        self.progress_bar.setProperty("state", state)
        self.refresh_widget_style(self.progress_bar)

    def populate_asset_table(self) -> None:
        if self.bundle is None:
            self.asset_table.setRowCount(0)
            self.asset_status.setText("尚未选择文件")
            self.update_asset_actions()
            return

        rows: list[tuple[str, str, str]] = []
        rows.extend((source, "待上传", "local") for source in self.bundle.copied_images)
        rows.extend((source, "远程/内嵌", "skipped") for source in self.bundle.skipped_images)
        rows.extend((source, "文件缺失", "missing") for source in self.bundle.missing_images)
        self.asset_table.setRowCount(len(rows))
        for row, (source, status, kind) in enumerate(rows):
            source_item = QTableWidgetItem(source)
            source_item.setData(USER_ROLE, kind)
            self.asset_table.setItem(row, 0, source_item)
            self.asset_table.setItem(row, 1, QTableWidgetItem(status))

        copied = len(self.bundle.copied_images)
        missing = len(self.bundle.missing_images)
        skipped = len(self.bundle.skipped_images)
        self.asset_status.setText(f"本地图片 {copied}  |  跳过 {skipped}  |  缺失 {missing}")
        self.update_asset_actions()

    def set_local_asset_status(self, status: str) -> None:
        for row in range(self.asset_table.rowCount()):
            source_item = self.asset_table.item(row, 0)
            if source_item is not None and source_item.data(USER_ROLE) == "local":
                self.asset_table.item(row, 1).setText(status)

    def selected_local_asset_sources(self) -> list[str]:
        if self.bundle is None:
            return []
        rows = sorted({index.row() for index in self.asset_table.selectedIndexes()})
        sources: list[str] = []
        for row in rows:
            source_item = self.asset_table.item(row, 0)
            if source_item is None or source_item.data(USER_ROLE) != "local":
                continue
            source = source_item.text()
            if source in self.bundle.copied_images:
                sources.append(source)
        return sources

    def update_asset_actions(self) -> None:
        if not hasattr(self, "delete_asset_button"):
            return
        self.delete_asset_button.setEnabled(bool(self.selected_local_asset_sources()))

    def delete_selected_assets(self) -> None:
        if self.bundle is None:
            QMessageBox.information(self, "还没有文件", "请先拖拽或选择一个 Markdown 文件。")
            return

        sources = self.selected_local_asset_sources()
        if not sources:
            QMessageBox.information(self, "未选择本地图片", "请选择状态为本地图片的行，再点击删除。")
            return

        count = len(sources)
        message = (
            f"将从 upload 目录删除 {count} 张图片，并从上传副本 Markdown 中移除对应图片引用。\n"
            "原始 Markdown 和原始图片不会被删除。"
        )
        answer = QMessageBox.question(
            self,
            "删除图片",
            message,
            MESSAGE_BOX_YES | MESSAGE_BOX_NO,
            MESSAGE_BOX_NO,
        )
        if answer != MESSAGE_BOX_YES:
            return

        manifest = UploadManifest.load(self.bundle.bundle_dir)
        deleted: list[str] = []
        failed: list[str] = []
        for source in sources:
            try:
                target_path = remove_bundle_image(self.bundle, source)
                manifest.forget(target_path)
                deleted.append(target_path.name)
            except Exception as exc:
                failed.append(f"{source}: {exc}")

        self.populate_asset_table()
        if deleted:
            self.append_log(f"已删除 upload 图片：{', '.join(deleted)}")
            self.summary.setText(f"已更新副本：{self.bundle.markdown_path}")
        if failed:
            message = "\n".join(failed)
            self.append_log(f"删除图片失败：{message}")
            QMessageBox.warning(self, "删除失败", message)
            return
        QMessageBox.information(self, "删除完成", f"已从 upload 目录删除 {count} 张图片。")

    def save_settings(self, show_message: bool = True) -> bool:
        blog_id = self.blog_id_input.text().strip()
        username = self.username_input.text().strip()
        access_token = self.token_input.text().strip()
        image_workers = self.image_workers_input.value()
        try:
            save_connection_settings(
                blog_id=blog_id or None,
                username=username or None,
                token=access_token or None,
                image_workers=image_workers,
            )
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return False

        self.token_input.clear()
        self.refresh_token_status()
        self.append_log(f"设置已由 Windows 凭据保护保存到 {default_config_path()}")
        if show_message:
            QMessageBox.information(self, "保存成功", "设置已由 Windows 当前用户凭据保护保存。")
        return True

    def refresh_token_status(self) -> None:
        try:
            config = load_config()
            profile_status = "已设置" if config.blog_id and config.username else "缺少博客ID/用户名"
            token_status = "已设置" if config.access_token else "未设置"
            self.token_status.setText(f"基础信息：{profile_status}；访问令牌：{token_status}")
            state = "ready" if config.blog_id and config.username and config.access_token else "partial"
            self.token_status.setProperty("state", state)
        except FileNotFoundError:
            self.token_status.setText("基础信息：未设置；访问令牌：未设置")
            self.token_status.setProperty("state", "partial")
        except Exception:
            self.token_status.setText("凭据配置不可用")
            self.token_status.setProperty("state", "error")
        self.refresh_widget_style(self.token_status)

    def upload_current(self) -> None:
        if self.bundle is None:
            QMessageBox.information(self, "还没有文件", "请先拖拽或选择一个 Markdown 文件。")
            return
        target_type = self.current_post_type()
        target_label = self.current_post_type_label()

        has_pending_settings = any(
            (
                self.blog_id_input.text().strip(),
                self.username_input.text().strip(),
                self.token_input.text().strip(),
            )
        )
        if has_pending_settings and not self.save_settings(show_message=False):
            return

        try:
            config = load_config()
        except Exception as exc:
            QMessageBox.warning(self, "配置不可用", str(exc))
            return
        if not config.access_token:
            QMessageBox.warning(self, "缺少 Token", "请在博客园访问令牌一栏粘贴并保存后再上传。")
            self.token_input.setFocus()
            return
        try:
            post_id = int(self.post_id_input.text().strip() or "-1")
        except ValueError:
            QMessageBox.warning(self, "输入错误", f"已有{target_label} ID 必须是整数。")
            return
        try:
            category_ids = self.selected_category_ids()
        except ValueError as exc:
            QMessageBox.warning(self, "分类输入错误", str(exc))
            self.category_input.setFocus()
            return
        try:
            tag_names = self.selected_tag_names()
        except ValueError as exc:
            QMessageBox.warning(self, "标签输入错误", str(exc))
            self.tag_input.setFocus()
            return
        try:
            post_settings = self.collect_post_settings()
        except ValueError as exc:
            QMessageBox.warning(self, "高级设置输入错误", str(exc))
            self.advanced_panel.setVisible(True)
            self.advanced_button.setText("收起高级设置")
            self.advanced_status.setText("请修正高级设置后再上传")
            return

        self.upload_button.setEnabled(False)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("准备上传 0%")
        self.set_progress_state("running")
        self.set_local_asset_status("上传中")
        self.set_details_visible(True)
        self.worker = UploadWorker(
            self.bundle,
            title=self.title_input.text().strip(),
            post_id=post_id,
            category_ids=category_ids,
            tag_names=tag_names,
            publish=self.publish_radio.isChecked(),
            post_type=target_type,
            post_settings=post_settings,
            image_workers=self.image_workers_input.value(),
        )
        self.worker.progress.connect(self.append_log)
        self.worker.percent.connect(self.update_upload_progress)
        self.worker.succeeded.connect(self.on_upload_succeeded)
        self.worker.failed.connect(self.on_upload_failed)
        self.worker.finished.connect(lambda: self.upload_button.setEnabled(True))
        self.worker.start()

    def update_upload_progress(self, percent: int) -> None:
        bounded = max(0, min(percent, 100))
        self.progress_bar.setValue(bounded)
        self.progress_bar.setFormat(f"上传中 {bounded}%")

    def on_upload_succeeded(self, message: str) -> None:
        self.progress_bar.setValue(100)
        self.progress_bar.setFormat("上传完成 100%")
        self.set_progress_state("success")
        self.set_local_asset_status("已上传")
        self.append_log(message)
        QMessageBox.information(self, "上传成功", message)

    def on_upload_failed(self, message: str) -> None:
        self.progress_bar.setFormat("上传失败")
        self.set_progress_state("failed")
        self.set_local_asset_status("待确认")
        self.append_log(f"上传失败：{message}")
        QMessageBox.warning(self, "上传失败", message)

    def open_upload_dir(self) -> None:
        self.upload_root.mkdir(parents=True, exist_ok=True)
        os.startfile(self.upload_root)

    def append_log(self, message: str) -> None:
        self.log.append(message)

def main() -> int:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 12))
    window = MainWindow()
    window.showMaximized()
    return app.exec() if QT_MAJOR == 6 else app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
