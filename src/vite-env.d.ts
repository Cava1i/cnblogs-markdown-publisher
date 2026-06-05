/// <reference types="vite/client" />

import type { NativeCnblogsApi } from "./shared/ipc";

declare global {
  interface Window {
    cnblogs: NativeCnblogsApi;
  }
}

export {};
