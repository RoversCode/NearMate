import { execFile } from "node:child_process";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { promisify } from "node:util";
import { expect, it } from "vitest";

const require = createRequire(import.meta.url);

// 在有图形会话的 Mac 上手动复跑。仅使用透明的空白画布，不访问其他窗口、系统剪贴板或麦克风。
// cd desktop && NEARMATE_TEST_MAC_WINDOW=1 node_modules/.bin/vitest run macAvatarWindow.integration
it.runIf(process.platform === "darwin" && process.env.NEARMATE_TEST_MAC_WINDOW === "1")(
  "真实透明 NSPanel 隐藏时暂停 Pixi，召回后恢复绘制且不抢键盘焦点",
  async () => {
    const output = await mkdtemp(join(tmpdir(), "nearmate-window-"));
    try {
      await bundle(output, "preload.cjs", 'import "./src/preload/index";');
      await bundle(output, "stage.js", renderer);
      await bundle(output, "main.cjs", main);
      await writeFile(join(output, "index.html"), '<!doctype html><body style="margin:0"><script src="stage.js"></script></body>');
      const env = { ...process.env };
      delete env.ELECTRON_RUN_AS_NODE;
      const { stdout } = await promisify(execFile)(require("electron") as string, [join(output, "main.cjs")], {
        env, timeout: 20_000
      });
      const line = stdout.split("\n").find(item => item.startsWith("AVATAR_TEST "));
      expect(line).toBeDefined();
      const { hidden, stillHidden, resumed, focused, allSpaces } = JSON.parse(line!.slice("AVATAR_TEST ".length));
      expect(hidden.running).toBe(false);
      expect(stillHidden.frames).toBe(hidden.frames);
      expect(resumed.running).toBe(true);
      expect(resumed.frames).toBeGreaterThan(hidden.frames);
      expect(focused).toBe(false);
      expect(allSpaces).toBe(true);
    } finally {
      await rm(output, { recursive: true, force: true });
    }
  }, 45_000
);

async function bundle(output: string, name: string, source: string) {
  const { build } = await import("vite");
  const entry = resolve("mac-window-" + name + ".ts");
  await build({
    configFile: false, publicDir: false, logLevel: "error",
    plugins: [{
      name: "mac-window-test",
      resolveId: id => id === entry ? entry : null,
      load: id => id === entry ? source : null
    }],
    define: { "process.env.NODE_ENV": '"production"' },
    build: {
      outDir: output, emptyOutDir: false, minify: false,
      lib: { entry, formats: [name === "stage.js" ? "iife" : "cjs"], name: "AvatarTest", fileName: () => name },
      rollupOptions: { external: ["electron", "node:path"], output: { inlineDynamicImports: true } }
    }
  });
}

const renderer = `
  import "pixi.js/unsafe-eval";
  import { Application } from "pixi.js";
  import { watchAvatarStageDisplay } from "./src/renderer/src/components/avatarStageDisplay";
  (async () => {
    const app = new Application();
    await app.init({ width: 32, height: 32, backgroundAlpha: 0, preference: "webgl", resolution: devicePixelRatio });
    document.body.append(app.canvas);
    let frames = 0;
    app.ticker.add(() => frames++);
    watchAvatarStageDisplay(app, devicePixelRatio);
    window.sample = () => ({ frames, running: app.ticker.started });
  })();
`;

const main = `
  import { app, BrowserWindow } from "electron";
  import { join } from "node:path";
  import { buildWindowBootstrapArgument } from "./src/shared/windowBootstrap";
  import { buildAvatarWindowOptions } from "./src/main/windows/windowOptions";
  import { applyAvatarWindowPresentationMode } from "./src/main/windows/avatarWindowPresentation";
  app.setPath("userData", join(__dirname, "profile"));
  app.setActivationPolicy("accessory");
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  app.whenReady().then(async () => {
    const bootstrap = buildWindowBootstrapArgument({ kind: "avatar", runtime: {
      controlGateway: {}, live2d: { defaultModelPath: "", catalog: [] }
    } });
    const options = buildAvatarWindowOptions(join(__dirname, "preload.cjs"), bootstrap);
    const win = new BrowserWindow({ ...options, width: 32, height: 32 });
    win.webContents.setAudioMuted(true);
    applyAvatarWindowPresentationMode(win, "passive");
    await win.loadFile(join(__dirname, "index.html"));
    const read = () => win.webContents.executeJavaScript("window.sample?.()");
    async function until(predicate) {
      for (let i = 0; i < 100; i++) {
        await delay(30);
        const sample = await read();
        if (sample && predicate(sample)) return sample;
      }
      throw new Error("Timed out waiting for the expected frame state");
    }
    win.showInactive();
    await until(sample => sample.frames > 2);
    applyAvatarWindowPresentationMode(win, "hidden");
    const hidden = await until(sample => !sample.running);
    await delay(300);
    const stillHidden = await read();
    applyAvatarWindowPresentationMode(win, "summoned");
    const resumed = await until(sample => sample.frames > hidden.frames);
    console.log("AVATAR_TEST " + JSON.stringify({
      hidden, stillHidden, resumed, focused: win.isFocused(), allSpaces: win.isVisibleOnAllWorkspaces()
    }));
    app.exit(0);
  }).catch(error => { console.error(error); app.exit(1); });
`;
