import { type CharacterCardPayload, type CharacterCardsPayload } from "../api/contracts/characterCards";
import { type LlmConfig, type SupportedLlmModelsResponse } from "../api/contracts/llm";
import { type LogRow } from "../api/contracts/records";
import { type ConsoleSettings } from "../api/contracts/settings";
import { type ShortcutStatusPayload } from "../api/contracts/shortcutStatus";
import { type StreamVoxRuntimeState } from "../api/contracts/streamvox";
import { type WakeResponseConfig } from "../api/contracts/wakeResponse";

export type ConsoleSectionId = "settings" | "tasks" | "skills" | "usage" | "character-cards" | "streamvox" | "logs";
export type TaskView = "activities" | "reminders";

export type ConsoleSection = {
  id: ConsoleSectionId;
  label: string;
};

export type ConsoleData = {
  settings: ConsoleSettings | null;
  shortcutStatus: ShortcutStatusPayload | null;
  llmConfig: LlmConfig | null;
  supportedLlmModels: SupportedLlmModelsResponse | null;
  characterCards: CharacterCardsPayload | null;
  activeCharacterCard: CharacterCardPayload | null;
  streamVoxRuntime: StreamVoxRuntimeState | null;
  /** 标识当前 wakeResponseConfig 明确归属的角色卡编号；未就绪或读取失败时为 null，防止跨卡串数据。 */
  wakeResponseCardId: string | null;
  wakeResponseConfig: WakeResponseConfig;
  logs: LogRow[];
};

export type ConsoleLoadState = {
  status: "loading" | "ready" | "failed";
  errorMessage: string | null;
};

export type ControlConnectionState = "connected" | "reconnecting";

export const consoleSections: ConsoleSection[] = [
  {
    id: "settings",
    label: "设置"
  },
  {
    id: "tasks",
    label: "任务"
  },
  {
    id: "skills",
    label: "技能库"
  },
  {
    id: "usage",
    label: "用量统计"
  },
  {
    id: "character-cards",
    label: "角色卡"
  },
  {
    id: "streamvox",
    label: "语音与音色"
  },
  {
    id: "logs",
    label: "运行日志"
  }
];

export const initialConsoleData: ConsoleData = {
  settings: null,
  shortcutStatus: null,
  llmConfig: null,
  supportedLlmModels: null,
  characterCards: null,
  activeCharacterCard: null,
  streamVoxRuntime: null,
  wakeResponseCardId: null,
  wakeResponseConfig: {
    buckets: {
      morning: [],
      afternoon: [],
      evening: [],
      night: []
    }
  },
  logs: []
};
