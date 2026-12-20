import { randomUUID } from "node:crypto";
import { describe, expect, it } from "vitest";
import { createMacDesktopNative } from "./macDesktopNative";

describe.skipIf(process.platform !== "darwin")("AppKit 私有粘贴板", () => {
  it("真实多项 Finder URL 和多格式二进制原样往返，完全不读写系统通用剪贴板", () => {
    const native = createMacDesktopNative("NearMate-Test-" + randomUUID());
    const board = native.pasteboard;
    try {
      const urls = ["file:///tmp/%E6%96%87%20A.txt", "file:///tmp/%23example"];
      const files = urls.map(url => [
        { type: "public.file-url", data: Buffer.from(url) },
        { type: "com.nearmate.fixture", data: Buffer.from([0, 255, 10]) }
      ]);
      board.write(files);
      const count = board.changeCount();
      const original = board.snapshot();
      expect(original).toEqual(files);
      expect(board.fileUrls()).toEqual(urls);

      const richText = [[
        { type: "public.utf8-plain-text", data: Buffer.from("测试材料") },
        { type: "public.html", data: Buffer.from("<b>测试材料</b>") },
        { type: "com.nearmate.empty", data: Buffer.alloc(0) }
      ]];
      board.write(richText);
      expect(board.changeCount()).toBeGreaterThan(count);
      expect(board.snapshot()).toEqual(richText);
      expect(board.fileUrls()).toEqual([]);
      // 在准备原有多格式数据期间另一个应用已复制，过期的恢复不能覆盖新内容。
      board.write(original, count);
      expect(board.snapshot()).toEqual(richText);
      board.write(original);
      expect(board.snapshot()).toEqual(files);
      board.write([]);
      expect(board.snapshot()).toEqual([]);
    } finally {
      native.close();
    }
  });
});
