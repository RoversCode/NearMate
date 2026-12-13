import type { AvatarSummonMode } from "../shell/shellTypes";
import type { ChatWindowLifecycleOwner } from "../windows/chatWindowLifecycle";

type AvatarVisibilityController = {
  toggleAvatarSummonedVisibility(): AvatarSummonMode;
  summonAvatar?(): AvatarSummonMode;
  unpinAvatar?(): AvatarSummonMode;
};

type ChatWindowEntryPort = {
  hide(): void;
  webContents: {
    send(channel: string, payload: unknown): void;
  };
};

type CreateCompanionSummonControllerInput = {
  avatarVisibilityController: AvatarVisibilityController;
  chatWindow: ChatWindowEntryPort;
  chatLifecycle?: ChatWindowLifecycleOwner;
};

export type CompanionSummonController = {
  toggleCompanionEntryVisibility(): AvatarSummonMode;
  summonCompanionEntry?(): AvatarSummonMode;
  unpinCompanionEntry?(): AvatarSummonMode;
};

/**
 * createCompanionSummonController 编排虚拟形象入口召回动作。
 *
 * Args:
 *   input: 虚拟形象显隐控制器、聊天窗端口与聊天生命周期拥有者。
 *
 * Returns:
 *   可供快捷键、托盘和第二实例复用的入口控制器。
 */
export function createCompanionSummonController(
  input: CreateCompanionSummonControllerInput
): CompanionSummonController {
  function hideChatIfNeeded(): void {
    if (input.chatLifecycle) {
      input.chatLifecycle.hideChat();
      return;
    }
    input.chatWindow.webContents.send("chat:mode-requested", { mode: "collapsed" });
    input.chatWindow.hide();
  }

  return {
    toggleCompanionEntryVisibility(): AvatarSummonMode {
      const summonMode = input.avatarVisibilityController.toggleAvatarSummonedVisibility();

      if (summonMode === "hidden") {
        // 入口组收起时同步隐藏聊天窗，但保留 renderer 与草稿。
        hideChatIfNeeded();
        return summonMode;
      }

      // 显式置顶召回虚拟形象时，保留用户已经打开的聊天窗，不强行收起也不抢占焦点。
      return summonMode;
    },
    summonCompanionEntry(): AvatarSummonMode {
      if (input.avatarVisibilityController.summonAvatar) {
        return input.avatarVisibilityController.summonAvatar();
      }
      return input.avatarVisibilityController.toggleAvatarSummonedVisibility();
    },
    unpinCompanionEntry(): AvatarSummonMode {
      if (input.avatarVisibilityController.unpinAvatar) {
        return input.avatarVisibilityController.unpinAvatar();
      }
      return "passive_visible";
    }
  };
}
