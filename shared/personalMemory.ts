/** 当前角色的本机记忆。聊天窗口只请求待确认条目。 */
type Item = { id: string; text: string; created_at: string };
type MemorySuggestionItem = Item & { replaces: string | null };
export type MemoryEntry = Item & {
  source: "manual" | "explicit" | "confirmed";
  updated_at: string;
};

export type MemorySnapshot = {
  card_id: string;
  card_name: string;
  revision: string;
  capacity: number;
  recall_enabled: boolean;
  suggestions_enabled: boolean;
  suggestions: MemorySuggestionItem[];
  entries: MemoryEntry[];
};

export type MemoryChange =
  | { action: "add"; text: string }
  | { action: "confirm"; id: string; text?: string }
  | { action: "edit"; id: string; text: string }
  | { action: "dismiss" | "delete"; id: string }
  | { action: "clear"; confirmed: true }
  | { action: "suggestions" | "recall"; enabled: boolean };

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
    !Array.isArray(data.suggestions) ||
    !data.suggestions.every(
      (row) => isItem(row) && (row.replaces === null || typeof row.replaces === "string")
    ) ||
    (!pending &&
      (!Array.isArray(data.entries) ||
        !data.entries.every(
          (row) =>
            isItem(row) &&
            ["manual", "explicit", "confirmed"].includes(row.source) &&
            typeof row.updated_at === "string"
        )))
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
