import { app, BrowserWindow, clipboard, dialog, ipcMain, shell, type OpenDialogOptions } from "electron";
import fs from "node:fs";
import path from "node:path";

import { PythonBridge, projectRootFromCompiledMain } from "./pythonBridge";
import type { IpcError, IpcResult, PublishEvent } from "../src/shared/ipc";

let mainWindow: BrowserWindow | null = null;
let bridge: PythonBridge | null = null;

app.disableHardwareAcceleration();
app.commandLine.appendSwitch("disable-gpu");
app.commandLine.appendSwitch("disable-gpu-compositing");
app.setPath("userData", path.join(projectRootFromCompiledMain(), ".electron-user-data"));

const ok = <T>(data: T): IpcResult<T> => ({ ok: true, data });

const fail = (message: string, code: IpcError["code"] = "INTERNAL_ERROR"): IpcResult<never> => ({
  ok: false,
  error: { code, message }
});

function getBridge(): PythonBridge {
  if (!bridge) {
    bridge = new PythonBridge(projectRootFromCompiledMain());
    bridge.on("event", (event: PublishEvent) => {
      for (const window of BrowserWindow.getAllWindows()) {
        window.webContents.send("bridge:event", event);
      }
    });
    bridge.on("stderr", (message: string) => {
      if (message.trim()) {
        console.warn(`[python] ${message.trim()}`);
      }
    });
  }
  return bridge;
}

async function createWindow(): Promise<void> {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 1080,
    minHeight: 720,
    title: "cnblogs-markdown-publisher",
    backgroundColor: "#f6f8fb",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false
    }
  });

  if (process.env.ELECTRON_RENDERER_URL) {
    await mainWindow.loadURL(process.env.ELECTRON_RENDERER_URL);
  } else if (app.isPackaged || process.env.ELECTRON_RENDERER_MODE === "built") {
    await mainWindow.loadFile(path.join(projectRootFromCompiledMain(), "dist-renderer", "index.html"));
  } else {
    await mainWindow.loadURL("http://127.0.0.1:5174");
  }
}

app.whenReady().then(async () => {
  registerIpcHandlers();
  await createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      void createWindow();
    }
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});

app.on("before-quit", () => {
  bridge?.dispose();
});

function registerIpcHandlers(): void {
  ipcMain.handle("bridge:request", async (_event, request: { method: string; params?: unknown }) => {
    return getBridge().request(request.method, request.params);
  });

  ipcMain.handle("native:chooseMarkdown", async () => {
    const options: OpenDialogOptions = {
      title: "选择 Markdown 文件",
      properties: ["openFile"],
      filters: [{ name: "Markdown", extensions: ["md", "mkd", "markdown"] }]
    };
    const result = mainWindow
      ? await dialog.showOpenDialog(mainWindow, options)
      : await dialog.showOpenDialog(options);
    if (result.canceled || result.filePaths.length === 0) {
      return ok(null);
    }
    return ok({ path: result.filePaths[0] });
  });

  ipcMain.handle("native:openPath", async (_event, targetPath: string) => {
    try {
      if (/^https?:\/\//i.test(targetPath)) {
        await shell.openExternal(targetPath);
        return ok(undefined);
      }
      const error = await shell.openPath(targetPath);
      return error ? fail(error) : ok(undefined);
    } catch (error) {
      return fail(error instanceof Error ? error.message : String(error));
    }
  });

  ipcMain.handle("native:revealPath", async (_event, targetPath: string) => {
    try {
      const stats = fs.existsSync(targetPath) ? fs.statSync(targetPath) : null;
      if (stats?.isFile()) {
        shell.showItemInFolder(targetPath);
        return ok(undefined);
      }
      const error = await shell.openPath(targetPath);
      return error ? fail(error) : ok(undefined);
    } catch (error) {
      return fail(error instanceof Error ? error.message : String(error));
    }
  });

  ipcMain.handle("native:writeClipboard", (_event, text: string) => {
    clipboard.writeText(text);
    return ok(undefined);
  });
}
