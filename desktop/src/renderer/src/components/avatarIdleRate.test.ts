// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { watchIdleAvatarRate } from "./avatarIdleRate";

describe("桌宠待机绘制", () => {
  let stop: (() => void) | undefined;
  const frames = new Map<number, FrameRequestCallback>();
  let id = 0;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(performance, "now").mockImplementation(() => Date.now());
    vi.spyOn(navigator, "platform", "get").mockReturnValue("MacIntel");
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
      frames.set(++id, cb);
      return id;
    });
    vi.stubGlobal("cancelAnimationFrame", (key: number) => frames.delete(key));
  });

  afterEach(() => {
    stop?.();
    stop = undefined;
    expect(frames.size).toBe(0);
    expect(vi.getTimerCount()).toBe(0);
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  function refresh(hz = 120, count = 20) {
    for (let i = 0; i < count; i++) {
      const waiting = [...frames.values()];
      frames.clear();
      for (const callback of waiting) callback(8000 + i * 1000 / hz);
    }
  }

  it("空闲满八秒且确实以 120 Hz 刷新时才降低频率，恢复交互时立即撤销", () => {
    const ticker = { started: true, minFPS: 10, maxFPS: 0 };
    stop = watchIdleAvatarRate(ticker);
    vi.advanceTimersByTime(7999);
    expect(frames.size).toBe(0);
    expect(ticker.maxFPS).toBe(0);
    vi.advanceTimersByTime(1);
    refresh();
    expect(ticker.maxFPS).toBeCloseTo(1000 / 16);
    expect(vi.getTimerCount()).toBe(0);
    stop();
    stop = undefined;
    expect(ticker.maxFPS).toBe(0);
    window.dispatchEvent(new Event("pointermove"));
  });

  it.each(["pointerdown", "pointermove", "keydown", "resize"])("%s 恢复高刷，连续输入只留一个定时器", event => {
    const ticker = { started: true, minFPS: 10, maxFPS: 0 };
    stop = watchIdleAvatarRate(ticker);
    vi.advanceTimersByTime(8000);
    refresh();
    expect(ticker.maxFPS).toBeGreaterThan(0);
    // Pixi 的 getter 会返回四舍五入后的整数。
    ticker.maxFPS = Math.round(ticker.maxFPS);
    window.dispatchEvent(new Event(event));
    expect(ticker.maxFPS).toBe(0);
    vi.advanceTimersByTime(7000);
    for (let n = 0; n < 150; n++) window.dispatchEvent(new Event(event));
    expect(vi.getTimerCount()).toBe(1);
    vi.advanceTimersByTime(7000);
    expect(frames.size).toBe(0);
    vi.advanceTimersByTime(1000);
    refresh(120, 4);
    expect(frames.size).toBe(1);
    window.dispatchEvent(new Event(event));
    expect(frames.size).toBe(0);
    expect(ticker.maxFPS).toBe(0);
  });

  it.each([60, 90, 144])("保留 %i Hz 的原生节奏", hz => {
    const ticker = { started: true, minFPS: 10, maxFPS: 0 };
    stop = watchIdleAvatarRate(ticker);
    vi.advanceTimersByTime(9000);
    refresh(hz);
    expect(ticker.maxFPS).toBe(0);
    expect(frames.size).toBe(0);
  });

  it("不重新启动隐藏的舞台，不覆盖原有限制", () => {
    const ticker = { started: false, minFPS: 10, maxFPS: 0 };
    stop = watchIdleAvatarRate(ticker);
    vi.advanceTimersByTime(8000);
    refresh();
    expect(ticker).toEqual({ started: false, minFPS: 10, maxFPS: 0 });
    stop();
    ticker.started = true;
    ticker.maxFPS = 80;
    stop = watchIdleAvatarRate(ticker);
    vi.advanceTimersByTime(8000);
    refresh();
    stop();
    expect(ticker.maxFPS).toBe(80);
  });

  it("不接管其他平台的绘制", () => {
    vi.spyOn(navigator, "platform", "get").mockReturnValue("Win32");
    stop = watchIdleAvatarRate({ started: true, minFPS: 10, maxFPS: 0 });
    expect(vi.getTimerCount()).toBe(0);
  });
});
