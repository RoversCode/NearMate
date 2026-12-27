import { fetchJsonWithInit, postJson } from "../httpClient";

export type TurnModel = "smart_turn" | "voxturn";
export type TurnStatus = {
  supported: boolean;
  active: TurnModel;
  selected: TurnModel;
  cached: boolean;
  phase: "preparing" | "ready" | "paused" | "error";
  size_mb: number;
  message: string;
  last_decision: { model: TurnModel; elapsed_ms: number } | null;
  last_unavailable?: boolean;
  last_vox_wait_ms?: number | null;
};

const path = "/api/settings/turn-detection";

function isModel(value: unknown): value is TurnModel {
  return value === "smart_turn" || value === "voxturn";
}

function decode(payload: unknown): TurnStatus {
  const data = payload as Partial<TurnStatus> | null;
  if (
    !data ||
    typeof data.supported !== "boolean" ||
    typeof data.cached !== "boolean" ||
    !isModel(data.selected) ||
    !isModel(data.active) ||
    !data.phase ||
    !["ready", "preparing", "paused", "error"].includes(data.phase) ||
    (data.phase === "paused" && (data.active !== "smart_turn" || data.selected !== "voxturn")) ||
    typeof data.message !== "string" ||
    !Number.isFinite(data.size_mb) ||
    (data.last_unavailable !== undefined && typeof data.last_unavailable !== "boolean") ||
    (data.last_unavailable && data.last_decision !== null) ||
    (data.last_vox_wait_ms != null &&
      (!Number.isFinite(data.last_vox_wait_ms) || data.last_vox_wait_ms < 0 ||
        (!data.last_unavailable && (data.last_decision?.model !== "smart_turn" ||
          data.last_vox_wait_ms > data.last_decision.elapsed_ms)))) ||
    (data.last_decision !== null &&
      (!isModel(data.last_decision?.model) || !Number.isFinite(data.last_decision?.elapsed_ms)))
  ) {
    throw new Error("轮次判断状态不完整");
  }
  return data as TurnStatus;
}

export async function fetchTurnStatus(baseUrl: string, signal: AbortSignal) {
  return decode(await fetchJsonWithInit(baseUrl, path, { signal, cache: "no-store" }, "无法读取接话模型"));
}

export async function selectTurnModel(baseUrl: string, model: TurnModel, download: boolean) {
  return decode(await postJson(baseUrl, path, { model, download }, "无法切换接话模型"));
}
