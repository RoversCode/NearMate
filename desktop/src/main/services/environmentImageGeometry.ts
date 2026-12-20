// 与 Backend 的 MAX_ENVIRONMENT_SCREENSHOT_EDGE 约束保持一致。
export const MAX_SCREENSHOT_EDGE_PX = 1600;

/** 部分 Retina 缩略图只有 @2x 表示。以实际 BGRA 字节数校验尺寸，防止截去右侧或下半屏。 */
export function bitmapPixelSize(size: { width: number; height: number }, bytes: number) {
  const scale = Math.sqrt(bytes / (4 * size.width * size.height));
  const width = Math.round(size.width * scale);
  const height = Math.round(size.height * scale);
  if (!bytes || width * height * 4 !== bytes) throw new Error("screen_bitmap_size_mismatch");
  return { width, height };
}

/**
 * 计算覆盖完整画面且最长边不超过限制的等比尺寸。
 *
 * Args:
 *   bounds: 当前显示器宽高。
 *   maxEdge: 输出最长边上限。
 *
 * Returns:
 *   不裁剪的目标缩略图尺寸。
 */
export function fitWithinLongEdge(
  bounds: { width: number; height: number },
  maxEdge: number
): { width: number; height: number } {
  const longestEdge = Math.max(bounds.width, bounds.height);
  if (longestEdge <= maxEdge) {
    return { width: bounds.width, height: bounds.height };
  }
  const scale = maxEdge / longestEdge;
  return {
    width: Math.max(1, Math.round(bounds.width * scale)),
    height: Math.max(1, Math.round(bounds.height * scale))
  };
}
