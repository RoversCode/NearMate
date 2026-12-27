import { type ChangeEvent, useEffect, useState } from "react";

import { isMac } from "../../../../shared/platformDefaults";
import type { CharacterCard, CharacterVoiceMatchStatus } from "../../api/contracts/characterCards";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Select } from "@/components/ui/select";

import { CharacterField, FieldGroup, FileField, TextAreaField, TextField } from "./CharacterCardFields";
import { formatVoiceCaptionTiming } from "./characterCardFormat";
import { fetchTtsModels } from "../../api/services/bootstrap";
import { BREEZE_ORIGINAL, BREEZE_REALTIME, isBreezeModel, realtimeOption, streamVoxModelOptions } from "../streamvox/streamVoxModelOptions";
import { parseVoiceInferenceOptionsText, type TextFieldPath } from "./characterCardDraft";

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
  baseUrl,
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
  baseUrl?: string;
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
  const [hasRealtime, setHasRealtime] = useState(false);
  useEffect(() => {
    // navigator.platform cannot distinguish Apple Silicon from Intel or check the Metal feature set.
    setHasRealtime(false);
    if (baseUrl === undefined) return;
    let current = true;
    void fetchTtsModels(baseUrl).then(catalog => {
      if (current) setHasRealtime(catalog.models.some(m => m.model_id === BREEZE_REALTIME && m.download_available));
    }).catch(() => { if (current) setHasRealtime(false); });
    return () => { current = false; };
  }, [baseUrl]);
  const hasAdvancedError = seedError !== null || inferenceOptionsError !== null;

  const isMoss = card.meta.voice_binding.streamvox_model === "moss-tts-nano-onnx";
  const mossOptions = isMoss ? parseVoiceInferenceOptionsText(inferenceOptionsText).value : null;
  const budget = mossOptions?.max_length;

  const allowEndGuard = mossOptions !== null && (mossOptions.mode ?? 0) === 0 && mossOptions.do_sample !== false;

  function changeEndGuard(value: string): void {
    if (mossOptions === null || (value === "on" && !allowEndGuard)) return;
    const next = { ...mossOptions };
    if (value === "default") {
      delete next.end_guard;
    } else {
      next.end_guard = value === "on";
    }
    onInferenceOptionsChange(JSON.stringify(next, null, 2));
  }

  function changeMossSegmentation(value: string): void {
    if (mossOptions === null || (value !== "50" && value !== "default")) return;
    const next = { ...mossOptions };
    if (value === "default") {
      delete next.max_length;
    } else {
      next.max_length = 50;
    }
    onInferenceOptionsChange(JSON.stringify(next, null, 2));
  }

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
          {hasRealtime || card.meta.voice_binding.streamvox_model === BREEZE_REALTIME ? (
            <option value={realtimeOption.value} disabled={!hasRealtime}>{realtimeOption.label}</option>
          ) : null}
          {streamVoxModelOptions.map((option) => (
            <option key={option.value} value={option.value}>
              {hasRealtime && option.value === BREEZE_ORIGINAL ? "StreamVox 24k 原版（源自 Breeze TTS 2）" : option.label}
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
          {isMoss ? (
            <CharacterField
              title="MOSS 长句分段"
              description="遇到长句漏读或后半句音色变化时，可试用较短分段。文字会全部保留，停顿和语气可能变化。"
            >
              <Select
                aria-label="MOSS 长句分段"
                disabled={isBusy || mossOptions === null}
                onChange={(event) => changeMossSegmentation(event.target.value)}
                value={budget == null ? "default" : budget === 50 ? "50" : "custom"}
              >
                <option value="default">模型默认（80 个词元）</option>
                <option value="50">较短分段（50 个词元）</option>
                {budget != null && budget !== 50 ? <option value="custom">自定义（见下方 JSON）</option> : null}
              </Select>
            </CharacterField>
          ) : null}
          {isMoss && (isMac || mossOptions?.end_guard != null) ? (
            <CharacterField
              title="MOSS 结束保护"
              description="在 Mac 原生音色克隆中减少过早停句和长拖尾。可能改变句尾停顿，仅在开启采样时可用。"
            >
              <Select
                aria-label="MOSS 结束保护"
                disabled={isBusy || mossOptions === null}
                onChange={(event) => changeEndGuard(event.target.value)}
                value={mossOptions?.end_guard == null ? "default" : mossOptions.end_guard ? "on" : "off"}
              >
                <option value="default">跟随模型设置</option>
                <option value="on" disabled={!isMac || !allowEndGuard}>开启保护</option>
                <option value="off">原始结束采样</option>
              </Select>
            </CharacterField>
          ) : null}
          <div className="space-y-1.5">
            <TextAreaField
              description={isMoss
                ? 'MOSS 会根据标点和词元数分段。mode 为 0 时克隆音色，1 时续说参考录音。留空使用默认值。'
                : isBreezeModel(card.meta.voice_binding.streamvox_model)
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
