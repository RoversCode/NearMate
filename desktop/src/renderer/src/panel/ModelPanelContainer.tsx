import { ModelPicker } from "../components/ModelPicker";
import { usePanelRuntime } from "./usePanelRuntime";

/** ModelPanelContainer 独立拥有虚拟形象设置水合、切换与布局恢复状态。 */
export function ModelPanelContainer() {
  const runtime = usePanelRuntime();
  const layoutActionDisabled = !runtime.settingsHydrated || runtime.pendingModelId !== null;

  return (
    <section className="panel-model-view" aria-label="虚拟形象切换面板">
      <ModelPicker
        models={runtime.modelCatalog}
        selectedModelId={runtime.selectedModelId}
        pendingModelId={runtime.pendingModelId}
        errorMessage={runtime.modelSwitchError}
        disabled={!runtime.settingsHydrated}
        onSelect={runtime.onSelectModel}
      />
      <footer className="panel-layout-footer">
        {runtime.canUndoReset ? (
          <div className="panel-reset-feedback" role="status" aria-live="polite">
            <span>已恢复默认位置与大小</span>
            <button
              className="panel-undo-button"
              type="button"
              disabled={layoutActionDisabled}
              onClick={runtime.undoResetAvatarLayout}
            >
              撤销
            </button>
          </div>
        ) : (
          <button
            className="panel-secondary-button"
            type="button"
            disabled={layoutActionDisabled || !runtime.hasCustomLayout}
            title={runtime.hasCustomLayout ? "恢复当前虚拟形象的默认位置和大小" : "当前已是默认位置与大小"}
            onClick={runtime.resetAvatarLayout}
          >
            恢复默认位置与大小
          </button>
        )}
      </footer>
    </section>
  );
}
