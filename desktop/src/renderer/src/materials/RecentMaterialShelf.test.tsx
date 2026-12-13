// @vitest-environment jsdom

import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { RecentMaterial } from "./materialTypes";
import { RecentMaterialShelf } from "./RecentMaterialShelf";

describe("RecentMaterialShelf", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;

  beforeEach(() => {
    (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
  });

  it("没有近期材料时不占界面空间", () => {
    renderShelf([], vi.fn(), vi.fn());

    expect(container.textContent).toBe("");
  });

  it("默认折叠为紧凑摘要条，展开时自动刷新并展示路径能力与快捷操作", async () => {
    const refresh = vi.fn(async () => undefined);
    const onOpenPath = vi.fn(async () => undefined);
    const writeText = vi.fn(async () => undefined);
    Object.assign(navigator, { clipboard: { writeText } });

    renderShelf([
      material({ status: "available" }),
      material({
        display_name: "project",
        path: "G:\\workspace\\project",
        node_kind: "directory",
        status: "unsafe"
      })
    ], refresh, vi.fn(), onOpenPath);

    expect(container.textContent).toContain("NearMate 当前记得");
    expect(container.textContent).toContain("2 项");
    expect(container.textContent).toContain("1 项异常");
    expect(container.textContent).not.toContain("report.md");

    const toggleButton = container.querySelector(".recent-material-shelf-toggle") as HTMLButtonElement;
    expect(toggleButton.getAttribute("aria-expanded")).toBe("false");

    await act(async () => {
      toggleButton.click();
      await Promise.resolve();
    });

    expect(toggleButton.getAttribute("aria-expanded")).toBe("true");
    expect(refresh).toHaveBeenCalledOnce();
    expect(container.textContent).toContain("report.md");
    expect(container.textContent).toContain("文件 · 可用");
    expect(container.textContent).toContain("目录 · 路径不安全");
    expect(container.querySelector("details")?.hasAttribute("open")).toBe(false);

    await act(async () => {
      findButton("复制 report.md 路径").click();
      findButton("打开 report.md 所在文件夹").click();
      await Promise.resolve();
    });
    expect(writeText).toHaveBeenCalledWith("G:\\docs\\report.md");
    expect(onOpenPath).toHaveBeenCalledWith("G:\\docs\\report.md");
  });

  it("刷新和二次确认忘记在提交期间防止重复调用，失败后恢复按钮", async () => {
    let finishRefresh: (() => void) | null = null;
    let failForget: ((error: Error) => void) | null = null;
    const refresh = vi.fn(() => new Promise<void>(resolve => {
      finishRefresh = resolve;
    }));
    const forget = vi.fn(() => new Promise<void>((_resolve, reject) => {
      failForget = reject;
    }));
    renderShelf([material()], refresh, forget);

    const toggleButton = container.querySelector(".recent-material-shelf-toggle") as HTMLButtonElement;
    act(() => {
      toggleButton.click();
    });
    expect(refresh).toHaveBeenCalledOnce();
    const refreshButton = findButton("刷新中…");
    expect(refreshButton.disabled).toBe(true);

    // 首次点击仅进入原位二次确认，不会误删近期材料授权。
    const forgetButton = findButton("忘记 report.md");
    act(() => {
      forgetButton.click();
    });
    expect(forget).not.toHaveBeenCalled();

    const confirmForgetButton = findButton("确认忘记 report.md");
    act(() => {
      confirmForgetButton.click();
      confirmForgetButton.click();
    });
    expect(forget).toHaveBeenCalledOnce();
    expect(findButton("忘记 report.md").disabled).toBe(true);

    await act(async () => {
      finishRefresh?.();
      failForget?.(new Error("network"));
      await Promise.resolve();
    });
    expect(findButton("刷新").disabled).toBe(false);
    expect(findButton("忘记 report.md").disabled).toBe(false);
  });

  function renderShelf(
    materials: RecentMaterial[],
    refresh: () => Promise<void>,
    forget: (path: string) => Promise<void>,
    onOpenPath?: (path: string) => Promise<void>
  ): void {
    act(() => root.render(
      <RecentMaterialShelf
        materials={materials}
        refresh={refresh}
        forget={forget}
        onOpenPath={onOpenPath}
      />
    ));
  }

  function findButton(label: string): HTMLButtonElement {
    const ariaButton = container.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`);
    const textButton = Array.from(container.querySelectorAll<HTMLButtonElement>("button"))
      .find(item => item.textContent === label);
    const result = ariaButton ?? textButton;
    if (!result) {
      throw new Error(`button not found: ${label}`);
    }
    return result;
  }
});

function material(overrides: Partial<RecentMaterial> = {}): RecentMaterial {
  return {
    display_name: "report.md",
    path: "G:\\docs\\report.md",
    material_kind: "dragged_file",
    node_kind: "file",
    media_class: "text",
    status: "available",
    ...overrides
  };
}
