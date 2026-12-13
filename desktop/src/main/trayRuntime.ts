import { shell, type Tray } from "electron";
import { resolveControlConsoleUrl } from "../shared/controlHttpUrl";
import type { PlatformBridge, TrayAttachmentInput, TrayMenuState } from "./platform";

type TrayRuntimeInput = {
  platformBridge: PlatformBridge;
  controlHttpUrl?: string;
  toggleAvatarVisibility(): void;
  unpinAvatar?(): void;
  toggleChat?(): void;
  resetAvatarLayout?(): void;
  requestQuit?(): void;
  getState?(): TrayMenuState;
};

/**
 * createTrayRuntime 创建系统托盘入口。
 *
 * Args:
 *   input: 平台桥、控制面地址、窗口交互动作与动态状态读取函数。
 *
 * Returns:
 *   Electron Tray 实例；平台不支持时返回 null。
 */
export function createTrayRuntime(input: TrayRuntimeInput): Tray | null {
  return input.platformBridge.attachTray(buildTrayAttachmentInput(input));
}

/**
 * updateTrayRuntime 按最新显隐、快捷键和任务状态刷新托盘菜单与悬停提示。
 *
 * Args:
 *   tray: 当前持有的托盘实例。
 *   input: 与创建时一致的平台桥、回调和最新状态读取函数。
 */
export function updateTrayRuntime(tray: Tray | null, input: TrayRuntimeInput): void {
  if (!tray) {
    return;
  }
  input.platformBridge.updateTray?.(tray, buildTrayAttachmentInput(input));
}

/**
 * destroyTrayRuntime 显式销毁旧托盘。
 *
 * Args:
 *   tray: 当前持有的托盘实例。
 */
export function destroyTrayRuntime(tray: Tray | null): void {
  tray?.destroy();
}

function buildTrayAttachmentInput(input: TrayRuntimeInput): TrayAttachmentInput {
  return {
    toggleAvatarVisibility: () => input.toggleAvatarVisibility(),
    ...(input.unpinAvatar ? { unpinAvatar: () => input.unpinAvatar?.() } : {}),
    ...(input.toggleChat ? { toggleChat: () => input.toggleChat?.() } : {}),
    ...(input.resetAvatarLayout ? { resetAvatarLayout: () => input.resetAvatarLayout?.() } : {}),
    ...(input.requestQuit ? { requestQuit: () => input.requestQuit?.() } : {}),
    ...(input.getState ? { state: input.getState() } : {}),
    openConsole: () => {
      void shell.openExternal(resolveControlConsoleUrl(input.controlHttpUrl)).catch(error => {
        console.error("[companion-main] open-console failed", error);
      });
    }
  };
}
