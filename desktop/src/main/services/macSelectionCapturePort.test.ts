import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMacSelectionCapturePort } from "./macSelectionCapturePort";

function fixture() {
  const original = [[
    { type: "public.utf8-plain-text", data: Buffer.from("原文") },
    { type: "public.rtf", data: Buffer.from([0, 1, 255]) }
  ]];
  let version = 7;
  const pasteboard = {
    changeCount: () => version,
    snapshot: vi.fn(() => original),
    write: vi.fn(),
    fileUrls: vi.fn((): string[] => [])
  };
  const native = {
    pasteboard,
    frontmostPid: vi.fn(() => 101),
    modifiersDown: vi.fn(() => false),
    postCopy: vi.fn((_pid: number) => { version++; })
  };
  const clipboard = {
    readText: vi.fn(() => "示例"),
    readHtml: vi.fn(() => "<b>示例</b>"),
    readImagePng: vi.fn(() => null)
  };
  const isTrusted = vi.fn(() => true);
  const port = createMacSelectionCapturePort({ isTrusted, native: () => native });
  return { original, native, clipboard, pasteboard, isTrusted, port, change: () => { version++; } };
}

describe("macOS 选区事务", () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  it("权限不足时不访问系统剪贴板", async () => {
    const { native, isTrusted, port, clipboard } = fixture();
    isTrusted.mockReturnValue(false);
    await expect(port.captureClipboardContent(clipboard)).rejects.toThrow("accessibility");
    expect(native.pasteboard.snapshot).not.toHaveBeenCalled();
    expect(native.postCopy).not.toHaveBeenCalled();
  });

  it("等快捷键释放后向原进程复制，恢复全部二进制格式", async () => {
    const { native, port, pasteboard, original, clipboard } = fixture();
    native.modifiersDown.mockReturnValueOnce(true);
    const capture = port.captureClipboardContent(clipboard);
    expect(native.postCopy).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(100);
    expect(native.postCopy).toHaveBeenCalledWith(101);
    await expect(capture).resolves.toMatchObject({ text: "示例", html: "<b>示例</b>", clipboardChanged: true });
    expect(pasteboard.write).toHaveBeenCalledWith(original, 8);
  });

  it("Finder 的每个本地 URL 独立解码，不解析远程 URL 或普通文本路径", async () => {
    const { port, pasteboard, clipboard } = fixture();
    pasteboard.fileUrls.mockReturnValue([
      "file:///tmp/%E6%96%87%20A.txt", "file:///tmp/%23%E5%9B%BE", "https://example.com",
      "file://other-host/shared/x", "not-a-url", "file:///tmp/%00"
    ]);
    const capture = port.captureClipboardContent(clipboard);
    await vi.advanceTimersByTimeAsync(100);
    await expect(capture).resolves.toMatchObject({ filePaths: ["/tmp/文 A.txt", "/tmp/#图"] });
    expect(clipboard.readText).not.toHaveBeenCalled();
    expect(clipboard.readImagePng).not.toHaveBeenCalled();
  });

  it("复制超时时既不读取原内容作为材料，也不重写剪贴板", async () => {
    const { native, port, pasteboard, clipboard } = fixture();
    native.postCopy.mockImplementation(() => undefined);
    const capture = port.captureClipboardContent(clipboard);
    await vi.advanceTimersByTimeAsync(1600);
    await expect(capture).resolves.toMatchObject({
      text: "", html: "", filePaths: [], imagePng: null, clipboardChanged: false
    });
    expect(clipboard.readText).not.toHaveBeenCalled();
    expect(pasteboard.write).not.toHaveBeenCalled();
  });

  it("等待期间前台进程切换会中止复制", async () => {
    const { native, port, clipboard } = fixture();
    native.modifiersDown.mockReturnValueOnce(true);
    native.frontmostPid.mockReturnValueOnce(502);
    const capture = port.captureClipboardContent(clipboard);
    await vi.advanceTimersByTimeAsync(100);
    await expect(capture).resolves.toMatchObject({ clipboardChanged: false });
    expect(native.postCopy).not.toHaveBeenCalled();
  });

  it("读取失败也恢复原件，但不覆盖读到一半用户又复制的新内容", async () => {
    const { port, pasteboard, clipboard, change } = fixture();
    clipboard.readText.mockImplementationOnce(() => { throw new Error("read failed"); });
    const failure = expect(port.captureClipboardContent(clipboard)).rejects.toThrow("read failed");
    await vi.advanceTimersByTimeAsync(100);
    await failure;
    expect(pasteboard.write).toHaveBeenCalledOnce();
    clipboard.readText.mockImplementationOnce(() => { change(); return "来自并发复制"; });
    const capture = port.captureClipboardContent(clipboard);
    await vi.advanceTimersByTimeAsync(100);
    await expect(capture).resolves.toMatchObject({ clipboardChanged: false, text: "" });
    expect(pasteboard.write).toHaveBeenCalledOnce();
  });
});
