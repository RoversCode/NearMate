const { dirname, resolve } = require("node:path");

// 原生组件和模型在打包后放到 Contents/Resources/runtime，校验并签名后再发布。
module.exports = {
  appId: "com.nearmate.desktop",
  productName: "NearMate",
  extraMetadata: { productName: "NearMate" },
  electronDist: resolve(dirname(require.resolve("electron/package.json")), "dist"),
  directories: { output: "../installer/staging/macos-shell" },
  npmRebuild: false,
  asar: true,
  asarUnpack: ["**/*.node", "**/*.dylib", "**/@koromix/**", "**/@img/**"],
  files: ["dist-electron/**", "dist/renderer/**", "package.json"],
  mac: {
    target: "dir",
    identity: null,
    minimumSystemVersion: "15.0",
    category: "public.app-category.productivity",
    icon: "dist-brand/NearMate.icns",
    extendInfo: {
      NSMicrophoneUsageDescription: "NearMate 使用麦克风识别唤醒词、语音指令和对话。",
      NSAudioCaptureUsageDescription: "NearMate 使用系统播放的声音消除回声，减少把扬声器声音识别为你的指令。",
      NSScreenCaptureUsageDescription: "NearMate 在你使用屏幕理解和电脑操作时获取所选屏幕内容。",
      NSAppleEventsUsageDescription: "NearMate 在你授权电脑操作后与所选应用交互。"
    }
  }
};
