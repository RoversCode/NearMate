export type StreamVoxModelOption = {
  value: string;
  label: string;
};

export const BREEZE_ORIGINAL = "breeze-tts-2-gguf";
export const BREEZE_REALTIME = "breeze-tts-2-realtime-apple";
export const realtimeOption: StreamVoxModelOption = {
  value: BREEZE_REALTIME,
  label: "StreamVox 24k 实时版（源自 Breeze TTS 2）"
};

export function isBreezeModel(id: string): boolean {
  return id === BREEZE_ORIGINAL || id === BREEZE_REALTIME;
}

export function requiresNonCommercialUse(id: string): boolean {
  return isBreezeModel(id) || id === "s2-pro-4b-gguf";
}

/** 本地语音模型的友好展示名，与 Backend 发行目录保持一致。 */
export const streamVoxModelOptions: StreamVoxModelOption[] = [
  { value: "qwen3-tts-clone-0.6b-gguf", label: "Qwen3-TTS 0.6B" },
  { value: "qwen3-tts-clone-1.7b-gguf", label: "Qwen3-TTS 1.7B" },
  { value: "s2-pro-4b-gguf", label: "S2-Pro" },
  { value: "voxcpm2-gguf", label: "VoxCPM2" },
  { value: "moss-tts-nano-onnx", label: "MOSS" },
  { value: BREEZE_ORIGINAL, label: "Breeze TTS 2" }
];

const MODEL_LABEL_BY_ID = new Map(
  [...streamVoxModelOptions, realtimeOption].map((option) => [option.value, option.label])
);

/**
 * 把内部模型编号映射为用户易懂的展示名称。
 *
 * Args:
 *   modelId: StreamVox 内部模型编号。
 *
 * Returns:
 *   对应的模型友好名；未知型号时安全回退原值。
 */
export function getStreamVoxModelDisplayName(modelId: string): string {
  return MODEL_LABEL_BY_ID.get(modelId) ?? modelId;
}
