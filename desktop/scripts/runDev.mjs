import { spawn } from "node:child_process";

// Codex、VS Code 等宿主可能把 Electron 标为 Node；仅清理子进程环境。
const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
const windows = process.platform === "win32";
const command = windows ? env.ComSpec || "cmd.exe" : "electron-vite";
const args = windows ? ["/d", "/s", "/c", "chcp 65001>nul && electron-vite dev"] : ["dev"];
const child = spawn(command, args, { env, stdio: "inherit" });
child.on("error", error => {
  console.error(error.message);
  process.exitCode = 1;
});
for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => child.kill(signal));
}
child.on("exit", (code, signal) => { process.exitCode = code ?? (signal ? 1 : 0); });
