import {
  Check,
  Clipboard,
  ExternalLink,
  FileText,
  FolderOpen,
  Image,
  Loader2,
  RefreshCw,
  Save,
  Search,
  Send,
  Settings,
  Tag,
  Trash2,
  X
} from "lucide-react";
import { useDeferredValue, useEffect, useMemo, useRef, useState } from "react";

import type {
  AssetItem,
  AssetStatus,
  InitialState,
  IpcResult,
  PostCategory,
  PostSummary,
  PostTag,
  PostType,
  PreparedBundle,
  PublicConfig,
  PublishEvent,
  PublishResult,
  PublishSettings
} from "./shared/ipc";

type LoadState = "idle" | "loading" | "ready" | "error";
type MetadataTab = "tags" | "categories";
type PublishConfirmation = {
  publish: boolean;
  postId: string;
  title: string;
  targetTitle?: string;
  reason: "title-mismatch" | "unknown-id";
};

const POSTS_PER_PAGE = 10;

const emptyConfig: PublicConfig = {
  blogId: "",
  username: "",
  hasAccessToken: false,
  imageWorkers: 4,
  configPath: ""
};

const defaultPublishSettings: PublishSettings = {
  accessPermission: 0,
  displayOnHomePage: true,
  isAllowComments: true,
  isPinned: false,
  inSiteCandidate: false,
  inSiteHome: false
};

const accessPermissionLabels: Record<PublishSettings["accessPermission"], string> = {
  0: "所有人可见",
  8: "登录用户可见",
  268435456: "仅自己可见"
};

export function App() {
  const [config, setConfig] = useState<PublicConfig>(emptyConfig);
  const [uploadRoot, setUploadRoot] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [logOpen, setLogOpen] = useState(false);
  const [assetsOpen, setAssetsOpen] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [postType, setPostType] = useState<PostType>("blogpost");
  const [bundle, setBundle] = useState<PreparedBundle | null>(null);
  const [selectedAssetIds, setSelectedAssetIds] = useState<Set<string>>(new Set());
  const [title, setTitle] = useState("");
  const [postId, setPostId] = useState("");
  const [settingsDraft, setSettingsDraft] = useState({
    blogId: "",
    username: "",
    accessToken: "",
    imageWorkers: 4
  });
  const [publishSettings, setPublishSettings] = useState<PublishSettings>(defaultPublishSettings);
  const [manualTags, setManualTags] = useState("");
  const [manualCategoryIds, setManualCategoryIds] = useState("");
  const [selectedTags, setSelectedTags] = useState<Set<string>>(new Set());
  const [selectedCategories, setSelectedCategories] = useState<Set<number>>(new Set());
  const [metadataTab, setMetadataTab] = useState<MetadataTab>("tags");
  const [posts, setPosts] = useState<PostSummary[]>([]);
  const [postQuery, setPostQuery] = useState("");
  const [postPage, setPostPage] = useState(1);
  const [tags, setTags] = useState<PostTag[]>([]);
  const [tagQuery, setTagQuery] = useState("");
  const [categories, setCategories] = useState<PostCategory[]>([]);
  const [categoryQuery, setCategoryQuery] = useState("");
  const [remoteState, setRemoteState] = useState<LoadState>("idle");
  const [tagState, setTagState] = useState<LoadState>("idle");
  const [categoryState, setCategoryState] = useState<LoadState>("idle");
  const [progress, setProgress] = useState({ percent: 0, stage: "准备就绪", running: false });
  const [logs, setLogs] = useState<string[]>([]);
  const [result, setResult] = useState<PublishResult | null>(null);
  const [notice, setNotice] = useState("");
  const [publishConfirmation, setPublishConfirmation] = useState<PublishConfirmation | null>(null);
  const publishUnsubscribe = useRef<(() => void) | null>(null);
  const postSyncRequestId = useRef(0);
  const tagSyncRequestId = useRef(0);
  const categorySyncRequestId = useRef(0);
  const deferredPostQuery = useDeferredValue(postQuery);
  const deferredTagQuery = useDeferredValue(tagQuery);
  const deferredCategoryQuery = useDeferredValue(categoryQuery);
  const connected = Boolean(config.blogId && config.username && config.hasAccessToken);

  useEffect(() => {
    void loadInitialState();
    return () => publishUnsubscribe.current?.();
  }, []);

  useEffect(() => {
    if (!connected) {
      return;
    }
    setPosts([]);
    setTags([]);
    setCategories([]);
    setSelectedTags(new Set());
    setSelectedCategories(new Set());
    void syncRemoteData(postType);
  }, [config.blogId, config.username, config.hasAccessToken, connected, postType]);

  useEffect(() => {
    if (!bundle) {
      return;
    }
    void preparePath(bundle.sourcePath, postType);
  }, [postType]);

  useEffect(() => {
    setPostPage(1);
  }, [deferredPostQuery, postType]);

  const allAssets = useMemo(
    () => [...(bundle?.copiedImages ?? []), ...(bundle?.skippedImages ?? []), ...(bundle?.missingImages ?? [])],
    [bundle]
  );

  const filteredPosts = useMemo(() => {
    const query = deferredPostQuery.trim().toLowerCase();
    if (!query) {
      return posts;
    }
    return posts.filter((post) => post.title.toLowerCase().includes(query) || String(post.postId).includes(query));
  }, [deferredPostQuery, posts]);
  const postPageCount = Math.max(1, Math.ceil(filteredPosts.length / POSTS_PER_PAGE));
  const currentPostPage = Math.min(postPage, postPageCount);
  const pagedPosts = filteredPosts.slice((currentPostPage - 1) * POSTS_PER_PAGE, currentPostPage * POSTS_PER_PAGE);

  useEffect(() => {
    setPostPage((page) => Math.min(page, postPageCount));
  }, [postPageCount]);

  const filteredTags = useMemo(() => {
    const query = deferredTagQuery.trim().toLowerCase();
    return query ? tags.filter((item) => item.name.toLowerCase().includes(query)) : tags;
  }, [deferredTagQuery, tags]);

  const filteredCategories = useMemo(() => {
    const query = deferredCategoryQuery.trim().toLowerCase();
    return query
      ? categories.filter((item) => item.displayName.toLowerCase().includes(query) || String(item.categoryId).includes(query))
      : categories;
  }, [deferredCategoryQuery, categories]);

  const selectedPost = useMemo(() => {
    const currentId = Number(postId);
    return Number.isInteger(currentId) ? posts.find((post) => post.postId === currentId) : undefined;
  }, [postId, posts]);

  const selectedCategoryItems = useMemo(
    () => categories.filter((item) => selectedCategories.has(item.categoryId)),
    [categories, selectedCategories]
  );

  async function loadInitialState() {
    const response = await window.cnblogs.app.getInitialState();
    if (!applyResult(response, "初始化失败")) {
      return;
    }
    const state = response.data as InitialState;
    setConfig(state.config);
    setUploadRoot(state.uploadRoot);
    setSettingsDraft({
      blogId: state.config.blogId,
      username: state.config.username,
      accessToken: "",
      imageWorkers: state.config.imageWorkers
    });
  }

  function applyResult<T>(resultValue: IpcResult<T>, fallback: string): resultValue is { ok: true; data: T } {
    if (resultValue.ok) {
      setNotice("");
      return true;
    }
    setNotice(resultValue.error.message || fallback);
    return false;
  }

  async function saveSettings() {
    const response = await window.cnblogs.config.save({
      blogId: settingsDraft.blogId,
      username: settingsDraft.username,
      accessToken: settingsDraft.accessToken || undefined,
      imageWorkers: settingsDraft.imageWorkers
    });
    if (!applyResult(response, "保存设置失败")) {
      return;
    }
    setConfig(response.data);
    setSettingsDraft((current) => ({ ...current, accessToken: "" }));
    setNotice("设置已保存");
  }

  async function chooseMarkdown() {
    if (progress.running) {
      setNotice("发布进行中，完成后再更换文件");
      return;
    }
    const chosen = await window.cnblogs.files.chooseMarkdown();
    if (!applyResult(chosen, "选择文件失败") || !chosen.data) {
      return;
    }
    await preparePath(chosen.data.path, postType);
  }

  async function preparePath(path: string, type: PostType) {
    if (progress.running) {
      setNotice("发布进行中，完成后再更换文件");
      return;
    }
    const response = await window.cnblogs.files.prepareMarkdown({ path, postType: type });
    if (!applyResult(response, "准备 Markdown 失败")) {
      return;
    }
    acceptBundle(response.data);
  }

  function acceptBundle(nextBundle: PreparedBundle) {
    setBundle(nextBundle);
    setSelectedAssetIds(new Set());
    setAssetsOpen(nextBundle.missingImages.length > 0);
    const sourceName = nextBundle.sourcePath.split(/[\\/]/).pop() || "";
    setTitle(nextBundle.association?.title || sourceName.replace(/\.(md|mkd|markdown)$/i, ""));
    setPostId(nextBundle.association ? String(nextBundle.association.postId) : "");
    setResult(null);
    setProgress({ percent: 0, stage: "文件已就绪", running: false });
    setLogs([
      `源文件: ${nextBundle.sourcePath}`,
      `上传副本: ${nextBundle.markdownPath}`,
      `图片目录: ${nextBundle.assetsDir}`,
      `本地图片: ${nextBundle.copiedImages.length}, 跳过: ${nextBundle.skippedImages.length}, 缺失: ${nextBundle.missingImages.length}`
    ]);
  }

  async function syncRemoteData(type: PostType = postType) {
    await Promise.all([syncPosts(type), syncTags(type), syncCategories(type)]);
  }

  async function syncPosts(type: PostType = postType) {
    const requestId = ++postSyncRequestId.current;
    setRemoteState("loading");
    const response = await window.cnblogs.remote.listPosts({ postType: type, search: "" });
    if (requestId !== postSyncRequestId.current) {
      return;
    }
    if (!applyResult(response, "同步远程内容失败")) {
      setRemoteState("error");
      return;
    }
    setPosts(response.data);
    setRemoteState("ready");
  }

  async function syncTags(type: PostType = postType) {
    const requestId = ++tagSyncRequestId.current;
    setTagState("loading");
    const response = await window.cnblogs.remote.listTags({ postType: type });
    if (requestId !== tagSyncRequestId.current) {
      return;
    }
    if (!applyResult(response, "读取标签失败")) {
      setTagState("error");
      return;
    }
    setTags(response.data);
    setTagState("ready");
  }

  async function syncCategories(type: PostType = postType) {
    const requestId = ++categorySyncRequestId.current;
    setCategoryState("loading");
    const response = await window.cnblogs.remote.listCategories({ postType: type });
    if (requestId !== categorySyncRequestId.current) {
      return;
    }
    if (!applyResult(response, "读取分类失败")) {
      setCategoryState("error");
      return;
    }
    setCategories(response.data);
    setCategoryState("ready");
  }

  async function deleteSelectedAssets() {
    if (!bundle || selectedAssetIds.size === 0 || progress.running) {
      if (progress.running) {
        setNotice("发布进行中，完成后再删除图片");
      }
      return;
    }
    const response = await window.cnblogs.assets.delete({
      bundleId: bundle.bundleId,
      assetIds: [...selectedAssetIds]
    });
    if (!applyResult(response, "删除图片失败")) {
      return;
    }
    acceptBundle(response.data);
  }

  async function publishCurrent(publish: boolean, options?: { confirmed?: boolean }) {
    if (!connected) {
      setNotice("请先完成博客园连接设置");
      return;
    }
    if (!bundle) {
      setNotice("请先选择 Markdown 文件");
      return;
    }
    if (!title.trim()) {
      setNotice("请填写发布标题");
      return;
    }
    const trimmedPostId = postId.trim();
    const currentTitle = title.trim();
    const postIdValue = trimmedPostId ? Number(trimmedPostId) : undefined;
    if (trimmedPostId && !Number.isInteger(postIdValue)) {
      setNotice("已有 ID 必须是整数");
      return;
    }
    if (trimmedPostId && !options?.confirmed) {
      const titleMismatch = selectedPost && normalizeTitle(currentTitle) !== normalizeTitle(selectedPost.title);
      if (titleMismatch || !selectedPost) {
        setPublishConfirmation({
          publish,
          postId: trimmedPostId,
          title: currentTitle,
          targetTitle: selectedPost?.title,
          reason: titleMismatch ? "title-mismatch" : "unknown-id"
        });
        return;
      }
    }

    const categoryIds = mergeNumberList([...selectedCategories], manualCategoryIds);
    if (categoryIds === null) {
      setNotice("分类 ID 必须是整数，用英文逗号分隔");
      return;
    }

    setProgress({ percent: 0, stage: "准备上传", running: true });
    setResult(null);
    setLogOpen(false);

    const response = await window.cnblogs.publish.start({
      bundleId: bundle.bundleId,
      postType,
      title: currentTitle || undefined,
      postId: postIdValue,
      publish,
      categoryIds: categoryIds.length ? categoryIds : undefined,
      tagNames: mergeStringList([...selectedTags], manualTags),
      imageWorkers: config.imageWorkers,
      settings: advancedOpen ? publishSettings : undefined
    });
    if (!applyResult(response, "发布失败")) {
      setProgress({ percent: 0, stage: "发布失败", running: false });
      return;
    }

    publishUnsubscribe.current?.();
    const jobId = response.data.jobId;
    publishUnsubscribe.current = window.cnblogs.publish.onEvent(jobId, handlePublishEvent);
  }

  function handlePublishEvent(event: PublishEvent) {
    if (event.type === "log") {
      setLogs((current) => [...current, event.message]);
      return;
    }
    if (event.type === "progress") {
      setProgress({ percent: event.percent, stage: event.stage, running: event.percent < 100 });
      return;
    }
    if (event.type === "assetStatus") {
      setBundle((current) => (current ? updateAssetStatus(current, event.assetId, event.status, event.url) : current));
      if (event.status === "failed" || event.status === "missing") {
        setAssetsOpen(true);
      }
      return;
    }
    if (event.type === "succeeded") {
      setResult(event.result);
      setPostId(String(event.result.postId));
      setTitle(event.result.title);
      setProgress({ percent: 100, stage: event.result.published ? "发布成功" : "草稿已保存", running: false });
      setLogs((current) => [
        ...current,
        `${event.result.title} / ID ${event.result.postId}`,
        "发布完成，正在同步更新目标、标签和分类"
      ]);
      setLogOpen(false);
      void syncRemoteData(event.result.postType);
      return;
    }
    setProgress((current) => ({ percent: current.percent, stage: "上传失败", running: false }));
    setNotice(event.error.message);
    setLogOpen(true);
  }

  function selectRemotePost(post: PostSummary) {
    setPostId(String(post.postId));
    if (!title.trim()) {
      setTitle(post.title);
    }
  }

  const targetLabel = postType === "article" ? "文章" : "随笔";
  const ready = Boolean(bundle);
  const copiedCount = bundle?.copiedImages.length ?? 0;
  const skippedCount = bundle?.skippedImages.length ?? 0;
  const missingCount = bundle?.missingImages.length ?? 0;
  const failedCount = allAssets.filter((asset) => asset.status === "failed").length;
  const assetIssueCount = missingCount + failedCount;
  const problemAssets = allAssets.filter((asset) => asset.kind === "missing" || asset.status === "missing" || asset.status === "failed");
  const settledAssets = allAssets.filter((asset) => !problemAssets.includes(asset));
  const showAssetList = ready && allAssets.length > 0 && assetsOpen;
  const fileName = bundle ? bundle.sourcePath.split(/[\\/]/).pop() : "";
  const tagSummaryCount = new Set([...selectedTags, ...manualTags.split(",").map((item) => item.trim()).filter(Boolean)]).size;
  const categorySummaryCount =
    selectedCategories.size + manualCategoryIds.split(",").map((item) => item.trim()).filter(Boolean).length;
  const titleMismatch = Boolean(selectedPost && postId.trim() && normalizeTitle(title) !== normalizeTitle(selectedPost.title));
  const unverifiedUpdateTarget = Boolean(postId.trim() && !selectedPost);
  const updateRiskMessage = titleMismatch
    ? `标题与更新目标不一致：将把「${selectedPost?.title}」更新为「${title.trim() || "未填写标题"}」`
    : unverifiedUpdateTarget
      ? "该 ID 未在当前远程列表中确认，请核对后再发布。"
      : "";
  const intentClass = postId.trim() ? (titleMismatch || unverifiedUpdateTarget ? "warn" : "update") : "create";
  const advancedSummary = `${accessPermissionLabels[publishSettings.accessPermission]}、${
    publishSettings.isAllowComments ? "允许评论" : "关闭评论"
  }、${publishSettings.displayOnHomePage ? "显示在博客主页" : "不显示在博客主页"}`;
  const publishDisabled = !connected || !ready || progress.running || !title.trim();
  const publishHint = !connected
    ? "完成连接设置后即可发布"
    : !ready
      ? "选择 Markdown 后即可发布"
      : !title.trim()
        ? "填写标题后即可发布"
        : assetIssueCount
          ? `${assetIssueCount} 个图片问题需要确认`
          : "准备就绪";

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-block">
          <h1>cnblogs-markdown-publisher</h1>
          <p>{targetLabel}发布工作台</p>
        </div>
        <div className="topbar-actions">
          <span className={`status-badge ${connected ? "ready" : "partial"}`}>
            {connected ? `已连接 ${config.blogId || config.username}` : "待配置"}
          </span>
          <button className="icon-text" onClick={() => setSettingsOpen((open) => !open)}>
            <Settings size={17} />
            设置
          </button>
        </div>
      </header>

      {notice && (
        <div className="notice" role="alert">
          <span>{notice}</span>
          <button aria-label="关闭提示" onClick={() => setNotice("")}>
            <X size={16} />
          </button>
        </div>
      )}

      {settingsOpen && (
        <section className="settings-strip" aria-label="博客园连接设置">
          <label>
            博客 ID
            <input value={settingsDraft.blogId} onChange={(event) => setSettingsDraft({ ...settingsDraft, blogId: event.target.value })} />
          </label>
          <label>
            用户名
            <input value={settingsDraft.username} onChange={(event) => setSettingsDraft({ ...settingsDraft, username: event.target.value })} />
          </label>
          <label className="token-field">
            访问令牌
            <input
              type="password"
              value={settingsDraft.accessToken}
              onChange={(event) => setSettingsDraft({ ...settingsDraft, accessToken: event.target.value })}
            />
          </label>
          <label>
            图片上传任务
            <input
              type="number"
              min={1}
              max={8}
              value={settingsDraft.imageWorkers}
              onChange={(event) => setSettingsDraft({ ...settingsDraft, imageWorkers: Number(event.target.value) })}
            />
          </label>
          <button className="secondary" onClick={saveSettings}>
            <Save size={17} />
            保存设置
          </button>
        </section>
      )}

      <main className="workspace">
        <section className="panel publish-panel">
          <div className="panel-title-row publish-title-row">
            <div>
              <h2>发布内容</h2>
              <p className="panel-subtitle">选择 Markdown，确认目标，然后发布。</p>
            </div>
            <span className={`operation ${postId.trim() ? "update" : "create"}`}>
              {postId.trim() ? `更新 #${postId}` : `新建 ${targetLabel}`}
            </span>
          </div>

          <div className="publish-flow">
            <section className="workflow-section">
              <div className="section-heading">
                <span className="step-index">1</span>
                <div>
                  <strong>选择发布类型</strong>
                  <small>切换后同步对应的远程内容和分类标签。</small>
                </div>
              </div>
              <div className="mode-row">
                <div className="segmented mode-switch" role="tablist" aria-label="发布类型">
                  <button
                    role="tab"
                    aria-selected={postType === "blogpost"}
                    className={postType === "blogpost" ? "active" : ""}
                    disabled={progress.running}
                    onClick={() => setPostType("blogpost")}
                  >
                    随笔
                  </button>
                  <button
                    role="tab"
                    aria-selected={postType === "article"}
                    className={postType === "article" ? "active" : ""}
                    disabled={progress.running}
                    onClick={() => setPostType("article")}
                  >
                    文章
                  </button>
                </div>
                <span className="sync-state">
                  {remoteState === "loading" || tagState === "loading" || categoryState === "loading"
                    ? "正在同步远程数据"
                    : connected
                      ? "远程数据已准备"
                      : "连接后自动同步"}
                </span>
              </div>
            </section>

            <section className="workflow-section">
              <div className="section-heading">
                <span className="step-index">2</span>
                <div>
                  <strong>选择 Markdown</strong>
                  <small>导入后会生成上传副本并检查图片资源。</small>
                </div>
              </div>
              <div
                className={`dropzone ${ready ? "ready" : ""} ${dragActive ? "drag-active" : ""}`}
                onDragEnter={(event) => {
                  event.preventDefault();
                  if (progress.running) {
                    return;
                  }
                  setDragActive(true);
                }}
                onDragLeave={(event) => {
                  event.preventDefault();
                  setDragActive(false);
                }}
                onDragOver={(event) => event.preventDefault()}
                onDrop={(event) => {
                  event.preventDefault();
                  setDragActive(false);
                  if (progress.running) {
                    setNotice("发布进行中，完成后再更换文件");
                    return;
                  }
                  const file = event.dataTransfer.files[0] as File & { path?: string };
                  if (file?.path) {
                    void preparePath(file.path, postType);
                  }
                }}
              >
                <div className="dropzone-icon">
                  <FileText size={24} />
                </div>
                <div className="dropzone-copy">
                  <strong>{dragActive ? "松开以导入 Markdown" : fileName || "选择 Markdown 文件"}</strong>
                  <span>{bundle ? bundle.sourcePath : "拖入 .md 文件，或点击右侧按钮选择"}</span>
                  {ready && <em>图片：{copiedCount} 本地，{skippedCount} 跳过，{missingCount} 缺失</em>}
                </div>
                <button className="secondary" disabled={progress.running} onClick={chooseMarkdown}>
                  <FolderOpen size={17} />
                  {ready ? "更换文件" : "选择文件"}
                </button>
              </div>
            </section>

            <section className="workflow-section">
              <div className="section-heading">
                <span className="step-index">3</span>
                <div>
                  <strong>确认标题和目标</strong>
                  <small>已有 ID 留空时会新建内容。</small>
                </div>
              </div>
              <div className="form-grid two">
                <label>
                  标题
                  <input value={title} onChange={(event) => setTitle(event.target.value)} placeholder="发布标题" />
                </label>
                <label>
                  已有 ID
                  <input value={postId} onChange={(event) => setPostId(event.target.value)} inputMode="numeric" placeholder="新建可留空" />
                </label>
              </div>
              <div className={`intent-strip ${intentClass}`}>
                <strong>{postId.trim() ? `将更新 #${postId.trim()}` : `将新建${targetLabel}`}</strong>
                <span>{updateRiskMessage || (selectedPost ? selectedPost.title : postId.trim() ? "请确认该 ID 属于当前发布类型" : "选择更新目标后会自动回填 ID")}</span>
              </div>
            </section>

            <section className="workflow-section">
              <div className="section-heading">
                <span className="step-index">4</span>
                <div>
                  <strong>发布前检查</strong>
                  <small>右侧负责编辑，这里只做最终确认。</small>
                </div>
              </div>
              <div className="preflight-grid">
                <div className={assetIssueCount ? "warn" : "ok"}>
                  <Image size={17} />
                  <span>图片</span>
                  <strong>{ready ? `${copiedCount} 本地 / ${missingCount} 缺失${failedCount ? ` / ${failedCount} 失败` : ""}` : "待选择文件"}</strong>
                </div>
                <div>
                  <Tag size={17} />
                  <span>标签</span>
                  <strong>{tagSummaryCount} 个</strong>
                </div>
                <div>
                  <FileText size={17} />
                  <span>分类</span>
                  <strong>{categorySummaryCount} 个</strong>
                </div>
              </div>
            </section>

            <section className="workflow-section advanced-section">
              <div className="advanced-toggle">
                <div>
                  <strong>高级设置</strong>
                  <span>{advancedSummary}</span>
                </div>
                <button className="ghost" onClick={() => setAdvancedOpen((open) => !open)}>
                  {advancedOpen ? "收起" : "展开"}
                </button>
              </div>

              {advancedOpen && (
                <div className="advanced-panel">
                  <div className="advanced-group">
                    <h3>内容展示</h3>
                    <label className="wide">
                      摘要
                      <textarea
                        value={publishSettings.description || ""}
                        onChange={(event) => setPublishSettings({ ...publishSettings, description: event.target.value || undefined })}
                      />
                    </label>
                    <div className="form-grid two">
                      <label>
                        题图 URL
                        <input
                          value={publishSettings.featuredImage || ""}
                          onChange={(event) => setPublishSettings({ ...publishSettings, featuredImage: event.target.value || undefined })}
                        />
                      </label>
                      <label>
                        URL Slug
                        <input
                          value={publishSettings.entryName || ""}
                          onChange={(event) => setPublishSettings({ ...publishSettings, entryName: event.target.value || undefined })}
                        />
                      </label>
                    </div>
                  </div>
                  <div className="advanced-group">
                    <h3>访问控制</h3>
                    <div className="form-grid two">
                      <label>
                        访问权限
                        <select
                          value={publishSettings.accessPermission}
                          onChange={(event) =>
                            setPublishSettings({ ...publishSettings, accessPermission: Number(event.target.value) as PublishSettings["accessPermission"] })
                          }
                        >
                          <option value={0}>所有人可见</option>
                          <option value={8}>登录用户可见</option>
                          <option value={268435456}>仅自己可见</option>
                        </select>
                      </label>
                      <label>
                        访问密码
                        <input
                          type="password"
                          value={publishSettings.password || ""}
                          onChange={(event) => setPublishSettings({ ...publishSettings, password: event.target.value || undefined })}
                        />
                      </label>
                    </div>
                  </div>
                  <div className="advanced-group">
                    <h3>推荐和评论</h3>
                    <div className="checks">
                      <label><input type="checkbox" checked={publishSettings.displayOnHomePage} onChange={(event) => setPublishSettings({ ...publishSettings, displayOnHomePage: event.target.checked })} />显示在博客主页</label>
                      <label><input type="checkbox" checked={publishSettings.isAllowComments} onChange={(event) => setPublishSettings({ ...publishSettings, isAllowComments: event.target.checked })} />允许评论</label>
                      <label><input type="checkbox" checked={publishSettings.isPinned} onChange={(event) => setPublishSettings({ ...publishSettings, isPinned: event.target.checked })} />置顶</label>
                      <label><input type="checkbox" checked={publishSettings.inSiteCandidate} onChange={(event) => setPublishSettings({ ...publishSettings, inSiteCandidate: event.target.checked, inSiteHome: event.target.checked ? false : publishSettings.inSiteHome })} />首页候选区</label>
                      <label><input type="checkbox" checked={publishSettings.inSiteHome} onChange={(event) => setPublishSettings({ ...publishSettings, inSiteHome: event.target.checked, inSiteCandidate: event.target.checked ? false : publishSettings.inSiteCandidate })} />博客园首页</label>
                    </div>
                  </div>
                </div>
              )}
            </section>
          </div>

          <div className="publish-actions">
            <div className="progress-wrap" aria-live="polite">
              <div className="progress-copy">
                <strong>{progress.running ? progress.stage : publishHint}</strong>
                <span>{ready ? `${postId.trim() ? "更新" : "新建"}${targetLabel} / 标签 ${tagSummaryCount} 个 / 分类 ${categorySummaryCount} 个` : "第一步先选择 Markdown 文件"}</span>
              </div>
              <div className="progress-bar" aria-label="上传进度">
                <span style={{ width: `${progress.percent}%` }} />
              </div>
            </div>
            <div className="action-buttons">
              <button className="secondary" disabled={publishDisabled} onClick={() => void publishCurrent(false)}>
                <Save size={17} />
                保存草稿
              </button>
              <button className="primary" disabled={publishDisabled} onClick={() => void publishCurrent(true)}>
                {progress.running ? <Loader2 className="spin" size={17} /> : <Send size={17} />}
                发布{targetLabel}
              </button>
            </div>
          </div>

          {result && (
            <div className="result-banner">
              <Check size={18} />
              <div>
                <strong>{result.published ? "发布成功" : "草稿已保存"}</strong>
                <span>{result.title} / ID {result.postId}</span>
              </div>
              <button disabled={!result.url} onClick={() => result.url && void window.cnblogs.files.openPath(result.url)}>
                <ExternalLink size={16} />
                打开
              </button>
              <button disabled={!result.url} onClick={() => result.url && void window.cnblogs.clipboard.writeText(result.url)}>
                <Clipboard size={16} />
                复制
              </button>
            </div>
          )}
        </section>

        <section className="panel remote-panel">
          <div className="panel-title-row">
            <div>
              <h2>更新目标</h2>
              <p className="panel-subtitle">选择已有{targetLabel}后会回填 ID。</p>
            </div>
            <button className="secondary compact-button" onClick={() => void syncPosts()}>
              {remoteState === "loading" ? <Loader2 className="spin" size={16} /> : <RefreshCw size={16} />}
              同步
            </button>
          </div>
          <label className="search-field">
            <Search size={16} />
            <input aria-label={`搜索${targetLabel}标题或 ID`} value={postQuery} onChange={(event) => setPostQuery(event.target.value)} placeholder={`搜索${targetLabel}标题或 ID`} />
          </label>
          <div className="table post-table" aria-busy={remoteState === "loading"}>
            <div className="table-head">
              <span>ID</span><span>标题</span><span>状态</span><span />
            </div>
            {filteredPosts.length ? pagedPosts.map((post) => (
              <div className={`table-row ${postId === String(post.postId) ? "selected" : ""}`} key={post.postId}>
                <span>{post.postId}</span>
                <strong className="post-title-cell" title={post.title}>{post.title}</strong>
                <span>{post.statusText}</span>
                <button onClick={() => selectRemotePost(post)}>选择</button>
              </div>
            )) : (
              <EmptyState
                title={remoteState === "loading" ? "正在同步远程内容" : remoteState === "error" ? "同步失败" : "还没有远程列表"}
                detail={remoteState === "loading" ? "列表读取完成后会显示最近内容" : "可手动重试，选择后会回填已有 ID。"}
                actionLabel={remoteState === "loading" ? undefined : "重新同步"}
                onAction={() => void syncPosts()}
              />
            )}
          </div>
          {filteredPosts.length > POSTS_PER_PAGE && (
            <div className="pagination-row" aria-label="更新目标分页">
              <span>
                第 {currentPostPage} / {postPageCount} 页 · {filteredPosts.length} 条
              </span>
              <div>
                <button className="secondary compact-button" disabled={currentPostPage <= 1} onClick={() => setPostPage((page) => Math.max(1, page - 1))}>
                  上一页
                </button>
                <button className="secondary compact-button" disabled={currentPostPage >= postPageCount} onClick={() => setPostPage((page) => Math.min(postPageCount, page + 1))}>
                  下一页
                </button>
              </div>
            </div>
          )}
        </section>

        <aside className="side-column">
          <section className="panel metadata-panel">
            <div className="panel-title-row">
              <div>
                <h2>发布参数</h2>
                <p className="panel-subtitle">选择标签和分类，手填只作为补充。</p>
              </div>
            </div>

            <div className="segmented metadata-tabs" role="tablist" aria-label="元数据类型">
              <button role="tab" aria-selected={metadataTab === "tags"} className={metadataTab === "tags" ? "active" : ""} onClick={() => setMetadataTab("tags")}>
                标签
              </button>
              <button role="tab" aria-selected={metadataTab === "categories"} className={metadataTab === "categories" ? "active" : ""} onClick={() => setMetadataTab("categories")}>
                分类
              </button>
            </div>

            {metadataTab === "tags" ? (
              <div className="taxonomy-pane" aria-busy={tagState === "loading"}>
                <div className="taxonomy-toolbar">
                  <label className="search-field">
                    <Search size={16} />
                    <input aria-label="搜索标签" value={tagQuery} onChange={(event) => setTagQuery(event.target.value)} placeholder="搜索标签" />
                  </label>
                  <button className="icon-only" aria-label="刷新标签" onClick={() => void syncTags()}>
                    {tagState === "loading" ? <Loader2 className="spin" size={16} /> : <RefreshCw size={16} />}
                  </button>
                </div>
                <ChipList
                  emptyLabel="尚未选择标签"
                  items={[...selectedTags]}
                  onRemove={(name) => setSelectedTags(toggleSet(selectedTags, name))}
                />
                <div className="check-list">
                  {filteredTags.length ? filteredTags.map((item) => (
                    <label key={item.tagId}>
                      <input
                        type="checkbox"
                        checked={selectedTags.has(item.name)}
                        onChange={() => setSelectedTags(toggleSet(selectedTags, item.name))}
                      />
                      {item.name}
                    </label>
                  )) : (
                    <EmptyState
                      title={tagState === "loading" ? "正在读取标签" : "没有可选标签"}
                      detail="会按当前发布类型自动读取，也可以手动刷新。"
                      actionLabel={tagState === "loading" ? undefined : "刷新标签"}
                      onAction={() => void syncTags()}
                    />
                  )}
                </div>
                <label className="manual-input">
                  手动补充标签
                  <input value={manualTags} onChange={(event) => setManualTags(event.target.value)} placeholder="多个标签用英文逗号分隔" />
                </label>
              </div>
            ) : (
              <div className="taxonomy-pane" aria-busy={categoryState === "loading"}>
                <div className="taxonomy-toolbar">
                  <label className="search-field">
                    <Search size={16} />
                    <input aria-label="搜索分类" value={categoryQuery} onChange={(event) => setCategoryQuery(event.target.value)} placeholder="搜索分类" />
                  </label>
                  <button className="icon-only" aria-label="刷新分类" onClick={() => void syncCategories()}>
                    {categoryState === "loading" ? <Loader2 className="spin" size={16} /> : <RefreshCw size={16} />}
                  </button>
                </div>
                <ChipList
                  emptyLabel="尚未选择分类"
                  items={selectedCategoryItems.map((item) => item.displayName)}
                  onRemove={(name) => {
                    const item = selectedCategoryItems.find((category) => category.displayName === name);
                    if (item) {
                      setSelectedCategories(toggleSet(selectedCategories, item.categoryId));
                    }
                  }}
                />
                <div className="check-list">
                  {filteredCategories.length ? filteredCategories.map((item) => (
                    <label key={item.categoryId}>
                      <input
                        type="checkbox"
                        checked={selectedCategories.has(item.categoryId)}
                        onChange={() => setSelectedCategories(toggleSet(selectedCategories, item.categoryId))}
                      />
                      {item.displayName}
                    </label>
                  )) : (
                    <EmptyState
                      title={categoryState === "loading" ? "正在读取分类" : "没有可选分类"}
                      detail="会按当前发布类型自动读取，也可以手动刷新。"
                      actionLabel={categoryState === "loading" ? undefined : "刷新分类"}
                      onAction={() => void syncCategories()}
                    />
                  )}
                </div>
                <label className="manual-input">
                  手动补充分类 ID
                  <input value={manualCategoryIds} onChange={(event) => setManualCategoryIds(event.target.value)} placeholder="多个 ID 用英文逗号分隔" />
                </label>
              </div>
            )}
          </section>

          <section className={`panel assets-panel ${ready ? "" : "muted-panel"}`}>
            <div className="panel-title-row">
              <div>
                <h2>图片检查</h2>
                <p className="panel-subtitle">异常优先，正常资源可折叠。</p>
              </div>
              <div className="panel-tools">
                {allAssets.length > 0 && (
                  <button className="secondary compact-button" onClick={() => setAssetsOpen((open) => !open)}>
                    {showAssetList ? "收起详情" : assetIssueCount ? "查看问题" : "查看详情"}
                  </button>
                )}
                <button className="danger compact-button" disabled={!selectedAssetIds.size || progress.running} onClick={() => void deleteSelectedAssets()}>
                  <Trash2 size={16} />
                  删除
                </button>
              </div>
            </div>
            <div className="asset-metrics" aria-label="图片资源概览">
              <span><strong>{copiedCount}</strong>本地</span>
              <span><strong>{skippedCount}</strong>跳过</span>
              <span className={missingCount ? "warn" : ""}><strong>{missingCount}</strong>缺失</span>
              <span className={failedCount ? "danger" : ""}><strong>{failedCount}</strong>失败</span>
            </div>
            {ready && allAssets.length ? (
              <>
                <div className={`asset-summary-line ${assetIssueCount ? "warn" : "ok"}`}>
                  <strong>{assetIssueCount ? `${assetIssueCount} 个图片问题需要确认` : "图片检查通过"}</strong>
                  <span>{assetIssueCount ? "缺失或失败的图片会影响发布结果。" : "本地和远程图片状态正常，详情已折叠。"}</span>
                </div>
                {showAssetList && (
                  <div className="asset-list">
                    {problemAssets.length > 0 && (
                      <>
                        <div className="asset-group-title">需要处理</div>
                        {problemAssets.map((asset) => (
                          <AssetRow
                            key={asset.id}
                            asset={asset}
                            disabled={progress.running}
                            selected={selectedAssetIds.has(asset.id)}
                            onToggle={() => setSelectedAssetIds(toggleSet(selectedAssetIds, asset.id))}
                          />
                        ))}
                      </>
                    )}
                    {settledAssets.length > 0 && (
                      <>
                        <div className="asset-group-title">{problemAssets.length ? "已处理" : "全部资源"}</div>
                        {settledAssets.map((asset) => (
                          <AssetRow
                            key={asset.id}
                            asset={asset}
                            disabled={progress.running}
                            selected={selectedAssetIds.has(asset.id)}
                            onToggle={() => setSelectedAssetIds(toggleSet(selectedAssetIds, asset.id))}
                          />
                        ))}
                      </>
                    )}
                  </div>
                )}
              </>
            ) : ready ? (
              <EmptyState
                title="未发现图片资源"
                detail="这篇 Markdown 没有本地图片或远程图片引用，可以直接发布。"
              />
            ) : (
              <EmptyState
                title="暂无图片资源"
                detail="选择 Markdown 后会列出本地、远程和缺失图片。"
                actionLabel="选择 Markdown"
                onAction={() => void chooseMarkdown()}
              />
            )}
          </section>
        </aside>
      </main>

      <footer className="footer-row">
        <button className="ghost" onClick={() => setLogOpen((open) => !open)}>
          {logOpen ? "收起处理详情" : "查看处理详情"}
        </button>
        <button className="ghost" disabled={!uploadRoot} onClick={() => uploadRoot && void window.cnblogs.files.openPath(uploadRoot)}>
          打开 upload 目录
        </button>
        <span>{config.configPath}</span>
      </footer>

      {logOpen && (
        <section className="log-drawer" aria-label="处理详情">
          {logs.length ? logs.map((line, index) => <div key={`${line}-${index}`}>{line}</div>) : <div>暂无日志</div>}
        </section>
      )}

      {publishConfirmation && (
        <div className="confirm-backdrop" role="presentation">
          <section className="confirm-dialog" role="dialog" aria-modal="true" aria-labelledby="confirm-publish-title">
            <div>
              <strong id="confirm-publish-title">
                {publishConfirmation.reason === "title-mismatch" ? "确认更新目标" : "确认手动 ID"}
              </strong>
              <p>
                {publishConfirmation.reason === "title-mismatch"
                  ? "当前标题和选中的更新目标标题不一致。继续后会覆盖这篇已有内容。"
                  : "当前已有 ID 没有在远程列表中匹配到内容。继续前请确认 ID 没填错。"}
              </p>
            </div>
            <dl>
              <div>
                <dt>更新 ID</dt>
                <dd>#{publishConfirmation.postId}</dd>
              </div>
              {publishConfirmation.targetTitle && (
                <div>
                  <dt>远程标题</dt>
                  <dd>{publishConfirmation.targetTitle}</dd>
                </div>
              )}
              <div>
                <dt>本次标题</dt>
                <dd>{publishConfirmation.title}</dd>
              </div>
            </dl>
            <div className="confirm-actions">
              <button className="secondary" onClick={() => setPublishConfirmation(null)}>返回检查</button>
              <button
                className="danger"
                onClick={() => {
                  const next = publishConfirmation;
                  setPublishConfirmation(null);
                  void publishCurrent(next.publish, { confirmed: true });
                }}
              >
                {publishConfirmation.publish ? "确认更新并发布" : "确认更新并保存草稿"}
              </button>
            </div>
          </section>
        </div>
      )}

      <section className="contact-watermark" aria-label="欢迎交流">
        <div>
          <strong>欢迎交流</strong>
          <span>有问题、想法或改进建议，随时来聊。</span>
        </div>
        <div className="contact-links">
          <button onClick={() => void window.cnblogs.files.openPath("https://www.cnblogs.com/Cava1i")}>博客</button>
          <button onClick={() => void window.cnblogs.files.openPath("https://github.com/Cava1i")}>GitHub</button>
          <button onClick={() => {
            void window.cnblogs.clipboard.writeText("Cava1i@163.com");
            setNotice("邮箱已复制：Cava1i@163.com");
          }}>
            Cava1i@163.com
          </button>
        </div>
      </section>
    </div>
  );
}

function EmptyState({
  title,
  detail,
  actionLabel,
  onAction
}: {
  title: string;
  detail: string;
  actionLabel?: string;
  onAction?: () => void;
}) {
  return (
    <div className="empty-row">
      <strong>{title}</strong>
      <span>{detail}</span>
      {actionLabel && onAction && <button className="secondary compact-button" onClick={onAction}>{actionLabel}</button>}
    </div>
  );
}

function ChipList({ items, emptyLabel, onRemove }: { items: string[]; emptyLabel: string; onRemove: (value: string) => void }) {
  return (
    <div className="chip-list" aria-label="已选项">
      {items.length ? items.map((item) => (
        <button className="chip" key={item} onClick={() => onRemove(item)}>
          {item}
          <X size={13} />
        </button>
      )) : <span>{emptyLabel}</span>}
    </div>
  );
}

function AssetRow({ asset, disabled = false, selected, onToggle }: { asset: AssetItem; disabled?: boolean; selected: boolean; onToggle: () => void }) {
  return (
    <div className={`asset-row ${asset.kind} ${asset.status}`}>
      <label>
        <input type="checkbox" checked={selected} disabled={disabled || asset.kind !== "local"} onChange={onToggle} />
        <Image size={18} />
        <span title={asset.displayName}>{asset.displayName}</span>
      </label>
      <StatusPill status={asset.status} />
      <div className="asset-actions">
        {asset.path && <button onClick={() => void window.cnblogs.files.revealPath(asset.path!)}>定位</button>}
        {asset.url && <button onClick={() => void window.cnblogs.clipboard.writeText(asset.url!)}>复制 URL</button>}
      </div>
    </div>
  );
}

function StatusPill({ status }: { status: AssetStatus }) {
  const labels: Record<AssetStatus, string> = {
    pending: "待上传",
    uploading: "上传中",
    uploaded: "已上传",
    replaced: "已替换",
    missing: "未找到",
    skipped: "已跳过",
    failed: "失败"
  };
  return <span className={`pill ${status}`}>{labels[status]}</span>;
}

function toggleSet<T>(source: Set<T>, value: T): Set<T> {
  const next = new Set(source);
  if (next.has(value)) {
    next.delete(value);
  } else {
    next.add(value);
  }
  return next;
}

function normalizeTitle(value: string): string {
  return value.trim().replace(/\s+/g, " ").toLowerCase();
}

function mergeStringList(selected: string[], manual: string): string[] | undefined {
  const values = [...selected, ...manual.split(",").map((item) => item.trim()).filter(Boolean)];
  return [...new Set(values)].length ? [...new Set(values)] : undefined;
}

function mergeNumberList(selected: number[], manual: string): number[] | null {
  const values = [...selected];
  for (const item of manual.split(",")) {
    const trimmed = item.trim();
    if (!trimmed) {
      continue;
    }
    const numberValue = Number(trimmed);
    if (!Number.isInteger(numberValue)) {
      return null;
    }
    values.push(numberValue);
  }
  return [...new Set(values)];
}

function updateAssetStatus(bundle: PreparedBundle, assetId: string, status: AssetStatus, url?: string): PreparedBundle {
  const update = (asset: AssetItem): AssetItem => asset.id === assetId ? { ...asset, status, url: url || asset.url } : asset;
  return {
    ...bundle,
    copiedImages: bundle.copiedImages.map(update),
    skippedImages: bundle.skippedImages.map(update),
    missingImages: bundle.missingImages.map(update)
  };
}
