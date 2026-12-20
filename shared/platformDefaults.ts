import baseSettings from "./default-settings.json";
import macSettings from "./macos-settings.json";

export const isMac = typeof navigator !== "undefined" && /^Mac/i.test(navigator.platform);

// 与后端启动默认值一致。用户保存后的 accelerator 由设置快照覆盖。
export default isMac ? { ...baseSettings, ...macSettings } : baseSettings;
