// 独立测试程序。只在临时目录载入构建好的播放页，不访问日常桌面配置。
const { app, BrowserWindow, ipcMain, session } = require("electron");
const path = require("node:path");
const readline = require("node:readline");
const profile = process.env.TEST_RTC_DATA;

app.setPath("userData", profile);
app.commandLine.appendSwitch("mute-audio");
app.commandLine.appendSwitch("autoplay-policy", "no-user-gesture-required");
app.commandLine.appendSwitch("host-resolver-rules", "MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1");
app.dock?.hide();

app.once("ready", async () => {
  session.defaultSession.setPermissionRequestHandler((_window, _permission, reply) => reply(false));
  session.defaultSession.setPermissionCheckHandler(() => false);
  const win = new BrowserWindow({
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      backgroundThrottling: false,
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true
    }
  });
  win.webContents.setAudioMuted(true);
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("render-process-gone", () => app.exit(2));
  ipcMain.on("result", (event, value) => {
    if (event.sender !== win.webContents) return;
    process.stdout.write("RTC " + JSON.stringify(value) + "\n");
    if (value.kind === "closed") app.quit();
  });
  const lines = readline.createInterface({ input: process.stdin });
  lines.on("close", () => app.quit());
  lines.on("line", line => win.webContents.send("cmd", JSON.parse(line)));
  await win.loadFile(path.join(profile, "..", "index.html"));
});
