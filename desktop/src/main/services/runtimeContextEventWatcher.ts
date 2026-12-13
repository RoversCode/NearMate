import {
  createControlSettingsSocket,
  type ControlSettingsSocket,
  type ControlSettingsSocketHandlers
} from "./controlSettingsSocket";
import type { EnvironmentSnapshotService } from "./environmentSnapshotService";
import type { ManagedMaterialAssetStore } from "./managedMaterialAssetStore";
import type {
  MaterialDeliveryFeedbackService,
  MaterialPreflightFailure
} from "./materialDeliveryFeedbackService";
import { createReconnectingControlSocket } from "./reconnectingControlSocket";

export type RuntimeContextEventWatcher = {
  start(): Promise<void>;
  stop(): void;
};

type ControlSocketFactory = (
  url: string,
  handlers: ControlSettingsSocketHandlers
) => ControlSettingsSocket;

export type RuntimeShellActivityStatus = {
  bootstrapReady: boolean;
  activeActivityCount: number;
  ringingReminderCount: number;
};

type CreateRuntimeContextEventWatcherOptions = {
  httpBaseUrl: string;
  environmentSnapshot: Pick<EnvironmentSnapshotService, "captureVoiceSnapshot">;
  managedAssetStore: Pick<ManagedMaterialAssetStore, "release">;
  materialFeedback: Pick<MaterialDeliveryFeedbackService, "notifyMaterialPreflightFailures">;
  onShellStatusChanged?(status: RuntimeShellActivityStatus): void;
  reconnectDelayMs?: number;
  random?: () => number;
  socketFactory?: ControlSocketFactory;
  logger?: Pick<Console, "warn">;
};

/**
 * 创建环境刷新与受管材料资产释放的运行期事件监听器。
 *
 * @param options 控制面地址、两个运行期服务与可注入 socket。
 * @returns 可跟随桌面主进程生命周期启动和停止的监听器。
 */
export function createRuntimeContextEventWatcher(
  options: CreateRuntimeContextEventWatcherOptions
): RuntimeContextEventWatcher {
  const normalizedHttpBaseUrl = options.httpBaseUrl.replace(/\/+$/, "");
  const reconnectDelayMs = options.reconnectDelayMs;
  const random = options.random;
  const socketFactory = options.socketFactory ?? createControlSettingsSocket;
  const logger = options.logger ?? console;
  const shellStatus: RuntimeShellActivityStatus = {
    bootstrapReady: false,
    activeActivityCount: 0,
    ringingReminderCount: 0
  };
  let runtimeInitializationBlocked = false;
  let bootstrapInitialized = false;

  function publishShellStatus(): void {
    const nextReady = bootstrapInitialized && !runtimeInitializationBlocked;
    shellStatus.bootstrapReady = nextReady;
    options.onShellStatusChanged?.({ ...shellStatus });
  }

  function handleSocketMessage(message: string): void {
    let event: unknown;
    try {
      event = JSON.parse(message);
    } catch {
      logger.warn("[companion-main] runtime context event ignored", "invalid_json");
      return;
    }

    if (!isControlEvent(event)) {
      return;
    }
    if (event.type === "bootstrap.status_changed") {
      if (event.payload && typeof event.payload === "object" && !Array.isArray(event.payload)) {
        const isInitialized = (event.payload as { is_initialized?: unknown }).is_initialized;
        if (typeof isInitialized === "boolean") {
          bootstrapInitialized = isInitialized;
          publishShellStatus();
        }
      }
      return;
    }
    if (event.type === "runtime.initialization_changed") {
      if (event.payload && typeof event.payload === "object" && !Array.isArray(event.payload)) {
        const initState = (event.payload as { state?: unknown }).state;
        if (initState === "initializing" || initState === "failed") {
          runtimeInitializationBlocked = true;
          publishShellStatus();
        } else if (initState === "ready" || initState === "idle") {
          runtimeInitializationBlocked = false;
          publishShellStatus();
        }
      }
      return;
    }
    if (event.type === "activities.snapshot_changed") {
      if (event.payload && typeof event.payload === "object" && !Array.isArray(event.payload)) {
        const active = (event.payload as { active?: unknown }).active;
        if (Array.isArray(active)) {
          shellStatus.activeActivityCount = active.length;
          publishShellStatus();
        }
      }
      return;
    }
    if (event.type === "reminders.snapshot_changed") {
      if (event.payload && typeof event.payload === "object" && !Array.isArray(event.payload)) {
        const active = (event.payload as { active?: unknown }).active;
        if (Array.isArray(active)) {
          shellStatus.ringingReminderCount = active.filter(
            item => item && typeof item === "object" && (item as { state?: unknown }).state === "ringing"
          ).length;
          publishShellStatus();
        }
      }
      return;
    }
    if (event.type === "environment.snapshot_requested") {
      const metadata = readEnvironmentSnapshotMetadata(event.payload);
      if (metadata !== null) {
        void options.environmentSnapshot.captureVoiceSnapshot(metadata);
      }
      return;
    }
    if (event.type === "materials.preflight_failed") {
      const failures = readPreflightFailures(event.payload);
      if (failures.length > 0) {
        options.materialFeedback.notifyMaterialPreflightFailures(failures);
      }
      return;
    }
    if (event.type !== "materials.assets_released") {
      return;
    }

    const managedAssetIds = readManagedAssetIds(event.payload);
    void Promise.all(managedAssetIds.map(id => options.managedAssetStore.release(id))).catch(error => {
      logger.warn("[companion-main] managed material asset release failed", error);
    });
  }

  const controlConnection = createReconnectingControlSocket({
    url: resolveControlWebSocketUrl(normalizedHttpBaseUrl),
    socketFactory,
    onMessage: handleSocketMessage,
    onDisconnect: () => {
      // 控制通道断开后旧的活跃后台工作与响铃计数已失真，清零避免 Backend 崩溃后误拦托盘退出。
      if (shellStatus.activeActivityCount !== 0 || shellStatus.ringingReminderCount !== 0) {
        shellStatus.activeActivityCount = 0;
        shellStatus.ringingReminderCount = 0;
        publishShellStatus();
      }
    },
    reconnectDelayMs,
    random,
    logger,
    logName: "[companion-main] runtime context"
  });

  return {
    async start(): Promise<void> {
      controlConnection.start();
    },

    stop(): void {
      controlConnection.stop();
    }
  };
}

function readEnvironmentSnapshotMetadata(payload: unknown): {
  request_id: string;
  turn_id: string;
  reason: "voice_turn_started";
} | null {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    return null;
  }
  const candidate = payload as Record<string, unknown>;
  if (typeof candidate.request_id !== "string" || !candidate.request_id.trim()
    || typeof candidate.turn_id !== "string" || !candidate.turn_id.trim()
    || candidate.reason !== "voice_turn_started") {
    return null;
  }
  return {
    request_id: candidate.request_id.trim(),
    turn_id: candidate.turn_id.trim(),
    reason: "voice_turn_started"
  };
}

function readPreflightFailures(payload: unknown): MaterialPreflightFailure[] {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    return [];
  }
  const items = (payload as { items?: unknown }).items;
  if (!Array.isArray(items)) {
    return [];
  }
  return items.flatMap(item => {
    if (!item || typeof item !== "object" || Array.isArray(item)) {
      return [];
    }
    const candidate = item as Record<string, unknown>;
    if (typeof candidate.material_id !== "string" || !candidate.material_id.trim()
      || typeof candidate.display_name !== "string" || !candidate.display_name.trim()
      || typeof candidate.reason !== "string" || !candidate.reason.trim()) {
      return [];
    }
    return [{
      materialId: candidate.material_id.trim(),
      displayName: candidate.display_name.trim(),
      reason: candidate.reason.trim()
    }];
  });
}

function isControlEvent(payload: unknown): payload is { type: string; payload?: unknown } {
  return Boolean(payload) && typeof payload === "object" && !Array.isArray(payload)
    && typeof (payload as { type?: unknown }).type === "string";
}

function readManagedAssetIds(payload: unknown): string[] {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    return [];
  }
  const ids = (payload as { managed_asset_ids?: unknown }).managed_asset_ids;
  return Array.isArray(ids)
    ? ids.filter((id): id is string => typeof id === "string" && Boolean(id.trim())).map(id => id.trim())
    : [];
}

function resolveControlWebSocketUrl(httpBaseUrl: string): string {
  const url = new URL(httpBaseUrl);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  url.pathname = "/ws/control";
  url.search = "";
  url.hash = "";
  return url.toString();
}
