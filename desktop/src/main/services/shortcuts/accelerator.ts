import { acceleratorToken } from "../../../../../shared/accelerators";
export { normalizeAcceleratorKey } from "../../../../../shared/accelerators";

export function formatTrayShortcut(accelerator: string | null | undefined, platform: NodeJS.Platform): string {
  const value = accelerator?.trim() ?? "";
  if (platform !== "darwin") {
    return value.replace(/CommandOrControl|CmdOrCtrl|Control/gi, "Ctrl");
  }
  const keys = value.split("+").map(key => acceleratorToken(key.trim(), platform));
  const symbols = new Map([["ctrl", "⌃"], ["alt", "⌥"], ["shift", "⇧"], ["cmd", "⌘"]]);
  const prefix = Array.from(symbols, ([key, symbol]) => keys.includes(key) ? symbol : "").join("");
  return prefix + keys.filter(key => !symbols.has(key)).join("+");
}
