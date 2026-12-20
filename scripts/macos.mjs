// macOS 仅用本地工具组装。正式应用不依赖开发环境或 Homebrew。
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { release } from "node:os";

const root = fileURLToPath(new URL("../", import.meta.url));
const python = join(root, ".venv/bin/python");
const [command, ...options] = process.argv.slice(2);
function run(program, ...args) {
  execFileSync(program, args, { cwd: root, stdio: "inherit", env: process.env });
}

function main() {
  if (process.platform !== "darwin" || Number(release().split(".")[0]) < 24) {
    throw new Error("请在 macOS 15 或更新版本的原生终端中运行。");
  }
  if (!["setup", "build"].includes(command) || options.some(option => option !== "--all-voices")) {
    throw new Error("用法为 pnpm macos:setup [--all-voices] 或 pnpm macos:build [--all-voices]");
  }
  if (process.arch === "x64" && execFileSync("/usr/sbin/sysctl", ["-in", "sysctl.proc_translated"], { encoding: "utf8" }).trim() === "1") {
    throw new Error("请停用 Rosetta 转译并使用原生 arm64 版 Node.js。");
  }
  for (const program of ["uv", "pnpm", "ffmpeg", "ffprobe", "livekit-server", "clang"]) {
    try {
      execFileSync("/usr/bin/which", [program], { stdio: "ignore" });
    } catch {
      throw new Error(`找不到 ${program}，请按照 MACOS.md 准备构建依赖。`);
    }
  }
  run("/usr/bin/xcrun", "--find", "clang");
  if (command === "setup") {
    run("pnpm", "install", "--frozen-lockfile");
    run("pnpm", "run", "python:install:macos");
  } else if (!existsSync(python)) {
    throw new Error("请先运行 pnpm macos:setup。");
  }
  if (command === "build") {
    // 构建前同步已锁定的 StreamVox 官方 wheel 和本地语音断句扩展。
    run("uv", "sync", "--frozen", "--python", "3.12.13", "--managed-python", "--extra", "dev");
  }
  run("uv", "pip", "check", "--python", python);
  run(python, "installer/prepare_native_runtime.py");
  run(python, "installer/prepare_realtime_assets.py");
  if (options.includes("--all-voices")) {
    run(python, "installer/macos/prepare_voices.py", ...(command === "build" ? ["--install"] : []));
  }
  if (command === "setup") {
    run(python, "installer/verify_native_audio_runtime.py", "installer/model-catalog.json");
    console.log("环境准备完毕，可运行 pnpm dev 或 pnpm macos:build。");
    return;
  }
  run("pnpm", "run", "build");
  run(process.execPath, "desktop/scripts/prepareMacIcon.cjs");
  process.env.CSC_IDENTITY_AUTO_DISCOVERY = "false";
  run("pnpm", "--filter", "companion-desktop", "exec", "electron-builder", "--mac", "--dir", "--config", "electron-builder-macos.cjs");
  run(python, "installer/macos/package.py");
}

try {
  main();
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
