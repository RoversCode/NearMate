/** Electron 接受多种等价的修饰键名称，保留原设置上报，只在比较和展示时展开。 */
export function acceleratorToken(token: string, platform: string): string {
  switch (token.toLowerCase()) {
    case "commandorcontrol":
    case "cmdorctrl": return platform === "darwin" ? "cmd" : "ctrl";
    case "super":
    case "meta": return platform === "darwin" ? "cmd" : "super";
    case "command":
    case "cmd": return "cmd";
    case "control":
    case "ctrl": return "ctrl";
    case "alt":
    case "option": return "alt";
    case "shift": return "shift";
    default: return token;
  }
}

export function normalizeAcceleratorKey(accelerator: string, platform: string): string {
  return accelerator.split("+").map(token => acceleratorToken(token.trim(), platform).toLowerCase()).sort().join("+");
}
