import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { KeyboardShortcutSettingsForm } from "./KeyboardShortcutSettingsForm";

vi.mock("../../../../shared/platformDefaults", () => ({ isMac: true }));

describe("macOS 快捷键", () => {
  it("录入时区分 ⌘ 与 ⌃，并识别 Option 和 Command 的别名及不同排列", async () => {
    const save = vi.fn(async () => true);
    render(<KeyboardShortcutSettingsForm
      title="跟进模式"
      description="切换跟进并停止讲话"
      shortcut="Option+Control+Space"
      defaultShortcut="Control+Alt+Space"
      enabled
      isSaving={false}
      toggleAriaLabel="关闭跟进快捷键"
      recordButtonLabel="录入快捷键"
      statusLabel="可用"
      statusMessage="快捷键可用"
      otherEnabledShortcuts={[{ title: "召回", accelerator: "Option+Cmd+P" }]}
      onToggle={vi.fn(async () => undefined)}
      onShortcutRecorded={save}
    />);
    const record = screen.getByRole("button", { name: "录入快捷键" });
    expect(record.textContent).toContain("⌥");
    expect(record.textContent).toContain("⌃");
    fireEvent.click(record);
    const capture = screen.getByLabelText("快捷键录入区");
    fireEvent.keyDown(capture, { key: "π", code: "KeyP", metaKey: true, altKey: true });
    expect(screen.getByRole("alert").textContent).toContain("与「召回」重复");
    fireEvent.keyDown(capture, { key: "π", code: "KeyP", ctrlKey: true, altKey: true });
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "使用此快捷键" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("Control+Alt+P"));
  });
});
