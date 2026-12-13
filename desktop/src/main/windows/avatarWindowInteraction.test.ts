import { describe, expect, it, vi } from "vitest";
import { getAvatarPresentationProfile } from "../../shared/avatarPresentationProfile";
import { createAvatarWindowInteractionController } from "./avatarWindowInteraction";

type FakeBounds = {
  x: number;
  y: number;
  width: number;
  height: number;
};

/**
 * createFakeAvatarWindow 构造 avatar 交互控制器需要的最小窗口能力。
 * 业务意图是让测试直接观察窗口几何读写，而不启动真实 Electron 窗口。
 */
function createFakeAvatarWindow(initialBounds: FakeBounds) {
  let bounds = { ...initialBounds };

  return {
    isDestroyed: vi.fn(() => false),
    webContents: {
      isDestroyed: vi.fn(() => false),
      send: vi.fn()
    },
    show: vi.fn(),
    getBounds: vi.fn(() => ({ ...bounds })),
    setBounds: vi.fn((nextBounds: FakeBounds) => {
      bounds = { ...nextBounds };
    })
  };
}

describe("createAvatarWindowInteractionController", () => {
  it("应用人物展示档案时优先恢复该 modelId 保存过的窗口几何", () => {
    const layoutStore = {
      read: vi.fn(() => ({ x: 320, y: 180, width: 520, height: 620 })),
      save: vi.fn(),
      reset: vi.fn()
    };
    const controller = createAvatarWindowInteractionController(
      {
        getDisplayMatching: vi.fn(() => ({
          workArea: { x: 0, y: 0, width: 1440, height: 860 }
        }))
      } as never,
      layoutStore
    );
    const avatarWindow = createFakeAvatarWindow({ x: 120, y: 140, width: 420, height: 520 });

    controller.applyPresentationProfile(avatarWindow as never, { modelId: "Hiyori" });

    expect(layoutStore.read).toHaveBeenCalledWith("Hiyori", {
      x: 0,
      y: 0,
      width: 1440,
      height: 860
    });
    expect(avatarWindow.setBounds).toHaveBeenCalledWith({
      x: 320,
      y: 180,
      width: 520,
      height: 620
    });
  });

  it("拖拽结束时把当前人物窗口几何写入布局仓储", () => {
    const layoutStore = {
      read: vi.fn(() => null),
      save: vi.fn(),
      reset: vi.fn()
    };
    const controller = createAvatarWindowInteractionController(
      {
        getDisplayMatching: vi.fn(() => ({
          workArea: { x: 0, y: 0, width: 1440, height: 860 }
        }))
      } as never,
      layoutStore
    );
    const avatarWindow = createFakeAvatarWindow({ x: 120, y: 140, width: 420, height: 520 });

    controller.applyPresentationProfile(avatarWindow as never, { modelId: "Haru" });
    controller.startDrag(avatarWindow as never, { screenX: 200, screenY: 220 });
    controller.moveDrag(avatarWindow as never, { screenX: 250, screenY: 260 });
    controller.endDrag(avatarWindow as never);

    expect(layoutStore.save).toHaveBeenCalledWith("Haru", {
      x: 170,
      y: 180,
      width: 420,
      height: 520
    });
  });

  it("重置当前人物布局时清除记录并放回工作区右下安全位，且支持撤销恢复原布局", () => {
    const savedBounds = { x: 320, y: 180, width: 520, height: 620 };
    const layoutStore = {
      read: vi.fn(() => savedBounds),
      readRaw: vi.fn(() => savedBounds),
      has: vi.fn(() => true),
      save: vi.fn(),
      reset: vi.fn()
    };
    const controller = createAvatarWindowInteractionController(
      {
        getDisplayMatching: vi.fn(() => ({
          workArea: { x: 0, y: 0, width: 1440, height: 860 }
        }))
      } as never,
      layoutStore
    );
    const avatarWindow = createFakeAvatarWindow({ x: 120, y: 140, width: 420, height: 520 });
    const hiyoriProfile = getAvatarPresentationProfile("Hiyori");

    controller.applyPresentationProfile(avatarWindow as never, { modelId: "Hiyori" });
    avatarWindow.setBounds.mockClear();
    controller.resetCurrentModelLayout(avatarWindow as never);

    expect(layoutStore.reset).toHaveBeenCalledWith("Hiyori");
    expect(avatarWindow.setBounds).toHaveBeenCalledWith({
      x: 1440 - hiyoriProfile.windowWidth - 24,
      y: 860 - hiyoriProfile.windowHeight - 24,
      width: hiyoriProfile.windowWidth,
      height: hiyoriProfile.windowHeight
    });
    expect(controller.getCurrentModelLayoutState?.().canUndoReset).toBe(true);

    avatarWindow.setBounds.mockClear();
    expect(controller.undoResetCurrentModelLayout?.(avatarWindow as never)).toBe(true);
    expect(avatarWindow.setBounds).toHaveBeenCalledWith(savedBounds);
    expect(layoutStore.save).toHaveBeenCalledWith("Hiyori", savedBounds);
    expect(controller.getCurrentModelLayoutState?.().canUndoReset).toBe(false);
  });

  it("贴近工作区右下边缘向右/下放大时受屏幕边界封顶，不把缩放手柄推出屏幕", () => {
    const controller = createAvatarWindowInteractionController({
      getDisplayMatching: vi.fn(() => ({
        workArea: { x: 0, y: 0, width: 1440, height: 860 }
      }))
    } as never);
    const avatarWindow = createFakeAvatarWindow({ x: 960, y: 360, width: 420, height: 420 });
    controller.applyPresentationProfile(avatarWindow as never, { modelId: "DeepSeekChibi" });
    avatarWindow.setBounds({ x: 936, y: 356, width: 480, height: 480 });

    controller.startResize(avatarWindow as never, {
      direction: "se",
      screenX: 1416,
      screenY: 836
    });
    controller.moveResize(avatarWindow as never, {
      screenX: 1900,
      screenY: 1300
    });

    const resized = avatarWindow.getBounds();
    expect(resized.x + resized.width).toBeLessThanOrEqual(1440);
    expect(resized.y + resized.height).toBeLessThanOrEqual(860);
  });

  it("拔出高分屏回落小屏时按比例缩回工作区上限，但不覆写原持久化布局记录；未手调布局复位后再撤销不误写自定义记录", () => {
    let currentWorkArea = { x: 0, y: 0, width: 3840, height: 2100 };
    const layoutStore = {
      read: vi.fn(() => null),
      readRaw: vi.fn(() => null),
      has: vi.fn(() => false),
      save: vi.fn(),
      reset: vi.fn()
    };
    const controller = createAvatarWindowInteractionController(
      {
        getDisplayMatching: vi.fn(() => ({ workArea: currentWorkArea }))
      } as never,
      layoutStore
    );
    const avatarWindow = createFakeAvatarWindow({ x: 2400, y: 800, width: 1100, height: 1100 });
    controller.applyPresentationProfile(avatarWindow as never, { modelId: "DeepSeekChibi" });

    // 未曾手调布局时执行复位再撤销，不应调用 layoutStore.save 把默认位落盘为自定义布局。
    controller.resetCurrentModelLayout(avatarWindow as never);
    layoutStore.save.mockClear();
    layoutStore.reset.mockClear();
    expect(controller.undoResetCurrentModelLayout?.(avatarWindow as never)).toBe(true);
    expect(layoutStore.save).not.toHaveBeenCalled();
    expect(layoutStore.reset).toHaveBeenCalledWith("DeepSeekChibi");

    // 模拟在 4K 屏拉大到 1100x1100 后拔掉外接屏回落到 1280x680 小屏。
    avatarWindow.setBounds({ x: 2400, y: 800, width: 1100, height: 1100 });
    layoutStore.save.mockClear();
    currentWorkArea = { x: 0, y: 0, width: 1280, height: 680 };
    controller.reclampToCurrentDisplay?.(avatarWindow as never);

    const reclamped = avatarWindow.getBounds();
    expect(reclamped.height).toBeLessThanOrEqual(Math.round(680 * 0.9));
    expect(reclamped.width).toBeLessThanOrEqual(Math.round(1280 * 0.9));
    expect(reclamped.x + reclamped.width).toBeLessThanOrEqual(1280);
    expect(reclamped.y + reclamped.height).toBeLessThanOrEqual(680);
    expect(layoutStore.save).not.toHaveBeenCalled();
  });
});
