import { BrowserWindow, Notification, screen } from "electron";
import {
  readBackgroundAgentInteractionRequestId,
  readAvatarPetBounds,
  readLive2dModelSwitchRequest,
  readLive2dModelSwitchState
} from "./shellIpcPayloads";
import type { RegisterShellIpcHandlersInput } from "./shellIpcTypes";
import { readPanelView } from "../../shared/shellNavigation";
import type { AuthorizedIpcMain } from "./authorizedIpcMain";

const AVATAR_WINDOW = ["avatar"] as const;
const PANEL_WINDOW = ["panel"] as const;
// 持有尚未关闭或点击的系统通知强引用，防止 Windows 下 V8 GC 提前回收包装对象导致点击回调丢失。
const activePermissionNotifications = new Set<Notification>();

/**
 * registerAvatarIpcHandlers 注册 avatar 窗口相关 IPC。
 *
 * @param ipcMain Electron IPC 主进程对象。
 * @param input IPC 处理器依赖。
 */
export function registerAvatarIpcHandlers(
  ipcMain: AuthorizedIpcMain,
  input: RegisterShellIpcHandlersInput
): void {
  ipcMain.on("avatar:hover-enter", AVATAR_WINDOW, () => {
    input.getRuntime()?.controller.hoverEnter();
  });
  ipcMain.on("avatar:hover-leave", AVATAR_WINDOW, () => {
    input.getRuntime()?.controller.hoverLeave();
  });
  ipcMain.on("avatar:open-panel", AVATAR_WINDOW, (_event, payload: unknown) => {
    const runtime = input.getRuntime();
    const view = readPanelView(payload);

    if (!runtime || view === null) {
      return;
    }

    const record = payload && typeof payload === "object" && !Array.isArray(payload)
      ? (payload as { toggle?: unknown; closeOnly?: unknown })
      : null;
    if (record?.closeOnly === true) {
      runtime.controller.closePanelFromUserRequest();
      return;
    }
    if (record?.toggle === true && runtime.controller.togglePanel) {
      runtime.controller.togglePanel(view);
      return;
    }

    runtime.controller.openPanel(view);
  });
  ipcMain.on("avatar:material-drop-enter", AVATAR_WINDOW, () => {
    input.getRuntime()?.controller.startMaterialDrop();
  });
  ipcMain.on("avatar:material-drop-leave", AVATAR_WINDOW, () => {
    input.getRuntime()?.controller.endMaterialDrop();
  });
  ipcMain.on("avatar:drag-start", AVATAR_WINDOW, (_event, payload: unknown) => {
    const runtime = input.getRuntime();

    if (!runtime || !input.avatarInteraction.startDrag(runtime.avatarWindow, payload)) {
      return;
    }

    runtime.controller.startDrag();
  });
  ipcMain.on("avatar:drag-move", AVATAR_WINDOW, (_event, payload: unknown) => {
    const runtime = input.getRuntime();

    if (!runtime) {
      return;
    }

    input.avatarInteraction.moveDrag(runtime.avatarWindow, payload);
  });
  ipcMain.on("avatar:drag-end", AVATAR_WINDOW, () => {
    const runtime = input.getRuntime();

    if (!runtime) {
      input.avatarInteraction.endDrag();
      return;
    }

    input.avatarInteraction.endDrag(runtime.avatarWindow);
    runtime.controller.endDrag();
    runtime.controller.refreshPanelPlacement();
  });
  ipcMain.on("avatar:resize-start", AVATAR_WINDOW, (_event, payload: unknown) => {
    const runtime = input.getRuntime();

    if (!runtime) {
      return;
    }

    input.avatarInteraction.startResize(runtime.avatarWindow, payload);
  });
  ipcMain.on("avatar:resize-move", AVATAR_WINDOW, (_event, payload: unknown) => {
    const runtime = input.getRuntime();

    if (!runtime) {
      return;
    }

    input.avatarInteraction.moveResize(runtime.avatarWindow, payload);
  });
  ipcMain.on("avatar:resize-end", AVATAR_WINDOW, () => {
    const runtime = input.getRuntime();

    if (!runtime) {
      input.avatarInteraction.endResize();
      return;
    }

    input.avatarInteraction.endResize(runtime.avatarWindow);
    runtime.controller.refreshPanelPlacement();
  });
  ipcMain.handle("avatar:request-visible-area", AVATAR_WINDOW, () => {
    const runtime = input.getRuntime();

    if (!runtime) {
      return null;
    }

    return input.avatarInteraction.requestVisibleArea(runtime.avatarWindow);
  });
  ipcMain.handle("avatar:get-chat-mode", AVATAR_WINDOW, () => {
    const runtime = input.getRuntime();
    return runtime?.chatLifecycle?.currentMode() ?? runtime?.chatWindowMotion.currentMode() ?? null;
  });
  ipcMain.handle("avatar:get-panel-open", AVATAR_WINDOW, () => {
    const runtime = input.getRuntime();
    return runtime?.controller.isPanelOpen?.() ?? false;
  });
  ipcMain.on("avatar:open-background-agent-interaction", AVATAR_WINDOW, (_event, payload: unknown) => {
    const runtime = input.getRuntime();
    const requestId = readBackgroundAgentInteractionRequestId(payload);
    if (!runtime || requestId === null) {
      return;
    }

    const autoTriggered = Boolean(
      payload &&
      typeof payload === "object" &&
      !Array.isArray(payload) &&
      (payload as { autoTriggered?: unknown }).autoTriggered === true
    );

    if (runtime.chatLifecycle) {
      const chatAlreadyExpanded = runtime.chatLifecycle.currentMode() === "expanded";
      const appHasFocus = typeof BrowserWindow?.getFocusedWindow === "function"
        ? BrowserWindow.getFocusedWindow() !== null
        : false;
      if (autoTriggered && !chatAlreadyExpanded && !appHasFocus) {
        // NearMate 不在前台且聊天窗收起时，不强弹 900×640 窗口抢走用户正在输入的焦点；
        // 保留桌宠上的可点击待答气泡，并发送不抢焦的系统提醒。
        notifyBackgroundPermissionRequest(() => {
          const currentRuntime = input.getRuntime();
          if (!currentRuntime) {
            return;
          }
          // 虚拟形象处于隐藏态时 chatLifecycle 会按门禁忽略展开请求，需先召回虚拟形象再打开聊天。
          if (currentRuntime.controller.getAvatarSummonMode?.() === "hidden") {
            if (currentRuntime.companionSummonController?.summonCompanionEntry) {
              currentRuntime.companionSummonController.summonCompanionEntry();
            } else {
              currentRuntime.controller.summonAvatar?.();
            }
          }
          currentRuntime.chatLifecycle?.openChat({ focus: true, requestId });
        });
        return;
      }
      if (autoTriggered && chatAlreadyExpanded && !appHasFocus) {
        runtime.chatLifecycle.openChat({ focus: false, flashFrame: true, requestId });
        return;
      }
      runtime.chatLifecycle.openChat({ focus: true, requestId });
      return;
    }

    const anchor = runtime.chatWindowMotion.rememberedExpandedBounds?.()
      ?? runtime.avatarWindow.getBounds?.();
    const workArea = anchor && typeof screen.getDisplayMatching === "function"
      ? screen.getDisplayMatching(anchor).workArea
      : screen.getPrimaryDisplay().workArea;
    runtime.chatWindow.setBounds(runtime.chatWindowMotion.resolveBounds("expanded", workArea));
    runtime.chatWindow.show();
    runtime.chatWindow.focus();
    runtime.avatarWindow.webContents.send("avatar:chat-mode-changed", { mode: "expanded" });
    runtime.chatWindow.webContents.send("chat:focus-background-interaction", { requestId });
  });
  ipcMain.on("avatar:open-chat", AVATAR_WINDOW, () => {
    const runtime = input.getRuntime();
    if (runtime?.chatLifecycle) {
      runtime.chatLifecycle.openChat({ focus: true });
    } else if (runtime) {
      const anchor = runtime.chatWindowMotion.rememberedExpandedBounds?.()
        ?? runtime.avatarWindow.getBounds?.();
      const workArea = anchor && typeof screen.getDisplayMatching === "function"
        ? screen.getDisplayMatching(anchor).workArea
        : screen.getPrimaryDisplay().workArea;
      runtime.chatWindow.setBounds(runtime.chatWindowMotion.resolveBounds("expanded", workArea));
      runtime.chatWindow.show();
      runtime.chatWindow.focus();
      runtime.avatarWindow.webContents.send("avatar:chat-mode-changed", { mode: "expanded" });
    }
  });
  ipcMain.on("avatar:toggle-chat", AVATAR_WINDOW, () => {
    const runtime = input.getRuntime();
    if (runtime?.chatLifecycle) {
      runtime.chatLifecycle.toggleChat();
    }
  });
  ipcMain.on("avatar:apply-presentation-profile", AVATAR_WINDOW, (_event, payload: unknown) => {
    const runtime = input.getRuntime();

    if (!runtime) {
      input.avatarInteraction.rememberPendingPresentationProfile(payload);
      return;
    }

    input.avatarInteraction.applyPresentationProfile(runtime.avatarWindow, payload);
  });
  ipcMain.on("avatar:report-pet-bounds", AVATAR_WINDOW, (_event, payload: unknown) => {
    const runtime = input.getRuntime();

    if (!runtime) {
      return;
    }

    if (payload === null) {
      input.avatarInteraction.rememberPetBounds(null);
      return;
    }

    const petBounds = readAvatarPetBounds(payload);

    if (!petBounds) {
      return;
    }

    input.avatarInteraction.rememberPetBounds(petBounds);
  });
  ipcMain.on("avatar:model-switch-state-changed", AVATAR_WINDOW, (_event, payload: unknown) => {
    const runtime = input.getRuntime();
    const switchState = readLive2dModelSwitchState(payload);

    if (!runtime || !switchState) {
      return;
    }

    runtime.panelWindow.webContents.send("panel:model-switch-state-changed", switchState);
  });
  ipcMain.on("panel:request-model-switch", PANEL_WINDOW, (_event, payload: unknown) => {
    const runtime = input.getRuntime();
    const switchRequest = readLive2dModelSwitchRequest(payload);

    if (!runtime || !switchRequest) {
      return;
    }

    runtime.avatarWindow.webContents.send("avatar:model-switch-requested", switchRequest);
  });
}

/**
 * 在 NearMate 非前台时发送一条不抢占焦点的系统提醒，点击后再展开聊天并定位权限卡片。
 */
function notifyBackgroundPermissionRequest(onClick: () => void): void {
  try {
    if (typeof Notification !== "function" || !Notification.isSupported?.()) {
      return;
    }
    const notification = new Notification({
      title: "NearMate 需要你的确认",
      body: "后台工作正在等待授权，点击打开聊天处理。"
    });
    activePermissionNotifications.add(notification);
    const releaseNotification = () => {
      activePermissionNotifications.delete(notification);
    };
    notification.on("click", () => {
      releaseNotification();
      onClick();
    });
    notification.on("close", releaseNotification);
    notification.on("failed", releaseNotification);
    notification.show();
  } catch {
    // 通知不可用时，虚拟形象上的待答气泡仍可点击打开聊天。
  }
}
