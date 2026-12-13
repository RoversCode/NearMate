import { useEffect, useMemo } from "react";
import { useBootstrapStatus } from "../bootstrap/useBootstrapStatus";
import { BootstrapBlockedView } from "../components/BootstrapBlockedView";
import { getPanelBridge } from "./panelBridge";
import { ModelPanelContainer } from "./ModelPanelContainer";

/**
 * BootstrapPanelBridge 描述 panel bootstrap gate 直接消费的最小 preload 契约。
 */
type BootstrapPanelBridge = {
  closePanel?(): void;
  openConsole?(target: { section: "settings" }): void;
  runtime: {
    controlGateway: {
      httpBaseUrl: string;
    };
  };
};

/**
 * PanelApp 是独立虚拟形象面板窗口的 bootstrap gate。
 * 支持按 Escape 随时收起，并在阻断态也提供关闭入口。
 */
export function PanelApp() {
  const panelBridge = window.companionPanel as BootstrapPanelBridge | undefined;
  const bootstrapStatus = useBootstrapStatus(panelBridge?.runtime.controlGateway.httpBaseUrl);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        panelBridge?.closePanel?.();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [panelBridge]);

  if (bootstrapStatus.status !== "ready") {
    const blockedReason = bootstrapStatus.status === "loading"
      ? "loading"
      : (bootstrapStatus.reason ?? "backend_unavailable");
    return (
      <BootstrapBlockedView
        reason={blockedReason}
        message={bootstrapStatus.message}
        windowLabel="虚拟形象"
        onRetry={bootstrapStatus.retry}
        onClose={panelBridge?.closePanel ? () => panelBridge.closePanel?.() : undefined}
        closeLabel="关闭面板"
        onOpenConsole={
          panelBridge?.openConsole
            ? () => panelBridge.openConsole?.({ section: "settings" })
            : undefined
        }
      />
    );
  }

  return <PanelReadyApp />;
}

/**
 * PanelReadyApp 渲染独立 panel 窗口的真实界面。
 */
function PanelReadyApp() {
  const panelBridge = useMemo(() => getPanelBridge(), []);
  return (
    <main className="panel-shell" data-window="panel">
      <div className="panel-stack">
        <header className="panel-header">
          <strong>虚拟形象</strong>
          <button type="button" aria-label="关闭面板" title="关闭（Esc）" onClick={() => panelBridge?.closePanel()}>
            ×
          </button>
        </header>
        <ModelPanelContainer />
      </div>
    </main>
  );
}
