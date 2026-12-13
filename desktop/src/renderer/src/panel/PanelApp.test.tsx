// @vitest-environment jsdom

import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const useBootstrapStatusMock = vi.fn();
const usePanelRuntimeMock = vi.fn();

vi.mock("../bootstrap/useBootstrapStatus", () => ({
  useBootstrapStatus: (...args: unknown[]) => useBootstrapStatusMock(...args)
}));
vi.mock("./usePanelRuntime", () => ({
  usePanelRuntime: (...args: unknown[]) => usePanelRuntimeMock(...args)
}));

import { PanelApp } from "./PanelApp";

describe("PanelApp", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;

  beforeEach(() => {
    (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    (window as Window & { companionPanel?: unknown }).companionPanel = {
      reportDiagnostic: vi.fn(),
      closePanel: vi.fn(),
      openConsole: vi.fn(),
      requestModelSwitch: vi.fn(),
      onModelSwitchStateChanged: vi.fn(() => () => undefined),
      runtime: {
        controlGateway: {
          httpBaseUrl: "http://127.0.0.1:8765",
          websocketUrl: "ws://127.0.0.1:8765/ws/control"
        },
        live2d: { catalog: [] }
      }
    };
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    delete (window as Window & { companionPanel?: unknown }).companionPanel;
  });

  it("bootstrap 未就绪时展示阻断页且支持关闭和按 Escape 收起", () => {
    const closePanel = vi.fn();
    (window as Window & { companionPanel?: { closePanel(): void } }).companionPanel!.closePanel = closePanel;
    useBootstrapStatusMock.mockReturnValue({
      status: "blocked",
      reason: "uninitialized",
      retry: vi.fn()
    });

    act(() => root.render(<PanelApp />));

    expect(container.textContent).toContain("需要先完成初始化");
    expect(container.textContent).toContain("打开控制台");
    expect(container.textContent).not.toContain("Bootstrap blocked");
    expect(usePanelRuntimeMock).not.toHaveBeenCalled();

    act(() => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    expect(closePanel).toHaveBeenCalledOnce();
  });

  it("bootstrap 就绪后只展示虚拟形象选择面板", () => {
    useBootstrapStatusMock.mockReturnValue({ status: "ready", reason: null, retry: vi.fn() });
    usePanelRuntimeMock.mockReturnValue({
      modelCatalog: [{ id: "Haru", label: "小春（Haru）", modelPath: "/Haru.model3.json" }],
      settingsHydrated: true,
      selectedModelId: "Haru",
      pendingModelId: null,
      modelSwitchError: null,
      hasCustomAvatarLayout: false,
      canUndoResetAvatarLayout: false,
      resetAvatarLayout: vi.fn(),
      undoResetAvatarLayout: vi.fn(),
      onSelectModel: vi.fn()
    });

    act(() => root.render(<PanelApp />));

    expect(container.querySelector('[aria-label="虚拟形象切换面板"]')).toBeTruthy();
    expect(container.textContent).not.toContain("后台任务");
  });
});
