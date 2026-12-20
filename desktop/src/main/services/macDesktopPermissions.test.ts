import { describe, expect, it, vi } from "vitest";
import { createMacDesktopPermissions } from "./macDesktopPermissions";

function fixture() {
  const ports = {
    hasScreenAccess: vi.fn(() => false),
    hasAccessibility: vi.fn(() => false),
    requestScreenAccess: vi.fn(() => false),
    requestAccessibility: vi.fn(() => false),
    confirm: vi.fn(async (_message: string, _detail: string) => false),
    openSettings: vi.fn(async (_url: string) => undefined)
  };
  const permissions = createMacDesktopPermissions(ports);
  return { permissions, ports };
}

describe("macOS 隐私授权", () => {
  it("没有使用对应功能时不访问系统授权，拒绝请求后不再打断后续聊天", async () => {
    const { permissions, ports } = fixture();
    expect(ports.hasScreenAccess).not.toHaveBeenCalled();
    expect(permissions.canCaptureScreen()).toBe(false);
    await Promise.resolve();
    expect(permissions.canCaptureScreen()).toBe(false);
    expect(ports.confirm).toHaveBeenCalledOnce();
    expect(ports.requestScreenAccess).not.toHaveBeenCalled();
    expect(ports.openSettings).not.toHaveBeenCalled();
    expect(ports.hasAccessibility).not.toHaveBeenCalled();
    ports.hasScreenAccess.mockReturnValue(true);
    expect(permissions.canCaptureScreen()).toBe(true);
  });

  it("用户同意时提示屏幕权限，菜单可再次打开系统设置", async () => {
    const { permissions, ports } = fixture();
    ports.confirm.mockResolvedValue(true);
    permissions.canCaptureScreen();
    await Promise.resolve();
    expect(ports.requestScreenAccess).toHaveBeenCalledOnce();
    expect(ports.openSettings).toHaveBeenCalledWith(expect.stringContaining("Privacy_ScreenCapture"));
    await permissions.openSettings("screen");
    expect(ports.openSettings).toHaveBeenCalledTimes(2);
  });

  it("辅助功能授权与截图独立，只在明确同意后打开设置", async () => {
    const { permissions, ports } = fixture();
    ports.confirm.mockResolvedValue(true);
    expect(permissions.canCaptureSelection()).toBe(false);
    await Promise.resolve();
    expect(ports.requestAccessibility).toHaveBeenCalledOnce();
    expect(ports.openSettings).toHaveBeenCalledWith(expect.stringContaining("Privacy_Accessibility"));
    expect(ports.requestScreenAccess).not.toHaveBeenCalled();
    ports.hasAccessibility.mockReturnValue(true);
    expect(permissions.canCaptureSelection()).toBe(true);
  });
});
