import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { EventEmitter } from "node:events";
import path from "node:path";
import readline from "node:readline";

import type { AssetStatus, IpcError, IpcResult, PublishEvent, PublishResult } from "../src/shared/ipc";

type BridgeResponse<T> = IpcResult<T> & { id?: string };
type PendingRequest<T> = {
  resolve: (value: IpcResult<T>) => void;
  reject: (reason?: unknown) => void;
};

type RawBridgeEvent = {
  event: string;
  jobId?: string;
  payload?: unknown;
};

const INTERNAL_ERROR: IpcError = {
  code: "INTERNAL_ERROR",
  message: "Python bridge is not available"
};

export class PythonBridge extends EventEmitter {
  private child: ChildProcessWithoutNullStreams | null = null;
  private nextId = 1;
  private pending = new Map<string, PendingRequest<unknown>>();

  constructor(private readonly projectRoot: string) {
    super();
  }

  request<T>(method: string, params?: unknown): Promise<IpcResult<T>> {
    const child = this.ensureChild();
    const id = `req_${this.nextId++}`;
    const payload = JSON.stringify({ id, method, params: params ?? {} });

    return new Promise<IpcResult<T>>((resolve, reject) => {
      this.pending.set(id, {
        resolve: resolve as PendingRequest<unknown>["resolve"],
        reject
      });
      child.stdin.write(`${payload}\n`, "utf8", (error) => {
        if (!error) {
          return;
        }
        this.pending.delete(id);
        resolve({ ok: false, error: { ...INTERNAL_ERROR, message: error.message } });
      });
    });
  }

  dispose(): void {
    if (this.child) {
      this.child.kill();
      this.child = null;
    }
  }

  private ensureChild(): ChildProcessWithoutNullStreams {
    if (this.child && !this.child.killed) {
      return this.child;
    }

    const python = process.env.CNBLOGS_PYTHON || "python";
    const child = spawn(python, ["-m", "cnblog_tool.electron_bridge"], {
      cwd: this.projectRoot,
      env: { ...process.env, PYTHONIOENCODING: "utf-8" },
      stdio: ["pipe", "pipe", "pipe"]
    });

    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");

    const lines = readline.createInterface({ input: child.stdout });
    lines.on("line", (line) => this.handleLine(line));

    child.stderr.on("data", (chunk: string) => {
      this.emit("stderr", chunk);
    });

    child.on("exit", () => {
      this.child = null;
      for (const [id, request] of this.pending) {
        request.resolve({ ok: false, error: INTERNAL_ERROR });
        this.pending.delete(id);
      }
    });

    this.child = child;
    return child;
  }

  private handleLine(line: string): void {
    if (!line.trim()) {
      return;
    }

    let message: BridgeResponse<unknown> | RawBridgeEvent;
    try {
      message = JSON.parse(line) as BridgeResponse<unknown> | RawBridgeEvent;
    } catch {
      this.emit("stderr", `Invalid bridge JSON: ${line}`);
      return;
    }

    if ("event" in message) {
      this.emit("event", normalizeBridgeEvent(message));
      return;
    }

    const id = message.id;
    if (!id) {
      this.emit("stderr", `Bridge response without id: ${line}`);
      return;
    }

    const request = this.pending.get(id);
    if (!request) {
      return;
    }
    this.pending.delete(id);
    request.resolve(message);
  }
}

export function projectRootFromCompiledMain(): string {
  return path.resolve(__dirname, "..", "..");
}

function normalizeBridgeEvent(message: RawBridgeEvent): PublishEvent {
  const payload = (message.payload ?? {}) as Record<string, unknown>;
  const jobId = String(message.jobId || payload.jobId || "");

  switch (message.event) {
    case "publish.log":
      return { type: "log", jobId, message: String(payload.message || "") };
    case "publish.progress":
      return {
        type: "progress",
        jobId,
        percent: Number(payload.percent || 0),
        stage: String(payload.stage || "")
      };
    case "publish.assetStatus":
      return {
        type: "assetStatus",
        jobId,
        assetId: String(payload.assetId || ""),
        status: toAssetStatus(payload.status),
        url: typeof payload.url === "string" ? payload.url : undefined
      };
    case "publish.succeeded":
      return {
        type: "succeeded",
        jobId,
        result: payload.result as PublishResult
      };
    case "publish.failed":
      return {
        type: "failed",
        jobId,
        error: payload.error as IpcError
      };
    default:
      return {
        type: "log",
        jobId,
        message: `Unknown bridge event: ${message.event}`
      };
  }
}

function toAssetStatus(value: unknown): AssetStatus {
  const candidate = String(value || "pending");
  if (
    candidate === "pending" ||
    candidate === "uploading" ||
    candidate === "uploaded" ||
    candidate === "replaced" ||
    candidate === "missing" ||
    candidate === "skipped" ||
    candidate === "failed"
  ) {
    return candidate;
  }
  return "pending";
}
