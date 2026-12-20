import type { PixiAvatarStageApp } from "./avatarStageTypes";

/**
 * 隐藏或被完整遮挡时停止这个舞台自己的 ticker。保留模型、表情、口型订阅和 WebGL
 * 上下文，重新可见时沿用原绑定。仅在显示比例变化时重设像素尺寸，拖拽热区仍使用逻辑坐标。
 */
export function watchAvatarStageDisplay(app: PixiAvatarStageApp, initialResolution: number): () => void {
  let paused = false;
  let shellVisible = true;
  let resolution = initialResolution;
  let media: MediaQueryList | undefined;

  function watchResolution(): void {
    media?.removeEventListener("change", syncResolution);
    media = window.matchMedia?.(`(resolution: ${resolution}dppx)`);
    media?.addEventListener("change", syncResolution);
  }

  function syncResolution(): void {
    const next = window.devicePixelRatio;
    if (paused || resolution === next) return;
    resolution = next;
    app.renderer.resize(app.screen.width, app.screen.height, next);
    watchResolution();
  }

  function syncVisibility(): void {
    const shouldPause = !shellVisible || document.hidden;
    if (paused === shouldPause) return;
    paused = shouldPause;
    if (paused) {
      app.stop();
    } else {
      syncResolution();
      app.start();
    }
  }

  watchResolution();
  const unsubscribe = window.companionAvatar?.onStageVisibilityChanged?.(visible => {
    shellVisible = visible;
    syncVisibility();
  });
  document.addEventListener("visibilitychange", syncVisibility);
  syncVisibility();
  syncResolution();
  return () => {
    unsubscribe?.();
    media?.removeEventListener("change", syncResolution);
    document.removeEventListener("visibilitychange", syncVisibility);
  };
}
