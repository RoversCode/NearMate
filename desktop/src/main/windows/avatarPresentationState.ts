import type { BrowserWindow, screen as electronScreen } from "electron";
import {
  DEFAULT_AVATAR_PRESENTATION_PROFILE,
  getAvatarPresentationProfile,
  type AvatarPresentationProfile
} from "../../shared/avatarPresentationProfile";
import {
  clampBoundsToWorkArea,
  type AvatarModelLayoutStore,
  type AvatarModelWindowBounds
} from "../stores/avatarModelLayoutStore";
import { readAvatarPresentationProfileApplyRequest } from "./avatarWindowInteractionPayloads";

export type AvatarLayoutStateSnapshot = {
  hasCustomLayout: boolean;
  canUndoReset: boolean;
};

/**
 * AvatarPresentationController 管理人物展示档案、待应用模型和布局记忆。
 */
export type AvatarPresentationController = {
  currentProfile(): AvatarPresentationProfile;
  apply(avatarWindow: BrowserWindow, payload: unknown, input?: { forceDefaultProfile?: boolean }): boolean;
  rememberPending(payload: unknown): boolean;
  applyPending(avatarWindow: BrowserWindow): void;
  resetCurrentLayout(avatarWindow: BrowserWindow): boolean;
  undoResetLayout(avatarWindow: BrowserWindow): boolean;
  clearResetBackup(): void;
  getLayoutState(): AvatarLayoutStateSnapshot;
  reclampToCurrentDisplay(avatarWindow: BrowserWindow): void;
  saveCurrentLayout(avatarWindow?: BrowserWindow): void;
  reset(): void;
};

type AvatarPresentationState = {
  currentModelId: string | null;
  pendingModelId: string | null;
  currentProfile: AvatarPresentationProfile;
  lastResetBackup: {
    modelId: string;
    bounds: AvatarModelWindowBounds;
    hadCustomLayout: boolean;
  } | null;
};

const DEFAULT_WORK_AREA_MARGIN = 24;

/**
 * createAvatarPresentationController 创建人物展示档案控制器。
 *
 * @param screen Electron screen 模块窄接口。
 * @param layoutStore 按人物保存窗口几何的仓储。
 * @param showIfNeeded 首次应用档案后的显示回调。
 * @param pushVisibleArea 几何变化后的可见区推送回调。
 * @param onLayoutStateChanged 布局自定义/可撤销状态变化回调。
 * @returns 人物展示档案控制器。
 */
export function createAvatarPresentationController(
  screen: Pick<typeof electronScreen, "getDisplayMatching">,
  layoutStore: AvatarModelLayoutStore | undefined,
  showIfNeeded: (avatarWindow: BrowserWindow) => void,
  pushVisibleArea: (avatarWindow: BrowserWindow) => void,
  onLayoutStateChanged?: (snapshot: AvatarLayoutStateSnapshot) => void
): AvatarPresentationController {
  let state: AvatarPresentationState = {
    currentModelId: null,
    pendingModelId: null,
    currentProfile: DEFAULT_AVATAR_PRESENTATION_PROFILE,
    lastResetBackup: null
  };

  function readWorkAreaForBounds(bounds: AvatarModelWindowBounds) {
    return screen.getDisplayMatching(bounds).workArea;
  }

  function readCurrentWorkArea(avatarWindow: BrowserWindow) {
    return readWorkAreaForBounds(avatarWindow.getBounds());
  }

  function currentLayoutState(): AvatarLayoutStateSnapshot {
    const modelId = state.currentModelId;
    const hasCustomLayout = modelId
      ? Boolean(layoutStore?.has?.(modelId) ?? layoutStore?.readRaw?.(modelId))
      : false;
    const canUndoReset = Boolean(
      modelId && state.lastResetBackup && state.lastResetBackup.modelId === modelId
    );
    return { hasCustomLayout, canUndoReset };
  }

  function emitLayoutState(): void {
    onLayoutStateChanged?.(currentLayoutState());
  }

  function createDefaultProfileBounds(
    currentBounds: AvatarModelWindowBounds,
    nextProfile: AvatarPresentationProfile,
    workArea: { x: number; y: number; width: number; height: number }
  ): AvatarModelWindowBounds {
    const currentBottomCenterX = currentBounds.x + currentBounds.width / 2;
    const currentBottomY = currentBounds.y + currentBounds.height;

    return clampBoundsToWorkArea({
      x: Math.round(currentBottomCenterX - nextProfile.windowWidth / 2),
      y: Math.round(currentBottomY - nextProfile.windowHeight),
      width: nextProfile.windowWidth,
      height: nextProfile.windowHeight
    }, workArea);
  }

  /**
   * 重置位置时把虚拟形象放回当前显示器工作区的右下角安全默认位，保证跑偏到屏外后也能一键找回。
   */
  function createResetAnchorBounds(
    nextProfile: AvatarPresentationProfile,
    workArea: { x: number; y: number; width: number; height: number }
  ): AvatarModelWindowBounds {
    const width = Math.min(nextProfile.windowWidth, workArea.width);
    const height = Math.min(nextProfile.windowHeight, workArea.height);
    return clampBoundsToWorkArea({
      x: workArea.x + workArea.width - width - DEFAULT_WORK_AREA_MARGIN,
      y: workArea.y + workArea.height - height - DEFAULT_WORK_AREA_MARGIN,
      width,
      height
    }, workArea);
  }

  function resolveSavedBoundsForMultiMonitor(
    avatarWindow: BrowserWindow,
    modelId: string
  ): AvatarModelWindowBounds | null {
    if (!layoutStore) {
      return null;
    }
    // 先读原始保存坐标，再匹配对应显示器的 workArea；避免副屏坐标在重启时被初始主屏强行拉回。
    if (layoutStore.readRaw) {
      const rawBounds = layoutStore.readRaw(modelId);
      if (!rawBounds) {
        return null;
      }
      return clampBoundsToWorkArea(rawBounds, readWorkAreaForBounds(rawBounds));
    }
    return layoutStore.read(modelId, readCurrentWorkArea(avatarWindow));
  }

  function applyModelId(
    avatarWindow: BrowserWindow,
    modelId: string,
    input?: { forceDefaultProfile?: boolean; resetToSafeAnchor?: boolean }
  ): void {
    if (!input?.forceDefaultProfile && state.currentModelId === modelId) {
      return;
    }

    const nextProfile = getAvatarPresentationProfile(modelId);
    const currentBounds = avatarWindow.getBounds();
    const currentWorkArea = readWorkAreaForBounds(currentBounds);

    state.currentProfile = nextProfile;
    state.currentModelId = modelId;
    state.pendingModelId = null;
    if (state.lastResetBackup && state.lastResetBackup.modelId !== modelId) {
      state.lastResetBackup = null;
    }

    /**
     * 用户手调后的几何优先于人物默认档案；重置入口会显式要求跳过保存记录并归位到可见安全区。
     */
    const savedBounds = input?.forceDefaultProfile
      ? null
      : resolveSavedBoundsForMultiMonitor(avatarWindow, modelId);
    const nextBounds = savedBounds
      ?? (input?.resetToSafeAnchor
        ? createResetAnchorBounds(nextProfile, currentWorkArea)
        : createDefaultProfileBounds(currentBounds, nextProfile, currentWorkArea));
    avatarWindow.setBounds(nextBounds);

    showIfNeeded(avatarWindow);
    pushVisibleArea(avatarWindow);
    emitLayoutState();
  }

  return {
    currentProfile() {
      return state.currentProfile;
    },
    apply(avatarWindow, payload, input) {
      const profileApplyRequest = readAvatarPresentationProfileApplyRequest(payload);

      if (!profileApplyRequest) {
        return false;
      }

      applyModelId(avatarWindow, profileApplyRequest.modelId, input);
      return true;
    },
    rememberPending(payload) {
      const profileApplyRequest = readAvatarPresentationProfileApplyRequest(payload);

      if (!profileApplyRequest) {
        return false;
      }

      state.pendingModelId = profileApplyRequest.modelId;
      return true;
    },
    applyPending(avatarWindow) {
      if (!state.pendingModelId) {
        return;
      }

      applyModelId(avatarWindow, state.pendingModelId);
    },
    resetCurrentLayout(avatarWindow) {
      if (!state.currentModelId) {
        return false;
      }

      const currentModelId = state.currentModelId;
      const previousBounds = avatarWindow.getBounds();
      const hadCustomLayout = Boolean(
        layoutStore?.has?.(currentModelId) ?? layoutStore?.readRaw?.(currentModelId)
      );
      state.lastResetBackup = {
        modelId: currentModelId,
        bounds: { ...previousBounds },
        hadCustomLayout
      };
      layoutStore?.reset(currentModelId);
      applyModelId(avatarWindow, currentModelId, {
        forceDefaultProfile: true,
        resetToSafeAnchor: true
      });
      return true;
    },
    undoResetLayout(avatarWindow) {
      if (
        !state.currentModelId ||
        !state.lastResetBackup ||
        state.lastResetBackup.modelId !== state.currentModelId
      ) {
        return false;
      }

      const backup = state.lastResetBackup;
      const restoredBounds = clampBoundsToWorkArea(
        backup.bounds,
        readWorkAreaForBounds(backup.bounds)
      );
      state.lastResetBackup = null;
      // 原先没有手调记录时撤销只恢复窗口现场并保持无自定义记录，不把默认布局误落盘为自定义布局。
      if (backup.hadCustomLayout) {
        layoutStore?.save(state.currentModelId, restoredBounds);
      } else {
        layoutStore?.reset(state.currentModelId);
      }
      avatarWindow.setBounds(restoredBounds);
      pushVisibleArea(avatarWindow);
      emitLayoutState();
      return true;
    },
    clearResetBackup() {
      if (!state.lastResetBackup) {
        return;
      }
      state.lastResetBackup = null;
      emitLayoutState();
    },
    getLayoutState() {
      return currentLayoutState();
    },
    reclampToCurrentDisplay(avatarWindow) {
      if (avatarWindow.isDestroyed()) {
        return;
      }
      const currentBounds = avatarWindow.getBounds();
      const workArea = readWorkAreaForBounds(currentBounds);
      // 从高分屏回落到小屏时若窗口尺寸超出当前工作区 90% 上限，临时按比例缩回屏幕内（不覆写持久化记录）。
      const maxWidth = Math.min(
        workArea.width,
        Math.max(state.currentProfile.minWidth, Math.round(workArea.width * 0.9))
      );
      const maxHeight = Math.min(
        workArea.height,
        Math.max(state.currentProfile.minHeight, Math.round(workArea.height * 0.9))
      );
      let candidateBounds = currentBounds;
      if (currentBounds.width > maxWidth || currentBounds.height > maxHeight) {
        const aspectRatio =
          state.currentProfile.windowWidth > 0 && state.currentProfile.windowHeight > 0
            ? state.currentProfile.windowWidth / state.currentProfile.windowHeight
            : currentBounds.width / Math.max(1, currentBounds.height);
        const scale = Math.min(maxWidth / currentBounds.width, maxHeight / currentBounds.height);
        const scaledWidth = Math.min(maxWidth, Math.max(1, Math.round(currentBounds.width * scale)));
        const scaledHeight = Math.min(maxHeight, Math.max(1, Math.round(scaledWidth / aspectRatio)));
        candidateBounds = {
          x: currentBounds.x,
          y: currentBounds.y,
          width: scaledWidth,
          height: scaledHeight
        };
      }
      const clamped = clampBoundsToWorkArea(candidateBounds, workArea);
      if (
        clamped.x !== currentBounds.x ||
        clamped.y !== currentBounds.y ||
        clamped.width !== currentBounds.width ||
        clamped.height !== currentBounds.height
      ) {
        avatarWindow.setBounds(clamped);
      }
      pushVisibleArea(avatarWindow);
    },
    saveCurrentLayout(avatarWindow) {
      if (!avatarWindow || !state.currentModelId) {
        return;
      }

      state.lastResetBackup = null;
      layoutStore?.save(state.currentModelId, avatarWindow.getBounds());
      emitLayoutState();
    },
    reset() {
      state = {
        currentModelId: null,
        pendingModelId: null,
        currentProfile: DEFAULT_AVATAR_PRESENTATION_PROFILE,
        lastResetBackup: null
      };
    }
  };
}
