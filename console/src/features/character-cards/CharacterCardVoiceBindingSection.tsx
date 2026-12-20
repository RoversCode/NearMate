import { type ChangeEvent, useState } from "react";

import type { CharacterCard, CharacterVoiceMatchStatus } from "../../api/contracts/characterCards";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Select } from "@/components/ui/select";

import { CharacterField, FieldGroup, FileField, TextAreaField, TextField } from "./CharacterCardFields";
import { formatVoiceCaptionTiming } from "./characterCardFormat";
import { streamVoxModelOptions } from "../streamvox/streamVoxModelOptions";
import type { TextFieldPath } from "./characterCardDraft";

/**
 * 渲染角色卡语音绑定编辑区。
 *
 * Args:
 *   card: 当前草稿角色卡。
 *   isBusy: 是否正在保存或应用。
 *   seedText: 随机种子原始输入草稿。
 *   seedError: 随机种子本地校验错误。
 *   inferenceOptionsText: 高级推理参数 JSON 原始草稿。
 *   inferenceOptionsError: 推理参数 JSON 本地校验错误。
 *   onTextChange: 字段更新回调。
 *   onSeedTextChange: 随机种子文本变化回调。
 *   onVoiceReferenceSelected: 选择参考音频后的处理函数。
 *   onVoiceCaptionCalibration: 测算字幕语速动作。
 *   onInferenceOptionsChange: 推理参数 JSON 更新回调。
 *   uploadMessage: 参考音频上传提示。
 *   calibrationMessage: 字幕语速校准提示。
 *   voiceReferenceDisplayName: 当前参考音频展示名。
 *   voiceMatchStatus: 当前语音匹配状态。
 *
 * Returns:
 *   语音模型绑定、参考音频与折叠的高级推理参数编辑器。
 */
export function VoiceBindingSectionEditor({
  card,
  isBusy,
  seedText,
  seedError,
  inferenceOptionsText,
  inferenceOptionsError,
  onTextChange,
  onSeedTextChange,
  onVoiceReferenceSelected,
  onVoiceCaptionCalibration,
  onInferenceOptionsChange,
  uploadMessage,
  calibrationMessage,
  voiceReferenceDisplayName,
  voiceMatchStatus
}: {
  card: CharacterCard;
  isBusy: boolean;
  seedText: string;
  seedError: string | null;
  inferenceOptionsText: string;
  inferenceOptionsError: string | null;
  onTextChange: (path: TextFieldPath, value: string) => void;
  onSeedTextChange: (value: string) => void;
  onVoiceReferenceSelected?: (audioFile: File) => Promise<void>;
  onVoiceCaptionCalibration?: () => Promise<void>;
  onInferenceOptionsChange: (value: string) => void;
  uploadMessage: string | null;
  calibrationMessage: string | null;
  voiceReferenceDisplayName: string | null;
  voiceMatchStatus: CharacterVoiceMatchStatus | null;
}): JSX.Element {
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const hasAdvancedError = seedError !== null || inferenceOptionsError !== null;

  async function handleAudioFileChanged(event: ChangeEvent<HTMLInputElement>): Promise<void> {
    const input = event.currentTarget;
    const audioFile = input.files?.[0] ?? null;
    if (audioFile === null || onVoiceReferenceSelected === undefined) {
      return;
    }

    await onVoiceReferenceSelected(audioFile);
    input.value = "";
  }

  return (
    <FieldGroup title="角色语音绑定">
      <CharacterField
        description="角色期望使用的本机语音模型。切换角色卡不会自动切换模型，需要点击「应用此角色语音」。"
        title="语音模型"
      >
        <Select
          aria-label="语音模型"
          disabled={isBusy}
          onChange={(event) => onTextChange("meta.voice_binding.streamvox_model", event.target.value)}
          value={card.meta.voice_binding.streamvox_model}
        >
          {streamVoxModelOptions.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </Select>
      </CharacterField>
      <TextField
        description="该模型下的音色标识名。不同模型下的同名音色互相独立。"
        label="音色名称"
        onChange={(value) => onTextChange("meta.voice_binding.role_name", value)}
        value={card.meta.voice_binding.role_name}
      />
      <FileField
        accept="audio/*"
        currentPath={card.meta.voice_binding.reference_audio_path}
        description="上传新的参考音频后会先写入当前草稿，保存当前卡后生效。"
        disabled={isBusy || onVoiceReferenceSelected === undefined}
        displayName={voiceReferenceDisplayName}
        label="上传参考音频"
        onChange={handleAudioFileChanged}
      />
      <TextAreaField
        description="参考音频里说出的逐字内容；修改后需要重新保存并应用角色语音。"
        label="参考音频对应文本"
        onChange={(value) => onTextChange("meta.voice_binding.prompt_text", value)}
        value={card.meta.voice_binding.prompt_text}
      />
      <details
        className="rounded-lg border bg-muted/20 p-4"
        onToggle={(event) => setAdvancedOpen(event.currentTarget.open)}
        open={advancedOpen || hasAdvancedError}
      >
        <summary className="cursor-pointer text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          高级语音参数（可选）
        </summary>
        <div className="mt-4 space-y-4">
          <div className="space-y-1.5">
            <TextField
              description="固定采样随机种子（非负整数）；留空则使用模型默认采样。"
              label="随机种子（可选）"
              onChange={onSeedTextChange}
              value={seedText}
            />
            {seedError !== null ? (
              <p className="text-xs font-medium text-destructive" role="alert">{seedError}</p>
            ) : null}
          </div>
          <div className="space-y-1.5">
            <TextAreaField
              description={card.meta.voice_binding.streamvox_model === "breeze-tts-2-gguf"
                ? 'Breeze TTS 2 可使用 instruction 控制语气，例如 {"instruction":"放慢语速，温和地说话"}。'
                : '模型专属推理参数，使用 JSON 对象，例如 {"language":"chinese","icl":false}。'}
              label="模型专属推理参数（JSON）"
              onChange={onInferenceOptionsChange}
              value={inferenceOptionsText}
            />
            {inferenceOptionsError !== null ? (
              <p className="text-xs font-medium text-destructive" role="alert">{inferenceOptionsError}</p>
            ) : null}
          </div>
        </div>
      </details>
      <div className="flex flex-wrap items-center gap-3">
        <Button
          disabled={isBusy || onVoiceCaptionCalibration === undefined}
          onClick={() => void onVoiceCaptionCalibration?.()}
          type="button"
          variant="outline"
        >
          测算字幕语速
        </Button>
        <p className="text-sm text-muted-foreground">{formatVoiceCaptionTiming(card.meta.voice_binding.caption_timing)}</p>
      </div>
      <VoiceStatusBadge status={voiceMatchStatus} />
      {uploadMessage !== null ? <InlineBanner message={uploadMessage} tone="success" /> : null}
      {calibrationMessage !== null ? <InlineBanner message={calibrationMessage} tone="success" /> : null}
    </FieldGroup>
  );
}

/**
 * 渲染语音匹配状态徽标与说明。
 *
 * Args:
 *   status: 当前语音匹配状态；为 null 时不渲染。
 *
 * Returns:
 *   语义统一的徽标；无状态返回 null。
 */
function VoiceStatusBadge({ status }: { status: CharacterVoiceMatchStatus | null }): JSX.Element | null {
  if (status === null) {
    return null;
  }
  const metaByStatus: Record<
    CharacterVoiceMatchStatus,
    { label: string; variant: "success" | "warning" | "destructive" }
  > = {
    matched: { label: "语音已匹配", variant: "success" },
    mismatched: { label: "当前语音不是此角色音色", variant: "warning" },
    missing_role: { label: "当前模型缺少此角色音色", variant: "warning" },
    missing_assets: { label: "缺少注册音色所需资产", variant: "destructive" },
    runtime_unavailable: { label: "语音服务当前不可用", variant: "destructive" }
  };
  const meta = metaByStatus[status];
  return (
    <div>
      <Badge variant={meta.variant}>{meta.label}</Badge>
    </div>
  );
}
