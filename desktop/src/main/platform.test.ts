import { beforeEach, describe, expect, it, vi } from "vitest";

describe("platform bridge", () => {
  beforeEach(() => {
    vi.resetModules();
    vi.restoreAllMocks();
  });

  it("托盘图标使用仓库 assets/icon.png 并缩放到托盘友好尺寸", async () => {
    const resize = vi.fn(() => "resized-icon");
    let observedIconPath = "";
    const createFromPath = vi.fn((iconPath: string) => {
      observedIconPath = iconPath;
      return { resize, isEmpty: () => false };
    });
    const trayInstance = {
      setToolTip: vi.fn(),
      setTitle: vi.fn(),
      setContextMenu: vi.fn(),
      on: vi.fn()
    };
    vi.doMock("electron", () => ({
      app: {
        quit: vi.fn()
      },
      BrowserWindow: vi.fn(),
      Menu: {
        buildFromTemplate: vi.fn(template => template)
      },
      Tray: vi.fn(() => trayInstance),
      nativeImage: {
        createFromPath
      }
    }));

    const { createPlatformBridge } = await import("./platform");
    const bridge = createPlatformBridge({ appResourceRoot: "C:/NearMate-fixtures/assets" });

    bridge.attachTray({
      toggleAvatarVisibility: vi.fn(),
      openConsole: vi.fn()
    });

    expect(observedIconPath.replaceAll("\\", "/")).toBe(
      "C:/NearMate-fixtures/assets/icon.png"
    );
    expect(resize).toHaveBeenCalledWith({
      width: 16,
      height: 16
    });
    expect(trayInstance.setToolTip).toHaveBeenCalledWith("NearMate");
  });

  it("托盘菜单把显示收起和打开 Console 交给上层动作", async () => {
    let contextMenuTemplate: Array<{ label: string; click?: () => void }> = [];
    const toggleAvatarVisibility = vi.fn();
    const openConsole = vi.fn();
    const trayInstance = {
      setToolTip: vi.fn(),
      setTitle: vi.fn(),
      setContextMenu: vi.fn(),
      on: vi.fn()
    };

    vi.doMock("electron", () => ({
      app: {
        quit: vi.fn()
      },
      BrowserWindow: vi.fn(),
      Menu: {
        buildFromTemplate: vi.fn(template => {
          contextMenuTemplate = template as Array<{ label: string; click?: () => void }>;
          return template;
        })
      },
      Tray: vi.fn(() => trayInstance),
      nativeImage: {
        createFromPath: vi.fn(() => ({
          resize: vi.fn(() => "resized-icon"),
          isEmpty: () => false
        }))
      }
    }));

    const { createPlatformBridge } = await import("./platform");
    const bridge = createPlatformBridge({ appResourceRoot: "C:/NearMate-fixtures/assets" });

    const toggleChat = vi.fn();
    const resetAvatarLayout = vi.fn();
    const requestQuit = vi.fn();
    const tray = bridge.attachTray({
      toggleAvatarVisibility,
      toggleChat,
      resetAvatarLayout,
      openConsole,
      requestQuit,
      state: {
        avatarSummonMode: "passive_visible",
        chatExpanded: false,
        bootstrapReady: true,
        avatarVisibilityShortcut: "Alt+Shift+V",
        activeActivityCount: 1,
        ringingReminderCount: 0
      }
    });
    expect(tray).toBeTruthy();
    expect(trayInstance.setToolTip).toHaveBeenCalledWith("NearMate · 1 项后台工作进行中");
    contextMenuTemplate.find(item => item.label === "置顶虚拟形象（Alt+Shift+V）")?.click?.();
    contextMenuTemplate.find(item => item.label === "打开聊天")?.click?.();
    contextMenuTemplate.find(item => item.label === "复位虚拟形象位置")?.click?.();
    contextMenuTemplate.find(item => item.label === "打开控制台")?.click?.();
    contextMenuTemplate.find(item => item.label === "退出 NearMate")?.click?.();

    expect(toggleAvatarVisibility).toHaveBeenCalledOnce();
    expect(toggleChat).toHaveBeenCalledOnce();
    expect(resetAvatarLayout).toHaveBeenCalledOnce();
    expect(openConsole).toHaveBeenCalledOnce();
    expect(requestQuit).toHaveBeenCalledOnce();
    expect(trayInstance.on).toHaveBeenCalledWith("click", expect.any(Function));

    // 动态更新托盘状态：未完成初始化时不展示聊天菜单，且已置顶时切换为“隐藏虚拟形象”并暴露“取消置顶虚拟形象”。
    const unpinAvatar = vi.fn();
    bridge.updateTray?.(tray!, {
      toggleAvatarVisibility,
      unpinAvatar,
      toggleChat,
      openConsole,
      state: {
        avatarSummonMode: "summoned_topmost",
        chatExpanded: false,
        bootstrapReady: false,
        avatarVisibilityShortcut: null,
        activeActivityCount: 0,
        ringingReminderCount: 0
      }
    });
    expect(contextMenuTemplate.some(item => item.label === "隐藏虚拟形象")).toBe(true);
    contextMenuTemplate.find(item => item.label === "取消置顶虚拟形象")?.click?.();
    expect(unpinAvatar).toHaveBeenCalledOnce();
    expect(contextMenuTemplate.some(item => item.label === "打开聊天")).toBe(false);
    expect(trayInstance.setToolTip).toHaveBeenLastCalledWith("NearMate · 等待初始化");
  });
});
