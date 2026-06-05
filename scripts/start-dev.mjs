import { spawn, spawnSync } from "node:child_process";
import http from "node:http";
import net from "node:net";
import path from "node:path";

const root = process.cwd();
const npmCommand = process.platform === "win32" ? "npm.cmd" : "npm";
const electronCommand = process.platform === "win32"
  ? path.join(root, "node_modules", ".bin", "electron.cmd")
  : path.join(root, "node_modules", ".bin", "electron");
const host = process.env.ELECTRON_RENDERER_HOST || "127.0.0.1";
const preferredPort = parsePort(
  process.env.ELECTRON_RENDERER_PORT || process.env.VITE_DEV_SERVER_PORT || "5174",
);
const children = new Set();
let shuttingDown = false;
const smokeTest = process.argv.includes("--smoke-test");

const port = await findAvailablePort(host, preferredPort);
const rendererUrl = `http://${host}:${port}`;

if (process.argv.includes("--print-url")) {
  console.log(rendererUrl);
  process.exit(0);
}

const childEnv = {
  ...process.env,
  ELECTRON_RENDERER_URL: rendererUrl,
  VITE_DEV_SERVER_PORT: String(port),
};

console.log(`[dev] Renderer: ${rendererUrl}`);
if (port !== preferredPort) {
  console.log(`[dev] Port ${preferredPort} is busy; using ${port}.`);
}

const vite = spawnManaged(
  npmCommand,
  ["run", "dev:renderer", "--", "--host", host, "--port", String(port), "--strictPort"],
  childEnv,
);

try {
  await waitForUrl(rendererUrl, 30_000);
  await runForeground(npmCommand, ["run", "build:electron"], childEnv);

  if (smokeTest) {
    console.log("[dev] Smoke test complete.");
    shutdown(0);
  } else {
    const electron = spawnManaged(
      electronCommand,
      [
        ".",
        "--disable-gpu",
        "--disable-gpu-compositing",
        "--disable-gpu-sandbox",
        "--disable-software-rasterizer",
      ],
      childEnv,
    );

    const exitCode = await waitForExit(electron);
    shutdown(exitCode ?? 0);
  }
} catch (error) {
  console.error(`[dev] ${error instanceof Error ? error.message : String(error)}`);
  shutdown(1);
}

function parsePort(value) {
  const portValue = Number.parseInt(value, 10);
  return Number.isInteger(portValue) && portValue > 0 && portValue < 65536 ? portValue : 5174;
}

function findAvailablePort(hostname, startPort) {
  return new Promise((resolve, reject) => {
    const tryPort = (candidate) => {
      if (candidate >= 65536) {
        reject(new Error("No available renderer port found."));
        return;
      }

      const server = net.createServer();
      server.once("error", (error) => {
        if (error.code === "EADDRINUSE" || error.code === "EACCES") {
          tryPort(candidate + 1);
          return;
        }
        reject(error);
      });
      server.once("listening", () => {
        server.close(() => resolve(candidate));
      });
      server.listen(candidate, hostname);
    };

    tryPort(startPort);
  });
}

function waitForUrl(url, timeoutMs) {
  const startedAt = Date.now();

  return new Promise((resolve, reject) => {
    const check = () => {
      const request = http.get(url, (response) => {
        response.resume();
        resolve();
      });

      request.once("error", () => {
        if (Date.now() - startedAt > timeoutMs) {
          reject(new Error(`Timed out waiting for renderer at ${url}.`));
          return;
        }
        setTimeout(check, 250);
      });
      request.setTimeout(2_000, () => {
        request.destroy();
      });
    };

    check();
  });
}

function runForeground(command, args, env) {
  return new Promise((resolve, reject) => {
    const child = spawnManaged(command, args, env);
    child.once("exit", (code) => {
      if (code === 0) {
        resolve();
        return;
      }
      reject(new Error(`${command} ${args.join(" ")} exited with code ${code ?? "unknown"}.`));
    });
  });
}

function spawnManaged(command, args, env) {
  const child = process.platform === "win32"
    ? spawn(process.env.ComSpec || "cmd.exe", ["/d", "/s", "/c", quoteWindowsCommand(command, args)], {
      cwd: root,
      env,
      shell: false,
      stdio: "inherit",
    })
    : spawn(command, args, {
    cwd: root,
    env,
    shell: false,
    stdio: "inherit",
  });

  children.add(child);
  child.once("exit", () => {
    children.delete(child);
    if (child === vite && !shuttingDown) {
      shutdown(1);
    }
  });
  return child;
}

function quoteWindowsCommand(command, args) {
  return [command, ...args].map(quoteWindowsArg).join(" ");
}

function quoteWindowsArg(value) {
  const text = String(value);
  if (!/[ \t&()^|<>"]/.test(text)) {
    return text;
  }
  return `"${text.replace(/"/g, '\\"')}"`;
}

function waitForExit(child) {
  return new Promise((resolve) => {
    child.once("exit", (code) => resolve(code));
  });
}

function shutdown(code) {
  if (shuttingDown) {
    return;
  }
  shuttingDown = true;
  for (const child of children) {
    terminateChild(child);
  }
  process.exitCode = code;
  setTimeout(() => process.exit(code), 100);
}

function terminateChild(child) {
  if (!child.pid || child.killed) {
    return;
  }

  if (process.platform === "win32") {
    spawnSync("taskkill", ["/pid", String(child.pid), "/T", "/F"], { stdio: "ignore" });
    return;
  }

  child.kill();
}

process.once("SIGINT", () => shutdown(130));
process.once("SIGTERM", () => shutdown(143));
