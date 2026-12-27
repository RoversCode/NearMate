import type { Ticker } from "pixi.js";

const GRACE_MS = 8000;
// Pixi 比较的是截断到整数毫秒的帧间隔。16.67 ms 会使正常的第二帧也被跳过。
const IDLE_RATE = 1000 / 16;
const ACTIVITY = ["pointermove", "pointerdown", "keydown", "resize"];

/** 只在默认桌宠待机期间订阅。只改本舞台的绘制上限，完全不接管启停或音频时钟。 */
export function watchIdleAvatarRate(ticker: Pick<Ticker, "maxFPS" | "minFPS" | "started">): () => void {
  if (!navigator.platform?.startsWith("Mac") || ticker.maxFPS !== 0 || ticker.minFPS > IDLE_RATE) {
    return () => {};
  }
  let timer: number | undefined;
  let probe: number | undefined;
  let lastActivity = 0;
  let limited = false;

  function restore(): void {
    if (probe !== undefined) window.cancelAnimationFrame(probe);
    probe = undefined;
    if (limited && Math.round(ticker.maxFPS) === Math.round(IDLE_RATE)) ticker.maxFPS = 0;
    limited = false;
  }

  function checkIdle(): void {
    timer = undefined;
    const remaining = GRACE_MS - (performance.now() - lastActivity);
    if (remaining > 0) {
      timer = window.setTimeout(checkIdle, Math.ceil(remaining));
      return;
    }
    // 只采一小段刷新节奏。普通屏和其他刷新率保留原状，避免改变动画步长。
    let first = 0;
    let count = 0;
    function sample(now: number): void {
      probe = undefined;
      if (!ticker.started || ticker.maxFPS !== 0 || ticker.minFPS > IDLE_RATE) return;
      if (count === 0) first = now;
      if (count++ < 12) {
        probe = window.requestAnimationFrame(sample);
      } else if (now - first >= 94 && now - first <= 110) {
        ticker.maxFPS = IDLE_RATE;
        limited = true;
      }
    }
    if (ticker.started) probe = window.requestAnimationFrame(sample);
  }

  function activity(): void {
    lastActivity = performance.now();
    if (timer !== undefined) return;
    restore();
    timer = window.setTimeout(checkIdle, GRACE_MS);
  }

  for (const name of ACTIVITY) window.addEventListener(name, activity, true);
  activity();
  return () => {
    for (const name of ACTIVITY) window.removeEventListener(name, activity, true);
    window.clearTimeout(timer);
    restore();
  };
}
