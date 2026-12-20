import { describe, expect, it, vi } from "vitest";
import { createEnvironmentCaptureService, fitWithinLongEdge } from "./contextCapture";

describe("createEnvironmentCaptureService", () => {
  it("拒绝屏幕权限后跳过标题和屏幕枚举，不会上传被遮挡的桌面", async () => {
    const getSources = vi.fn();
    const readTitle = vi.fn();
    const capture = createEnvironmentCaptureService({
      canCaptureScreen: () => false,
      activeWindow: { readTitle },
      imageEncoder: { encode: vi.fn(), stop: vi.fn() },
      desktopCapturer: { getSources }
    });
    expect(await capture.captureSnapshot()).toMatchObject({
      activeWindowTitle: null, screenshotBytes: null, captureError: "screen_capture:screen_permission_required"
    });
    expect(getSources).not.toHaveBeenCalled();
    expect(readTitle).not.toHaveBeenCalled();
  });

  it("按 Retina 像素请求缩略图，正确匹配负坐标副屏并使用返回的真实像素", async () => {
    const encode = vi.fn(async () => Buffer.from("png"));
    const secondBitmap = Buffer.alloc(1600 * 1000 * 4);
    const getSources = vi.fn(async () => [
      { display_id: "1", thumbnail: { isEmpty: () => true, getSize: vi.fn(), toBitmap: vi.fn() } },
      { display_id: "28", thumbnail: {
        isEmpty: () => false, getSize: () => ({ width: 800, height: 500 }),
        toBitmap: () => secondBitmap
      } }
    ]);
    const capture = createEnvironmentCaptureService({
      activeWindow: { readTitle: () => "示例" },
      imageEncoder: { encode, stop: vi.fn() },
      screen: {
        getCursorScreenPoint: () => ({ x: -10, y: 20 }),
        getDisplayNearestPoint: () => ({ id: 28, scaleFactor: 2, bounds: { width: 1280, height: 800 } })
      },
      desktopCapturer: { getSources }
    });
    expect((await capture.captureSnapshot()).captureError).toBeNull();
    expect(getSources).toHaveBeenCalledWith({ types: ["screen"], thumbnailSize: { width: 1600, height: 1000 } });
    expect(encode).toHaveBeenCalledWith(expect.objectContaining({ width: 1600, height: 1000 }));
  });

  it("采集时拔掉目标显示器不会回退到其他屏幕", async () => {
    const encode = vi.fn();
    const capture = createEnvironmentCaptureService({
      activeWindow: { readTitle: () => "示例" },
      imageEncoder: { encode, stop: vi.fn() },
      screen: {
        getCursorScreenPoint: () => ({ x: 30, y: 40 }),
        getDisplayNearestPoint: () => ({ id: 42, bounds: { width: 1920, height: 1080 } })
      },
      desktopCapturer: { getSources: async () => [{
        display_id: "27",
        thumbnail: { isEmpty: () => false, getSize: () => ({ width: 1, height: 1 }), toBitmap: () => Buffer.alloc(4) }
      }] }
    });
    expect(await capture.captureSnapshot()).toMatchObject({
      screenshotBytes: null, captureError: "screen_capture:screen_source_missing"
    });
    expect(encode).not.toHaveBeenCalled();
  });

  it("采集完整显示器并把原始位图交给编码器", async () => {
    const encode = vi.fn(async () => Buffer.from("png"));
    const getSources = vi.fn(async () => [{
      display_id: "1",
      thumbnail: {
        isEmpty: () => false,
        getSize: () => ({ width: 1600, height: 900 }),
        toBitmap: () => Buffer.alloc(1600 * 900 * 4)
      }
    }]);
    const capture = createEnvironmentCaptureService({
      activeWindow: { readTitle: () => "virtual_companion" },
      imageEncoder: { encode, stop: vi.fn() },
      screen: {
        getCursorScreenPoint: () => ({ x: 10, y: 10 }),
        getDisplayNearestPoint: () => ({ id: 1, bounds: { width: 2560, height: 1440 } })
      },
      desktopCapturer: { getSources },
      now: () => new Date("2026-06-26T02:00:00.000Z")
    });

    const snapshot = await capture.captureSnapshot();

    expect(getSources).toHaveBeenCalledWith({
      types: ["screen"],
      thumbnailSize: { width: 1600, height: 900 }
    });
    expect(encode).toHaveBeenCalledOnce();
    expect(snapshot.activeWindowTitle).toBe("virtual_companion");
    expect(snapshot.screenshotBytes).toEqual(Buffer.from("png"));
    expect(snapshot.captureError).toBeNull();
  });

  it("截图失败时保留窗口标题并返回稳定错误", async () => {
    const capture = createEnvironmentCaptureService({
      activeWindow: { readTitle: () => "Code" },
      imageEncoder: { encode: vi.fn(), stop: vi.fn() },
      screen: {
        getCursorScreenPoint: () => ({ x: 0, y: 0 }),
        getDisplayNearestPoint: () => ({ id: 1, bounds: { width: 1920, height: 1080 } })
      },
      desktopCapturer: { getSources: vi.fn(async () => { throw new Error("capture denied"); }) }
    });

    const snapshot = await capture.captureSnapshot();

    expect(snapshot.activeWindowTitle).toBe("Code");
    expect(snapshot.screenshotBytes).toBeNull();
    expect(snapshot.captureError).toContain("capture denied");
  });
});

describe("fitWithinLongEdge", () => {
  it("完整等比缩放而不裁剪", () => {
    expect(fitWithinLongEdge({ width: 2560, height: 1440 }, 1600)).toEqual({ width: 1600, height: 900 });
    expect(fitWithinLongEdge({ width: 1200, height: 800 }, 1600)).toEqual({ width: 1200, height: 800 });
  });
});
