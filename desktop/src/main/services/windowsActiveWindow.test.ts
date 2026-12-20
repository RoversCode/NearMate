import { beforeEach, describe, expect, it, vi } from "vitest";
import { createActiveWindowTitleProvider } from "./windowsActiveWindow";

const koffiMock = vi.hoisted(() => {
  const getForegroundWindow = vi.fn(() => ({ handle: true }));
  const getWindowText = vi.fn((_window: unknown, buffer: Buffer) => {
    buffer.write("Code", "utf16le");
    return 4;
  });
  const func = vi
    .fn()
    .mockReturnValueOnce(getForegroundWindow)
    .mockReturnValueOnce(getWindowText);
  return {
    load: vi.fn(() => ({ func })),
    func,
    getForegroundWindow,
    getWindowText
  };
});

describe("createActiveWindowTitleProvider", () => {
  beforeEach(() => {
    koffiMock.load.mockClear();
    koffiMock.getForegroundWindow.mockClear();
    koffiMock.getWindowText.mockClear();
  });

  it("首次读取时才加载 Win32 API 并复用函数声明", () => {
    const provider = createActiveWindowTitleProvider("win32", () => ({ load: koffiMock.load as never }));

    expect(koffiMock.load).not.toHaveBeenCalled();
    expect(provider.readTitle()).toBe("Code");
    expect(provider.readTitle()).toBe("Code");
    expect(koffiMock.load).toHaveBeenCalledOnce();
    expect(koffiMock.getWindowText).toHaveBeenCalledTimes(2);
  });

  it("非 Windows 平台不加载原生库", () => {
    const provider = createActiveWindowTitleProvider("linux", () => ({ load: koffiMock.load as never }));

    expect(provider.readTitle()).toBeNull();
    expect(koffiMock.load).not.toHaveBeenCalled();
  });

  it("macOS 复用延迟加载的原生活动窗口接口，不访问 user32", () => {
    const native = vi.fn(() => ({ readTitle: () => "设计稿 – 示例" }));
    const provider = createActiveWindowTitleProvider("darwin", () => ({ load: koffiMock.load as never }), native);
    expect(native).not.toHaveBeenCalled();
    expect(provider.readTitle()).toBe("设计稿 – 示例");
    expect(provider.readTitle()).toBe("设计稿 – 示例");
    expect(native).toHaveBeenCalledOnce();
    expect(koffiMock.load).not.toHaveBeenCalled();
  });
});
