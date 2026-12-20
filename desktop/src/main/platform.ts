import {
  app,
  Menu,
  Tray,
  nativeImage,
  type MenuItemConstructorOptions
} from "electron";
import { join } from "node:path";
import type { AvatarSummonMode } from "./shell/shellTypes";
import { formatTrayShortcut } from "./services/shortcuts/accelerator";

type PlatformOptions = {
  appResourceRoot: string;
  platform?: NodeJS.Platform;
  requestQuit?(): void;
  macPermissions?: { openSettings(permission: "screen" | "accessibility"): Promise<void> } | null;
};

/**
 * 支持的平台快照只暴露 UI 真正需要的能力，不把 Electron 细节散到 renderer。
 */
type PlatformSnapshot = {
  id: NodeJS.Platform;
  label: string;
  supportsTray: boolean;
  supportsVibrancy: boolean;
};

/**
 * TrayMenuState 描述托盘菜单与悬停提示所需的实时产品状态。
 */
export type TrayMenuState = {
  avatarSummonMode?: AvatarSummonMode;
  chatExpanded?: boolean;
  bootstrapReady?: boolean;
  avatarVisibilityShortcut?: string | null;
  activeActivityCount?: number;
  ringingReminderCount?: number;
};

/**
 * TrayAttachmentInput 描述系统托盘的交互动作与实时状态。
 */
export type TrayAttachmentInput = {
  toggleAvatarVisibility(): void;
  unpinAvatar?(): void;
  toggleChat?(): void;
  resetAvatarLayout?(): void;
  openConsole(): void;
  requestQuit?(): void;
  state?: TrayMenuState;
};

/**
 * 平台桥负责收敛所有和操作系统有关的差异。
 * 这样主进程的启动流程就只关心“什么时候调用能力”，不关心“每个平台怎么做”。
 */
export type PlatformBridge = {
  snapshot: PlatformSnapshot;
  attachTray(input: TrayAttachmentInput): Tray | null;
  updateTray?(tray: Tray, input: TrayAttachmentInput): void;
};

/**
 * 构造托盘右键菜单模板：随状态切换文案、显示真实快捷键、隐藏未就绪功能并用分隔线保护退出入口。
 *
 * Args:
 *   input: 托盘动作回调与当前窗口/任务状态。
 * Returns:
 *   可供 `Menu.buildFromTemplate` 消费的菜单模板数组。
 */
function buildTrayContextMenuTemplate(
  input: TrayAttachmentInput,
  platform: NodeJS.Platform,
  permissions: PlatformOptions["macPermissions"]
): MenuItemConstructorOptions[] {
  const state = input.state ?? {};
  const shortcutHint = formatTrayShortcut(state.avatarVisibilityShortcut, platform);
  const avatarLabelBase = state.avatarSummonMode === "hidden"
    ? "显示虚拟形象"
    : state.avatarSummonMode === "summoned_topmost"
      ? "隐藏虚拟形象"
      : "置顶虚拟形象";
  const avatarLabel = shortcutHint ? `${avatarLabelBase}（${shortcutHint}）` : avatarLabelBase;

  const items: MenuItemConstructorOptions[] = [
    {
      label: avatarLabel,
      click: () => input.toggleAvatarVisibility()
    }
  ];

  // 处于常驻置顶态时提供取消置顶入口，允许虚拟形象退回不挡工作窗口的普通桌面陪伴态。
  if (state.avatarSummonMode === "summoned_topmost" && input.unpinAvatar) {
    items.push({
      label: "取消置顶虚拟形象",
      click: () => input.unpinAvatar?.()
    });
  }

  // Bootstrap 未就绪时聊天窗被门禁阻断，隐藏无效聊天入口，减少困扰。
  if (input.toggleChat && state.bootstrapReady !== false) {
    items.push({
      label: state.chatExpanded ? "收起聊天" : "打开聊天",
      click: () => input.toggleChat?.()
    });
  }

  if (input.resetAvatarLayout) {
    items.push({
      label: "复位虚拟形象位置",
      click: () => input.resetAvatarLayout?.()
    });
  }

  items.push({
    label: "打开控制台",
    click: () => input.openConsole()
  });
  if (platform === "darwin" && permissions) {
    items.push({
      label: "macOS 隐私权限",
      submenu: [
        { label: "屏幕与系统音频录制…", click: () => { void permissions.openSettings("screen"); } },
        { label: "辅助功能…", click: () => { void permissions.openSettings("accessibility"); } }
      ]
    });
  }

  // 破坏性退出动作必须与日常入口隔开，避免误点中止后台任务与运行期记忆。
  items.push({ type: "separator" });
  items.push({
    label: "退出 NearMate",
    click: () => (input.requestQuit ? input.requestQuit() : app.quit())
  });

  return items;
}

/**
 * 根据当前显隐、初始化和后台任务状态生成托盘悬停提示。
 *
 * Args:
 *   state: 托盘状态快照。
 * Returns:
 *   简短中文状态提示。
 */
function formatTrayToolTip(state: TrayMenuState = {}): string {
  const segments = ["NearMate"];
  if (state.bootstrapReady === false) {
    segments.push("等待初始化");
  } else if ((state.ringingReminderCount ?? 0) > 0) {
    segments.push(`${state.ringingReminderCount} 项提醒响铃中`);
  } else if ((state.activeActivityCount ?? 0) > 0) {
    segments.push(`${state.activeActivityCount} 项后台工作进行中`);
  } else if (state.avatarSummonMode === "hidden") {
    segments.push("虚拟形象已隐藏");
  }
  return segments.join(" · ");
}

/**
 * 根据当前运行平台构建统一能力对象。
 * 如果未来新增 Linux 或者更细的窗口策略，只需要在这一处扩展。
 */
export function createPlatformBridge(input: PlatformOptions): PlatformBridge {
  /**
   * 平台信息在应用生命周期内稳定不变，因此直接初始化成常量即可。
   */
  const platform = input.platform ?? process.platform;
  const snapshot = createPlatformSnapshot(platform);
  const lastTrayState = new WeakMap<Tray, string>();
  if (platform === "darwin" && input.requestQuit) {
    // 保留原生编辑命令，让透明聊天窗也能响应 ⌘C / ⌘V / ⌘Z。⌘Q 复用后台任务退出确认。
    Menu.setApplicationMenu(Menu.buildFromTemplate([
      {
        label: app.name,
        submenu: [
          { role: "about" }, { type: "separator" }, { role: "services" },
          { type: "separator" }, { role: "hide" }, { role: "hideOthers" }, { role: "unhide" },
          { type: "separator" }, { label: "退出 NearMate", accelerator: "Command+Q", click: input.requestQuit }
        ]
      },
      { role: "editMenu" },
      { role: "windowMenu" }
    ]));
  }

  /**
   * 托盘图标需要在不同平台下尽量保持可见。
   * 这里统一从正式图标资源生成托盘尺寸图像，避免各平台直接缩放原图造成显示发虚。
   */
  function createTrayIcon(): Electron.NativeImage {
    const trayIconPath = join(input.appResourceRoot, "icon.png");
    const trayIcon = nativeImage.createFromPath(trayIconPath);
    if (trayIcon.isEmpty()) {
      throw new Error(`NearMate 托盘图标资源无效：${trayIconPath}`);
    }

    const icon = trayIcon.resize({
      width: 16,
      height: 16
    });
    if (platform === "darwin") {
      const retina = trayIcon.resize({ width: 32, height: 32 });
      icon.addRepresentation({ scaleFactor: 2, buffer: retina.toPNG() });
    }
    return icon;
  }

  function applyTrayMenuAndTooltip(tray: Tray, trayInput: TrayAttachmentInput): void {
    // 指针反复跨越角色透明边界时状态机也会同步，避免重建内容相同的原生菜单。
    const state = JSON.stringify(trayInput.state ?? {});
    if (lastTrayState.get(tray) === state) return;
    tray.setToolTip(formatTrayToolTip(trayInput.state));
    tray.setContextMenu(Menu.buildFromTemplate(buildTrayContextMenuTemplate(trayInput, platform, input.macPermissions)));
    lastTrayState.set(tray, state);
  }

  return {
    snapshot,

    /**
     * 托盘是桌面伴侣常驻的关键入口。
     * 这里提供清晰完整的日常交互：显示/置顶/隐藏虚拟形象、聊天、复位位置、控制台与受保护退出。
     */
    attachTray(trayInput) {
      /**
       * 托盘图标单独收口，后续如果替换为正式品牌资源，只需要改这一处生成逻辑。
       */
      const trayIcon = createTrayIcon();
      const tray = new Tray(trayIcon);

      applyTrayMenuAndTooltip(tray, trayInput);
      // macOS 的单击用于展开菜单，不能同时隐藏角色或聊天窗口。
      if (platform !== "darwin") tray.on("click", () => trayInput.toggleAvatarVisibility());

      return tray;
    },

    updateTray(tray, trayInput) {
      if (tray.isDestroyed?.()) {
        return;
      }
      applyTrayMenuAndTooltip(tray, trayInput);
    }
  };
}

/**
 * 平台快照只暴露跨层真正需要的信息。
 * renderer 只应该看到“这是什么平台、支持什么能力”，而不该直接依赖 Electron API。
 */
function createPlatformSnapshot(platform: NodeJS.Platform): PlatformSnapshot {
  if (platform === "darwin") {
    return {
      id: platform,
      label: "macOS",
      supportsTray: true,
      supportsVibrancy: true
    };
  }

  if (platform === "win32") {
    return {
      id: platform,
      label: "Windows",
      supportsTray: true,
      supportsVibrancy: false
    };
  }

  return {
    id: platform,
    label: platform,
    supportsTray: true,
    supportsVibrancy: false
  };
}
