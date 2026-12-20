import { desktopCapturer, screen } from "electron";
import { performance } from "node:perf_hooks";
import type { EnvironmentImageEncoder } from "./environmentImageEncoder";
import type { ActiveWindowTitleProvider } from "./windowsActiveWindow";
import { bitmapPixelSize, fitWithinLongEdge, MAX_SCREENSHOT_EDGE_PX } from "./environmentImageGeometry";

export { fitWithinLongEdge } from "./environmentImageGeometry";

export type CapturedEnvironmentSnapshot = {
  capturedAt: string;
  activeWindowTitle: string | null;
  screenshotBytes: Buffer | null;
  captureError: string | null;
  timingsMs: Record<string, number>;
};

type ScreenPort = {
  getCursorScreenPoint(): { x: number; y: number };
  getDisplayNearestPoint(point: { x: number; y: number }): {
    id: number;
    scaleFactor?: number;
    bounds: { width: number; height: number };
  };
  getAllDisplays?(): Array<{ id: number }>;
};

type DesktopCapturerPort = {
  getSources(options: {
    types: Array<"screen">;
    thumbnailSize: { width: number; height: number };
  }): Promise<Array<{
    display_id: string;
    thumbnail: {
      isEmpty(): boolean;
      getSize(): { width: number; height: number };
      toBitmap(): Buffer;
    };
  }>>;
};

type ContextCaptureOptions = {
  activeWindow: ActiveWindowTitleProvider;
  imageEncoder: EnvironmentImageEncoder;
  screen?: ScreenPort;
  desktopCapturer?: DesktopCapturerPort;
  canCaptureScreen?(): boolean;
  now?: () => Date;
  clock?: () => number;
};

export type EnvironmentCaptureService = {
  captureSnapshot(): Promise<CapturedEnvironmentSnapshot>;
};

/**
 * 创建不落盘的完整屏幕现场采集器。
 *
 * Args:
 *   options: 活动窗口、图片编码、Electron 屏幕能力与时间源。
 *
 * Returns:
 *   只在内存中返回标题和 PNG 字节的单次采集服务。
 */
export function createEnvironmentCaptureService(options: ContextCaptureOptions): EnvironmentCaptureService {
  const screenPort = options.screen ?? screen;
  const desktopCapturerPort = options.desktopCapturer ?? desktopCapturer;
  const now = options.now ?? (() => new Date());
  const clock = options.clock ?? (() => performance.now());

  return {
    async captureSnapshot(): Promise<CapturedEnvironmentSnapshot> {
      const totalStartedAt = clock();
      const timingsMs: Record<string, number> = {};
      if (options.canCaptureScreen && !options.canCaptureScreen()) {
        return {
          capturedAt: now().toISOString(),
          activeWindowTitle: null,
          screenshotBytes: null,
          captureError: "screen_capture:screen_permission_required",
          timingsMs: { total: clock() - totalStartedAt }
        };
      }
      const titleStartedAt = clock();
      let activeWindowTitle: string | null = null;
      const errors: string[] = [];
      try {
        activeWindowTitle = options.activeWindow.readTitle();
      } catch (error) {
        errors.push(`active_window_title:${errorText(error)}`);
      }
      timingsMs.activeWindowTitle = clock() - titleStartedAt;

      const capturedAt = now().toISOString();
      let screenshotBytes: Buffer | null = null;
      try {
        const cursorPoint = screenPort.getCursorScreenPoint();
        const display = screenPort.getDisplayNearestPoint(cursorPoint);
        // Electron 以逻辑点给出工作区，desktopCapturer 的目标尺寸则以像素计。
        const scale = display.scaleFactor ?? 1;
        const thumbnailSize = fitWithinLongEdge({
          width: Math.round(display.bounds.width * scale),
          height: Math.round(display.bounds.height * scale)
        }, MAX_SCREENSHOT_EDGE_PX);
        const captureStartedAt = clock();
        const sources = await desktopCapturerPort.getSources({ types: ["screen"], thumbnailSize });
        timingsMs.screenCapture = clock() - captureStartedAt;
        // 热插拔时目标源可能消失。只有单屏且唯一源没有 ID 时才允许按顺序回退。
        const source = sources.find(candidate => candidate.display_id === String(display.id))
          ?? (sources.length === 1 && !sources[0].display_id && screenPort.getAllDisplays?.().length === 1
            ? sources[0] : undefined);
        if (!source) throw new Error("screen_source_missing");
        if (source.thumbnail.isEmpty()) {
          throw new Error("screen_source_empty");
        }
        const bitmapStartedAt = clock();
        const bitmap = source.thumbnail.toBitmap();
        const size = bitmapPixelSize(source.thumbnail.getSize(), bitmap.byteLength);
        timingsMs.bitmapRead = clock() - bitmapStartedAt;
        const encodeStartedAt = clock();
        screenshotBytes = await options.imageEncoder.encode({ bitmap, width: size.width, height: size.height });
        timingsMs.imageEncode = clock() - encodeStartedAt;
      } catch (error) {
        errors.push(`screen_capture:${errorText(error)}`);
      }
      timingsMs.total = clock() - totalStartedAt;

      return {
        capturedAt,
        activeWindowTitle,
        screenshotBytes,
        captureError: errors.length > 0 ? errors.join(";") : null,
        timingsMs
      };
    }
  };
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
