import { contextBridge, ipcRenderer } from "electron";

import type {
  DeleteAssetsInput,
  InitialState,
  IpcResult,
  ListPostsInput,
  ListTaxonomyInput,
  NativeCnblogsApi,
  PreparedBundle,
  PrepareMarkdownInput,
  PostCategory,
  PostSummary,
  PostTag,
  PublicConfig,
  PublishEvent,
  PublishInput,
  SaveConfigInput
} from "../src/shared/ipc";

const bridgeInvoke = <T>(method: string, params?: unknown): Promise<IpcResult<T>> => {
  return ipcRenderer.invoke("bridge:request", { method, params }) as Promise<IpcResult<T>>;
};

const nativeInvoke = <T>(channel: string, params?: unknown): Promise<IpcResult<T>> => {
  return ipcRenderer.invoke(channel, params) as Promise<IpcResult<T>>;
};

type PublishEventHandler = (event: PublishEvent) => void;

const MAX_BUFFERED_JOBS = 20;
const MAX_BUFFERED_EVENTS_PER_JOB = 500;
const publishEventHandlers = new Map<string, Set<PublishEventHandler>>();
const publishEventBacklog = new Map<string, PublishEvent[]>();

ipcRenderer.on("bridge:event", (_event: Electron.IpcRendererEvent, payload: PublishEvent) => {
  const jobId = payload?.jobId;
  if (!jobId) {
    return;
  }

  const handlers = publishEventHandlers.get(jobId);
  if (handlers?.size) {
    for (const handler of handlers) {
      handler(payload);
    }
    return;
  }

  const backlog = publishEventBacklog.get(jobId) ?? [];
  backlog.push(payload);
  if (backlog.length > MAX_BUFFERED_EVENTS_PER_JOB) {
    backlog.shift();
  }
  publishEventBacklog.set(jobId, backlog);
  while (publishEventBacklog.size > MAX_BUFFERED_JOBS) {
    const oldestJobId = publishEventBacklog.keys().next().value as string | undefined;
    if (!oldestJobId) {
      break;
    }
    publishEventBacklog.delete(oldestJobId);
  }
});

const addPublishEventHandler = (jobId: string, handler: PublishEventHandler): (() => void) => {
  const handlers = publishEventHandlers.get(jobId) ?? new Set<PublishEventHandler>();
  handlers.add(handler);
  publishEventHandlers.set(jobId, handlers);

  const backlog = publishEventBacklog.get(jobId);
  if (backlog) {
    publishEventBacklog.delete(jobId);
    for (const event of backlog) {
      handler(event);
    }
  }

  return () => {
    const currentHandlers = publishEventHandlers.get(jobId);
    if (!currentHandlers) {
      return;
    }
    currentHandlers.delete(handler);
    if (!currentHandlers.size) {
      publishEventHandlers.delete(jobId);
    }
  };
};

const api: NativeCnblogsApi = {
  app: {
    getInitialState: () => bridgeInvoke<InitialState>("app.getInitialState")
  },
  config: {
    get: () => bridgeInvoke<PublicConfig>("config.get"),
    save: (input: SaveConfigInput) => bridgeInvoke<PublicConfig>("config.save", input),
    reset: () => bridgeInvoke<void>("config.reset")
  },
  files: {
    chooseMarkdown: () => nativeInvoke<{ path: string } | null>("native:chooseMarkdown"),
    prepareMarkdown: (input: PrepareMarkdownInput) =>
      bridgeInvoke<PreparedBundle>("bundle.prepare", input),
    openPath: (path: string) => nativeInvoke<void>("native:openPath", path),
    revealPath: (path: string) => nativeInvoke<void>("native:revealPath", path)
  },
  assets: {
    delete: (input: DeleteAssetsInput) => bridgeInvoke<PreparedBundle>("bundle.deleteAssets", input),
    copyUrl: (url: string) => nativeInvoke<void>("native:writeClipboard", url)
  },
  remote: {
    listPosts: (input: ListPostsInput) => bridgeInvoke<PostSummary[]>("remote.listPosts", input),
    listTags: (input: ListTaxonomyInput) => bridgeInvoke<PostTag[]>("remote.listTags", input),
    listCategories: (input: ListTaxonomyInput) =>
      bridgeInvoke<PostCategory[]>("remote.listCategories", input)
  },
  publish: {
    start: (input: PublishInput) => bridgeInvoke<{ jobId: string }>("publish.start", input),
    cancel: (jobId: string) => bridgeInvoke<void>("publish.cancel", { jobId }),
    onEvent: addPublishEventHandler
  },
  clipboard: {
    writeText: (text: string) => nativeInvoke<void>("native:writeClipboard", text)
  }
};

contextBridge.exposeInMainWorld("cnblogs", api);
