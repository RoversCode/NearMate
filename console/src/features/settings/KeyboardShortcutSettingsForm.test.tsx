import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { KeyboardShortcutSettingsForm } from "./KeyboardShortcutSettingsForm";

function renderShortcut() {
  const save = vi.fn(async () => undefined);
  render(<KeyboardShortcutSettingsForm title="追问快捷键" description="切换跟进并停止讲话" shortcut="CommandOrControl+Alt+Space"
    enabled isSaving={false} toggleAriaLabel="关闭追问快捷键" recordButtonLabel="录入快捷键" statusLabel="可用"
    statusMessage="快捷键可用" onToggle={vi.fn(async () => undefined)} onShortcutRecorded={save} />);
  fireEvent.click(screen.getByRole("button", { name: "录入快捷键" }));
  return save;
}

describe("快捷键录入", () => {
  it("只按字母不保存，组合键也需要用户确认", async () => {
    const save = renderShortcut();
    const input = screen.getByLabelText("快捷键录入区");
    fireEvent.keyDown(input, { key: "f", code: "KeyF" });
    expect(screen.getByRole("alert").textContent).toContain("搭配 Ctrl");
    expect(save).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: "f", code: "KeyF", ctrlKey: true, altKey: true });
    expect(save).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "使用此快捷键" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("CommandOrControl+Alt+F"));
    expect(save).toHaveBeenCalledTimes(1);
  });

  it("取消录入不保存，并把焦点还给原操作按钮", async () => {
    const save = renderShortcut();
    fireEvent.keyDown(screen.getByLabelText("快捷键录入区"), { key: "q", code: "KeyQ", ctrlKey: true });
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(save).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "录入快捷键" }));
  });

  it("本地校验提示不被陈旧外部保存错误覆盖，并实时拦截内部快捷键冲突", () => {
    const save = vi.fn(async () => true);
    render(
      <KeyboardShortcutSettingsForm
        defaultShortcut="CommandOrControl+Alt+Space"
        description="切换跟进并停止讲话"
        enabled={false}
        isSaving={false}
        onShortcutRecorded={save}
        onToggle={vi.fn(async () => undefined)}
        otherEnabledShortcuts={[{ title: "虚拟形象召回快捷键", accelerator: "CommandOrControl+Alt+P" }]}
        recordButtonLabel="录入快捷键"
        saveErrorMessage="之前其他设置留下的陈旧错误"
        shortcut="CommandOrControl+Alt+K"
        statusLabel="已关闭"
        statusMessage="快捷键已关闭"
        title="追问快捷键"
        toggleAriaLabel="开启追问快捷键"
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "录入快捷键" }));
    expect(screen.getByText(/此快捷键当前已关闭，保存新组合键后将自动启用/)).toBeTruthy();

    const input = screen.getByLabelText("快捷键录入区");
    fireEvent.keyDown(input, { key: "a", code: "KeyA" });
    expect(screen.getByRole("alert").textContent).toContain("搭配 Ctrl");
    expect(screen.getByRole("alert").textContent).not.toContain("陈旧错误");

    fireEvent.keyDown(input, { key: "p", code: "KeyP", ctrlKey: true, altKey: true });
    expect(screen.getByRole("alert").textContent).toContain("与「虚拟形象召回快捷键」重复");
    expect((screen.getByRole("button", { name: "使用此快捷键" }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "恢复默认" }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect((screen.getByRole("button", { name: "使用此快捷键" }) as HTMLButtonElement).disabled).toBe(false);
  });
});
