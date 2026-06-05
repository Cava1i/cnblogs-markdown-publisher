export type PostType = "blogpost" | "article";

export type IpcErrorCode =
  | "CONFIG_NOT_FOUND"
  | "TOKEN_MISSING"
  | "FILE_NOT_FOUND"
  | "UNSUPPORTED_FILE_TYPE"
  | "VALIDATION_ERROR"
  | "CNBLOGS_API_ERROR"
  | "NETWORK_ERROR"
  | "IMAGE_UPLOAD_QUOTA"
  | "IMAGE_UNSUPPORTED"
  | "CANCELLED"
  | "INTERNAL_ERROR";

export type IpcError = {
  code: IpcErrorCode;
  message: string;
  details?: unknown;
};

export type IpcResult<T> =
  | { ok: true; data: T }
  | { ok: false; error: IpcError };

export type PublicConfig = {
  blogId: string;
  username: string;
  hasAccessToken: boolean;
  imageWorkers: number;
  configPath: string;
};

export type InitialState = {
  config: PublicConfig;
  uploadRoot: string;
};

export type SaveConfigInput = {
  blogId?: string;
  username?: string;
  accessToken?: string;
  imageWorkers?: number;
};

export type PrepareMarkdownInput = {
  path: string;
  postType: PostType;
};

export type DeleteAssetsInput = {
  bundleId: string;
  assetIds: string[];
};

export type AssetStatus =
  | "pending"
  | "uploading"
  | "uploaded"
  | "replaced"
  | "missing"
  | "skipped"
  | "failed";

export type AssetItem = {
  id: string;
  source: string;
  displayName: string;
  kind: "local" | "skipped" | "missing";
  status: AssetStatus;
  path?: string;
  url?: string;
};

export type PreparedBundle = {
  bundleId: string;
  sourcePath: string;
  markdownPath: string;
  bundleDir: string;
  assetsDir: string;
  copiedImages: AssetItem[];
  skippedImages: AssetItem[];
  missingImages: AssetItem[];
  association?: {
    postId: number;
    title: string;
    postType: PostType;
    contentMatches: boolean;
  };
};

export type ListPostsInput = {
  postType: PostType;
  search?: string;
};

export type ListTaxonomyInput = {
  postType: PostType;
};

export type PostSummary = {
  postId: number;
  title: string;
  isPublished: boolean;
  isDraft: boolean;
  postType: PostType;
  statusText: string;
  typeText: string;
};

export type PostTag = {
  tagId: number;
  name: string;
};

export type PostCategory = {
  categoryId: number;
  title: string;
  displayName: string;
};

export type PublishSettings = {
  description?: string;
  featuredImage?: string;
  entryName?: string;
  accessPermission: 0 | 8 | 268435456;
  password?: string;
  siteCategoryId?: number;
  displayOnHomePage: boolean;
  isAllowComments: boolean;
  isPinned: boolean;
  inSiteCandidate: boolean;
  inSiteHome: boolean;
};

export type PublishInput = {
  bundleId: string;
  postType: PostType;
  title?: string;
  postId?: number;
  publish: boolean;
  categoryIds?: number[];
  tagNames?: string[];
  imageWorkers: number;
  settings?: PublishSettings;
};

export type PublishResult = {
  postId: number;
  title: string;
  postType: PostType;
  published: boolean;
  url?: string;
};

export type PublishEvent =
  | { type: "log"; jobId: string; message: string }
  | { type: "progress"; jobId: string; percent: number; stage: string }
  | {
      type: "assetStatus";
      jobId: string;
      assetId: string;
      status: AssetStatus;
      url?: string;
    }
  | { type: "succeeded"; jobId: string; result: PublishResult }
  | { type: "failed"; jobId: string; error: IpcError };

export type NativeCnblogsApi = {
  app: {
    getInitialState(): Promise<IpcResult<InitialState>>;
  };
  config: {
    get(): Promise<IpcResult<PublicConfig>>;
    save(input: SaveConfigInput): Promise<IpcResult<PublicConfig>>;
    reset(): Promise<IpcResult<void>>;
  };
  files: {
    chooseMarkdown(): Promise<IpcResult<{ path: string } | null>>;
    prepareMarkdown(input: PrepareMarkdownInput): Promise<IpcResult<PreparedBundle>>;
    openPath(path: string): Promise<IpcResult<void>>;
    revealPath(path: string): Promise<IpcResult<void>>;
  };
  assets: {
    delete(input: DeleteAssetsInput): Promise<IpcResult<PreparedBundle>>;
    copyUrl(url: string): Promise<IpcResult<void>>;
  };
  remote: {
    listPosts(input: ListPostsInput): Promise<IpcResult<PostSummary[]>>;
    listTags(input: ListTaxonomyInput): Promise<IpcResult<PostTag[]>>;
    listCategories(input: ListTaxonomyInput): Promise<IpcResult<PostCategory[]>>;
  };
  publish: {
    start(input: PublishInput): Promise<IpcResult<{ jobId: string }>>;
    cancel(jobId: string): Promise<IpcResult<void>>;
    onEvent(jobId: string, handler: (event: PublishEvent) => void): () => void;
  };
  clipboard: {
    writeText(text: string): Promise<IpcResult<void>>;
  };
};
