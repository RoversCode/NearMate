import { useEffect, useMemo, useRef, useState } from "react";
import { ControlSocket } from "../lib/controlSocket";
import type { ReminderSettings } from "../types/events";
import {
  getPanelBridge,
  getPanelModelCatalog
} from "./panelBridge";
import { usePanelControlConnection } from "./usePanelControlConnection";
import { usePanelModelSwitch } from "./usePanelModelSwitch";
import type { Live2dModelCatalogEntry } from "../../../shared/live2dModelTypes";

/**
 * PanelRuntime 是人物选择面板的唯一运行时出口。
 */
export type PanelRuntime = {
  modelCatalog: readonly Live2dModelCatalogEntry[];
  settingsHydrated: boolean;
  selectedModelId: string | null;
  pendingModelId: string | null;
  modelSwitchError: string | null;
  hasCustomLayout: boolean;
  canUndoReset: boolean;
  resetAvatarLayout(): void;
  undoResetAvatarLayout(): void;
  onSelectModel(modelId: string): void;
};

/**
 * usePanelRuntime 负责水合人物设置并处理人物切换与位置重置状态同步。
 */
export function usePanelRuntime(): PanelRuntime {
  const [settings, setSettings] = useState<ReminderSettings | null>(null);
  const [settingsHydrated, setSettingsHydrated] = useState(false);
  const [layoutState, setLayoutState] = useState({ hasCustomLayout: false, canUndoReset: false });
  const controlSocketRef = useRef<ControlSocket | null>(null);
  const settingsRef = useRef<ReminderSettings | null>(null);
  const panelBridge = useMemo(() => getPanelBridge(), []);

  useEffect(() => {
    settingsRef.current = settings;
  }, [settings]);

  useEffect(() => {
    let active = true;
    const dispose = panelBridge?.onAvatarLayoutStateChanged?.(nextState => {
      if (active) setLayoutState(nextState);
    });
    void panelBridge?.getAvatarLayoutState?.().then(initialState => {
      if (active && initialState) setLayoutState(initialState);
    });
    return () => {
      active = false;
      dispose?.();
    };
  }, [panelBridge]);

  const modelSwitch = usePanelModelSwitch({
    panelBridge,
    settings,
    settingsHydrated,
    settingsRef
  });
  usePanelControlConnection({
    controlSocketRef,
    panelBridge,
    pendingModelIdRef: modelSwitch.pendingModelIdRef,
    pendingRequestIdRef: modelSwitch.pendingRequestIdRef,
    setSettings,
    setSettingsHydrated,
    clearModelSwitchPending: modelSwitch.clearModelSwitchPending,
    failModelSwitchPending: modelSwitch.failModelSwitchPending
  });

  return {
    modelCatalog: getPanelModelCatalog(panelBridge),
    settingsHydrated,
    selectedModelId: settings?.selected_live2d_model_id ?? null,
    pendingModelId: modelSwitch.pendingModelId,
    modelSwitchError: modelSwitch.modelSwitchError,
    hasCustomLayout: layoutState.hasCustomLayout,
    canUndoReset: layoutState.canUndoReset,
    resetAvatarLayout() {
      panelBridge?.resetAvatarLayout?.();
    },
    undoResetAvatarLayout() {
      panelBridge?.undoResetAvatarLayout?.();
    },
    onSelectModel: modelSwitch.onSelectModel
  };
}
