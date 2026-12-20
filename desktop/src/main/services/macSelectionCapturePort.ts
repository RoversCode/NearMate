import { fileURLToPath } from "node:url";
import type { CapturedClipboardContent, MacSelectionCapturePort } from "./selectionClipboardTransaction";

export type PasteboardSnapshot = Array<Array<{ type: string; data: Buffer }>>;
type MacPasteboard = {
  changeCount(): number;
  snapshot(): PasteboardSnapshot;
  write(items: PasteboardSnapshot, expectedChangeCount?: number): void;
  fileUrls(): string[];
};

export type MacSelectionNative = {
  pasteboard: MacPasteboard;
  frontmostPid(): number;
  modifiersDown(): boolean;
  postCopy(pid: number): void;
};

const COPY_TIMEOUT_MS = 1500;
const POLL_MS = 20;

function waitForPasteboard(): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, POLL_MS));
}

function localFilePaths(urls: string[]): string[] {
  return urls.flatMap(url => {
    try {
      const path = fileURLToPath(url, { windows: false });
      return path.startsWith("/") && !path.includes("\0") ? [path] : [];
    } catch {
      return [];
    }
  });
}

export class MacAccessibilityRequiredError extends Error {
  constructor() {
    super("macOS accessibility permission required");
  }
}

/**
 * 不清空原剪贴板，只有原进程实际写入后才读选区。等待仅发生在快捷键触发后，
 * 不启动 osascript、不要求 Apple Events 授权，也不在后台监听键盘。
 */
export function createMacSelectionCapturePort(options: {
  isTrusted(): boolean;
  native(): MacSelectionNative;
  isQuitting?(): boolean;
}): MacSelectionCapturePort {
  return {
    async captureClipboardContent(clipboard) {
      if (!options.isTrusted()) throw new MacAccessibilityRequiredError();
      const native = options.native();
      const { pasteboard } = native;
      const pid = native.frontmostPid();
      const start = Date.now();
      const empty = (): CapturedClipboardContent => ({
        filePaths: [], text: "", html: "", imagePng: null,
        clipboardChanged: false, elapsedMs: Date.now() - start
      });
      if (pid <= 0) return empty();
      while (native.modifiersDown()) {
        if (Date.now() - start >= COPY_TIMEOUT_MS || options.isQuitting?.()) return empty();
        await waitForPasteboard();
      }
      if (native.frontmostPid() !== pid || options.isQuitting?.()) return empty();

      const baseline = pasteboard.changeCount();
      const original = pasteboard.snapshot();
      if (pasteboard.changeCount() !== baseline || native.frontmostPid() !== pid) return empty();
      native.postCopy(pid);
      const copyStart = Date.now();
      while (pasteboard.changeCount() === baseline) {
        if (Date.now() - copyStart >= COPY_TIMEOUT_MS) return empty();
        await waitForPasteboard();
      }
      const copied = pasteboard.changeCount();
      // 部分应用先声明类型再填充数据，留出一次事件循环。此期间发生的新复制不属于本次事务。
      await waitForPasteboard();
      if (pasteboard.changeCount() !== copied || native.frontmostPid() !== pid) return empty();
      try {
        const filePaths = localFilePaths(pasteboard.fileUrls());
        const text = filePaths.length ? "" : clipboard.readText();
        const html = filePaths.length ? "" : clipboard.readHtml();
        const imagePng = filePaths.length || text.trim() ? null : clipboard.readImagePng();
        if (pasteboard.changeCount() !== copied) return empty();
        return {
          filePaths, text, html, imagePng, clipboardChanged: true, elapsedMs: Date.now() - start
        };
      } finally {
        if (pasteboard.changeCount() === copied) pasteboard.write(original, copied);
      }
    }
  };
}
