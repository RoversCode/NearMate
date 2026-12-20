import { dialog, shell, systemPreferences } from "electron";
import { getMacDesktopNative } from "./macDesktopNative";

type Permission = "screen" | "accessibility";

type PermissionPorts = {
  hasScreenAccess(): boolean;
  hasAccessibility(): boolean;
  requestScreenAccess(): boolean;
  requestAccessibility(): boolean;
  confirm(message: string, detail: string): Promise<boolean>;
  openSettings(url: string): Promise<void>;
};

const systemPorts: PermissionPorts = {
  hasScreenAccess: () => systemPreferences.getMediaAccessStatus("screen") === "granted",
  hasAccessibility: () => systemPreferences.isTrustedAccessibilityClient(false),
  requestScreenAccess: () => getMacDesktopNative().requestScreenAccess(),
  requestAccessibility: () => systemPreferences.isTrustedAccessibilityClient(true),
  async confirm(message, detail) {
    const { response } = await dialog.showMessageBox({
      type: "info", title: "NearMate 隐私权限", message, detail,
      buttons: ["打开系统设置", "稍后"], defaultId: 1, cancelId: 1
    });
    return response === 0;
  },
  openSettings: url => shell.openExternal(url)
};

/** 仅在用到功能时检查授权。用户可以继续聊天，也可稍后从菜单栏主动进入相应的设置页。 */
export function createMacDesktopPermissions(ports: PermissionPorts = systemPorts) {
  const informed = new Set<Permission>();
  const hasAccess = (permission: Permission): boolean => permission === "screen"
    ? ports.hasScreenAccess() : ports.hasAccessibility();

  async function openSettings(permission: Permission): Promise<void> {
    try {
      if (!hasAccess(permission)) {
        // 先让 macOS 将当前签名的应用登记到相应隐私列表，再定位设置页。
        const granted = permission === "screen" ? ports.requestScreenAccess() : ports.requestAccessibility();
        if (granted) return;
      }
    } catch {
      // 即使系统请求接口暂不可用，用户仍可手动在设置页添加应用。
    }
    const pane = permission === "screen" ? "Privacy_ScreenCapture" : "Privacy_Accessibility";
    try {
      await ports.openSettings(`x-apple.systempreferences:com.apple.preference.security?${pane}`);
    } catch {
      console.warn("[companion-main] macOS privacy settings unavailable", permission);
    }
  }

  async function explain(permission: Permission): Promise<void> {
    const screen = permission === "screen";
    const message = screen ? "允许 NearMate 查看当前屏幕？" : "允许 NearMate 复制选中的内容？";
    const detail = screen
      ? "聊天时，NearMate 可将鼠标所在屏幕的截图和前台窗口标题作为对话上下文。未授权时仍可聊天。\n\n请在“隐私与安全性 → 屏幕与系统音频录制”中开启 NearMate，按系统提示重新打开应用。"
      : "使用选区快捷键时，NearMate 需要向当前应用发送 ⌘C，读取所选文字、图片或文件，再恢复剪贴板。\n\n请在“隐私与安全性 → 辅助功能”中开启 NearMate，再重新选择内容并使用快捷键。";
    if (await ports.confirm(message, detail)) await openSettings(permission);
  }

  function check(permission: Permission): boolean {
    try {
      if (hasAccess(permission)) return true;
      if (!informed.has(permission)) {
        informed.add(permission);
        void explain(permission).catch(() => console.warn("[companion-main] macOS privacy dialog unavailable", permission));
      }
    } catch {
      // 无法确认授权状态时不访问屏幕或通用粘贴板。
      return false;
    }
    return false;
  }

  return {
    canCaptureScreen: () => check("screen"),
    canCaptureSelection: () => check("accessibility"),
    openSettings
  };
}
