/** 角色记忆。聊天窗口只请求建议和状态，关心内容需要单独领取。 */
type Item = { id: string; text: string; created_at: string };
export type MemoryKind = "profile" | "event" | "interaction";
export type MemoryStatus = "active" | "planned" | "ongoing" | "completed" | "cancelled" | "unknown";
export type MemoryDetails = {
  kind: MemoryKind;
  topic: string;
  scope: string;
  important: boolean;
  global_scope: boolean;
  status: MemoryStatus;
  event_date: string | null;
  follow_up: boolean;
};
export const kindLabels = { profile: "背景与偏好", event: "事件", interaction: "相处方式" };
export const statusLabels = {
  active: "已记录",
  planned: "计划中",
  ongoing: "进行中",
  completed: "已完成",
  cancelled: "已取消",
  unknown: "结果未知"
};
export const memoryDefaults: MemoryDetails = {
  kind: "profile",
  topic: "",
  scope: "",
  important: false,
  global_scope: false,
  status: "active",
  event_date: null,
  follow_up: false
};
export function detailsOf(entry: Partial<MemoryDetails>): MemoryDetails {
  const { kind, topic, scope, important, global_scope, status, event_date, follow_up } = {
    ...memoryDefaults,
    ...entry
  };
  return { kind, topic, scope, important, global_scope, status, event_date, follow_up };
}

export function localDay() {
  const date = new Date();
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}
export function detailLabel(value: Partial<MemoryDetails>, avoid = false) {
  const row = detailsOf(value);
  const status =
    row.status === "planned" && row.event_date && row.event_date < localDay() ? "unknown" : row.status;
  return [
    row.important && "重要经历",
    row.kind === "event" ? statusLabels[status] : kindLabels[row.kind],
    row.event_date,
    row.scope && "仅限" + row.scope,
    row.global_scope && "所有对话",
    avoid ? "不主动追问" : row.follow_up ? "允许跟进" : ""
  ]
    .filter(Boolean)
    .join(" · ");
}

type MemorySuggestionItem = Item & {
  replaces: string | null;
  replaces_details?: MemoryDetails | null;
  details?: MemoryDetails;
  evidence?: string[];
  origin?: "local" | "online" | "reflection";
  operation?: "add" | "transition" | "correct";
  avoid_asking?: boolean;
};
export type MemoryEntry = Item &
  Partial<MemoryDetails> & {
    source: "manual" | "explicit" | "confirmed";
    updated_at: string;
    observed_on?: string;
    pinned?: boolean;
    avoid_asking?: boolean;
    contacted_at?: string;
    previous?: { text: string; until: string }[];
    source_ids?: string[];
  };
type Learning = {
  phase: "idle" | "unavailable" | "working" | "retry" | "error" | "waiting";
  queued: number;
  requests: number;
  skipped: number;
  last: string;
  review_pending?: boolean;
};
export type Care = { id: string; topic: string; question: string };
export type MemorySnapshot = {
  card_id: string;
  card_name: string;
  revision: string;
  capacity: number;
  recall_enabled: boolean;
  suggestions_enabled: boolean;
  online_enabled?: boolean;
  reminder_sync_enabled?: boolean;
  proactive_enabled?: boolean;
  consolidation_enabled?: boolean;
  model?: "flash";
  learning?: Learning;
  care?: Care | null;
  care_available?: boolean;
  care_paused?: boolean;
  semantic?: {
    phase: "off" | "standby" | "preparing" | "ready" | "error";
    backend: "mlx" | "cuda" | "int8";
    size_mb: number;
    progress: string;
  };
  suggestions: MemorySuggestionItem[];
  entries: MemoryEntry[];
};

export function learningDelay(snapshot: MemorySnapshot | null) {
  if (!snapshot?.online_enabled || !snapshot.suggestions_enabled) return null;
  switch (snapshot.learning?.phase) {
    case "working":
      return 1500;
    case "waiting":
      return 5000;
    case "retry":
      return 10000;
    default:
      return snapshot.learning?.review_pending ? 15000 : null;
  }
}

export type MemoryChange =
  | { action: "add"; text: string; details?: MemoryDetails }
  | { action: "confirm"; id: string; text?: string; details?: MemoryDetails }
  | { action: "edit"; id: string; text: string; details?: MemoryDetails }
  | { action: "dismiss" | "delete"; id: string }
  | { action: "clear"; confirmed: true }
  | {
      action:
        | "suggestions"
        | "recall"
        | "semantic"
        | "online"
        | "reminder_sync"
        | "consolidation"
        | "proactive";
      enabled: boolean;
    }
  | { action: "pin" | "follow_up"; id: string; enabled: boolean }
  | { action: "analyze" | "consolidate" | "check_in" };

function optionalFlag(value: unknown) {
  return value === undefined || typeof value === "boolean";
}
function isDetails(row: Partial<MemoryDetails> | null | undefined) {
  return (
    !!row &&
    !!row.kind &&
    Object.hasOwn(kindLabels, row.kind) &&
    !!row.status &&
    Object.hasOwn(statusLabels, row.status) &&
    typeof row.topic === "string" &&
    typeof row.scope === "string" &&
    typeof row.important === "boolean" &&
    typeof row.global_scope === "boolean" &&
    typeof row.follow_up === "boolean" &&
    (!row.follow_up || (row.kind === "event" && ["planned", "ongoing"].includes(row.status))) &&
    (row.event_date === null ||
      (typeof row.event_date === "string" && /^\d{4}-\d{2}-\d{2}$/.test(row.event_date)))
  );
}
function validSuggestion(row: MemorySuggestionItem) {
  return (
    isItem(row) &&
    (row.replaces === null || typeof row.replaces === "string") &&
    optionalFlag(row.avoid_asking) &&
    (row.details === undefined || isDetails(row.details)) &&
    (row.replaces_details == null || isDetails(row.replaces_details)) &&
    (row.origin === undefined || ["local", "online", "reflection"].includes(row.origin)) &&
    (row.evidence === undefined ||
      (Array.isArray(row.evidence) && row.evidence.every((x) => typeof x === "string")))
  );
}
function validEntry(row: MemoryEntry) {
  return (
    isItem(row) &&
    ["manual", "explicit", "confirmed"].includes(row.source) &&
    typeof row.updated_at === "string" &&
    Number.isFinite(Date.parse(row.updated_at)) &&
    optionalFlag(row.pinned) &&
    optionalFlag(row.avoid_asking) &&
    (row.kind === undefined || isDetails(row)) &&
    (row.source_ids === undefined ||
      (Array.isArray(row.source_ids) && row.source_ids.every((id) => typeof id === "string"))) &&
    (row.previous === undefined ||
      (Array.isArray(row.previous) &&
        row.previous.every((x) => x && typeof x.text === "string" && typeof x.until === "string")))
  );
}
function validLayered(data: Partial<MemorySnapshot>) {
  const { learning, care } = data;
  return (
    [
      data.online_enabled,
      data.reminder_sync_enabled,
      data.proactive_enabled,
      data.consolidation_enabled,
      data.care_available,
      data.care_paused
    ].every(optionalFlag) &&
    (data.model === undefined || data.model === "flash") &&
    (learning === undefined ||
      (learning &&
        ["idle", "working", "waiting", "retry", "error", "unavailable"].includes(learning.phase) &&
        [learning.queued, learning.requests, learning.skipped].every((x) => Number.isInteger(x) && x >= 0) &&
        optionalFlag(learning.review_pending))) &&
    (care == null ||
      (data.proactive_enabled === true &&
        data.recall_enabled === true &&
        typeof care.id === "string" &&
        typeof care.topic === "string" &&
        typeof care.question === "string"))
  );
}

export class MemoryRequestError extends Error {
  constructor(
    message: string,
    readonly status: number
  ) {
    super(message);
  }
}

function isItem(value: unknown): value is Item {
  if (!value || typeof value !== "object") return false;
  const item = value as Partial<Item>;
  return (
    typeof item.id === "string" &&
    !!item.id &&
    typeof item.text === "string" &&
    typeof item.created_at === "string"
  );
}

function snapshot(value: unknown, pending: boolean): MemorySnapshot {
  const data = value as Partial<MemorySnapshot> | null;
  if (
    !data ||
    typeof data.card_id !== "string" ||
    !data.card_id ||
    typeof data.card_name !== "string" ||
    typeof data.revision !== "string" ||
    !data.revision ||
    typeof data.capacity !== "number" ||
    typeof data.recall_enabled !== "boolean" ||
    typeof data.suggestions_enabled !== "boolean" ||
    (data.semantic !== undefined &&
      (!data.semantic ||
        !["off", "standby", "preparing", "ready", "error"].includes(data.semantic.phase) ||
        !["mlx", "cuda", "int8"].includes(data.semantic.backend) ||
        !Number.isFinite(data.semantic.size_mb) ||
        typeof data.semantic.progress !== "string")) ||
    !Array.isArray(data.suggestions) ||
    !validLayered(data) ||
    !data.suggestions.every(validSuggestion) ||
    (!pending && (!Array.isArray(data.entries) || !data.entries.every(validEntry)))
  ) {
    throw new MemoryRequestError("收到的记忆列表不完整，请刷新后再试。", 0);
  }
  return { ...data, entries: pending ? [] : data.entries } as MemorySnapshot;
}

export async function requestMemory(
  baseUrl: string,
  options: {
    pendingOnly?: boolean;
    write?: { current: MemorySnapshot; change: MemoryChange };
    signal?: AbortSignal;
  } = {}
): Promise<MemorySnapshot> {
  const { pendingOnly = false, write, signal } = options;
  const url = baseUrl.replace(/\/$/, "") + "/api/personal-memory" + (pendingOnly ? "?pending_only=true" : "");
  const init: RequestInit = { cache: "no-store", signal };
  if (write) {
    init.method = "POST";
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify({
      card_id: write.current.card_id,
      revision: write.current.revision,
      ...write.change
    });
  }
  const response = await fetch(url, init);
  const payload: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = (payload as { detail?: unknown } | null)?.detail;
    throw new MemoryRequestError(
      typeof detail === "string" ? detail : "操作未完成，请刷新后再试。",
      response.status
    );
  }
  return snapshot(payload, pendingOnly);
}

export function memoryErrorMessage(error: unknown): string {
  return error instanceof MemoryRequestError ? error.message : "暂时无法连接本地记忆服务。";
}
