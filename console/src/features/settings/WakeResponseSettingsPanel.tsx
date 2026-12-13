import { useEffect, useRef, useState } from "react";

import type { WakeResponseConfig, WakeResponseGeneratedTexts, WakeResponseItem } from "../../api/contracts/wakeResponse";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Input } from "@/components/ui/input";
import { useWakeResponseDraft } from "./useWakeResponseDraft";

type WakeResponseSettingsPanelProps = {
  cardId: string;
  config: WakeResponseConfig;
  generationEnabled?: boolean;
  isBusy: boolean;
  /** 向外汇报当前唤醒回复是否存在尚未保存的草稿编辑。 */
  onDirtyChange?: (dirty: boolean) => void;
  /** 父组件递增此版本号时立即放弃未保存草稿、回到已保存基线并清零脏状态。 */
  resetVersion?: number;
  onGenerate: (cardId: string) => Promise<WakeResponseGeneratedTexts>;
  onDeleteSavedItem: (cardId: string, itemId: string) => Promise<void>;
  onSynthesize: (cardId: string, itemId: string, bucket: string, text: string) => Promise<WakeResponseItem>;
  onSave: (cardId: string, config: WakeResponseConfig) => Promise<WakeResponseConfig>;
};

const bucketLabels = {
  morning: "早晨",
  afternoon: "午后",
  evening: "晚上",
  night: "深夜"
} as const;

const bucketIds = ["morning", "afternoon", "evening", "night"] as const;

/**
 * 渲染唤醒回复设置面板，支持可控单音频试听（再按即停）、明确执行中/成功反馈与已保存条目删除确认。
 *
 * Args:
 *   config: 后端当前唤醒回复配置。
 *   generationEnabled: 角色文案生成能力是否启用。
 *   isBusy: 外层保存或生成是否进行中。
 *   onDirtyChange: 未保存草稿状态变化回调。
 *   resetVersion: 外部触发草稿还原的递增版本号。
 *   onGenerate: 基于当前角色卡生成四时段短句。
 *   onDeleteSavedItem: 立即删除后端已保存短句。
 *   onSynthesize: 合成指定短句并立即保存该行。
 *   onSave: 保存草稿并自动合成缺失音频。
 *
 * Returns:
 *   可编辑四时段唤醒回复的 React 节点。
 */
export function WakeResponseSettingsPanel({
  cardId,
  config,
  generationEnabled = true,
  isBusy,
  onDirtyChange,
  resetVersion,
  onGenerate,
  onDeleteSavedItem,
  onSynthesize,
  onSave
}: WakeResponseSettingsPanelProps): JSX.Element {
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [deleteDialogError, setDeleteDialogError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [busyItemId, setBusyItemId] = useState<string | null>(null);
  const [busyItemAction, setBusyItemAction] = useState<"synthesize" | "delete" | null>(null);
  const [isSavingDraft, setIsSavingDraft] = useState(false);
  const [isGenerating, setIsGenerating] = useState(false);
  const [playingItemId, setPlayingItemId] = useState<string | null>(null);
  const [deleteCandidate, setDeleteCandidate] = useState<{
    bucketId: keyof WakeResponseConfig["buckets"];
    item: WakeResponseItem;
  } | null>(null);
  const activeAudioRef = useRef<HTMLAudioElement | null>(null);
  const previousResetVersionRef = useRef(resetVersion);
  const {
    draftConfig,
    setDraftConfig,
    commitBaselineConfig,
    resetDraftToBaseline,
    isDirty,
    savedItemIds,
    setSavedItemIds,
    markItemDeleted
  } = useWakeResponseDraft(config, cardId, resetVersion);

  function stopCurrentPreview(): void {
    const currentAudio = activeAudioRef.current;
    if (currentAudio !== null) {
      if (typeof currentAudio.pause === "function") {
        currentAudio.pause();
      }
      currentAudio.currentTime = 0;
      activeAudioRef.current = null;
    }
    setPlayingItemId(null);
  }

  useEffect(() => {
    onDirtyChange?.(isDirty);
  }, [isDirty, onDirtyChange]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  useEffect(() => {
    return () => {
      stopCurrentPreview();
    };
  }, [cardId]);

  useEffect(() => {
    if (previousResetVersionRef.current === resetVersion) {
      return;
    }
    previousResetVersionRef.current = resetVersion;
    stopCurrentPreview();
    setErrorMessage(null);
    setDeleteDialogError(null);
    setSuccessMessage(null);
    setDeleteCandidate(null);
  }, [resetVersion]);

  async function handleGenerate(): Promise<void> {
    if (isGenerating) {
      return;
    }
    setErrorMessage(null);
    setSuccessMessage(null);
    setIsGenerating(true);
    try {
      const generated = await onGenerate(cardId);
      setDraftConfig((currentConfig) => appendGeneratedWakeResponseTexts(currentConfig, generated));
      setSuccessMessage("已生成候选唤醒短句，调整后点击「保存」即可自动合成。");
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "未知唤醒回复生成错误");
    } finally {
      setIsGenerating(false);
    }
  }

  function handlePreview(item: WakeResponseItem): void {
    if (playingItemId === item.id) {
      stopCurrentPreview();
      return;
    }
    if (!item.audio_url) {
      setErrorMessage("请先合成当前文本后再试听");
      return;
    }
    setErrorMessage(null);
    stopCurrentPreview();
    try {
      if (typeof Audio === "undefined") {
        return;
      }
      const audio = new Audio(item.audio_url);
      activeAudioRef.current = audio;
      setPlayingItemId(item.id);
      audio.onended = () => {
        if (activeAudioRef.current === audio) {
          activeAudioRef.current = null;
          setPlayingItemId(null);
        }
      };
      audio.onerror = () => {
        if (activeAudioRef.current === audio) {
          activeAudioRef.current = null;
          setPlayingItemId(null);
          setErrorMessage("唤醒回复音频播放失败，请重新合成后再试。");
        }
      };
      const playPromise = audio.play();
      if (playPromise && typeof playPromise.catch === "function") {
        void playPromise.catch(() => {
          if (activeAudioRef.current === audio) {
            activeAudioRef.current = null;
            setPlayingItemId(null);
          }
        });
      }
    } catch (error) {
      stopCurrentPreview();
      setErrorMessage(error instanceof Error ? error.message : "未知唤醒回复试听错误");
    }
  }

  async function handleSynthesize(bucketId: keyof WakeResponseConfig["buckets"], item: WakeResponseItem): Promise<void> {
    const text = item.text.trim();
    if (!item.id || !text) {
      setErrorMessage("唤醒回复文本不能为空");
      return;
    }
    if (playingItemId === item.id) {
      stopCurrentPreview();
    }
    setBusyItemId(item.id);
    setBusyItemAction("synthesize");
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const synthesizedItem = await onSynthesize(cardId, item.id, bucketId, text);
      setDraftConfig(
        (currentConfig) => updateItemInConfig(currentConfig, bucketId, synthesizedItem),
        { markEdited: false }
      );
      commitBaselineConfig((currentBaseline) => updateItemInConfig(currentBaseline, bucketId, synthesizedItem));
      setSavedItemIds((currentIds) => new Set(currentIds).add(item.id));
      setSuccessMessage("该条唤醒回复已合成并保存，可立即试听。");
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "未知唤醒回复合成错误");
    } finally {
      setBusyItemId(null);
      setBusyItemAction(null);
    }
  }

  async function handleSave(): Promise<void> {
    if (isSavingDraft || isGenerating) {
      return;
    }
    stopCurrentPreview();
    setErrorMessage(null);
    setSuccessMessage(null);
    setIsSavingDraft(true);
    const previousSavedItemIds = new Set(savedItemIds);
    try {
      const savedConfig = await onSave(cardId, trimWakeResponseConfig(draftConfig));
      setDraftConfig(savedConfig, { markEdited: false });
      commitBaselineConfig(savedConfig, { clearLocalEdit: true });
      setSavedItemIds(collectSavedItemIds(savedConfig));
      // 批量保存可能因空白过滤移除已保存条目；迟到的旧配置不能把它们补回草稿。
      const nextSavedItemIds = collectSavedItemIds(savedConfig);
      for (const itemId of previousSavedItemIds) {
        if (!nextSavedItemIds.has(itemId)) {
          markItemDeleted(itemId);
        }
      }
      setSuccessMessage("唤醒回复已保存并同步语音缓存。");
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "未知唤醒回复保存错误");
    } finally {
      setIsSavingDraft(false);
    }
  }

  function handleDiscardChanges(): void {
    stopCurrentPreview();
    setErrorMessage(null);
    setSuccessMessage(null);
    resetDraftToBaseline();
  }

  function requestRemoveItem(bucketId: keyof WakeResponseConfig["buckets"], item: WakeResponseItem): void {
    if (!savedItemIds.has(item.id)) {
      if (playingItemId === item.id) {
        stopCurrentPreview();
      }
      removeItem(bucketId, item.id);
      return;
    }
    setDeleteDialogError(null);
    setDeleteCandidate({ bucketId, item });
  }

  async function handleConfirmDeleteSavedItem(): Promise<void> {
    if (deleteCandidate === null) {
      return;
    }
    const { bucketId, item } = deleteCandidate;
    if (playingItemId === item.id) {
      stopCurrentPreview();
    }
    setBusyItemId(item.id);
    setBusyItemAction("delete");
    setErrorMessage(null);
    setDeleteDialogError(null);
    setSuccessMessage(null);
    try {
      await onDeleteSavedItem(cardId, item.id);
      removeItem(bucketId, item.id, false);
      commitBaselineConfig((currentBaseline) => ({
        buckets: {
          ...currentBaseline.buckets,
          [bucketId]: currentBaseline.buckets[bucketId].filter((savedItem) => savedItem.id !== item.id)
        }
      }));
      markItemDeleted(item.id);
      setDeleteCandidate(null);
      setSuccessMessage("已删除该条唤醒回复。");
    } catch (error) {
      const message = error instanceof Error ? error.message : "未知唤醒回复删除错误";
      setDeleteDialogError(formatWakeResponseError(message));
      setErrorMessage(message);
    } finally {
      setBusyItemId(null);
      setBusyItemAction(null);
    }
  }

  const isDeletingConfirmed = busyItemAction === "delete" && busyItemId !== null;

  return (
    <section className="space-y-4 rounded-lg border p-4">
      <div className="space-y-1">
        <h3 className="text-sm font-semibold">唤醒回复</h3>
        <p className="text-sm leading-relaxed text-muted-foreground">
          管理唤醒后立刻播放的短语音；保存时会复用仍有效的音频，只补齐缺失或已变化的短句。
        </p>
      </div>
      {errorMessage !== null && deleteCandidate === null ? (
        <InlineBanner
          message={formatWakeResponseError(errorMessage)}
          onDismiss={() => setErrorMessage(null)}
          tone="error"
        />
      ) : null}
      {successMessage !== null ? (
        <InlineBanner
          message={successMessage}
          onDismiss={() => setSuccessMessage(null)}
          tone="success"
        />
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          disabled={isBusy || isSavingDraft || isGenerating || busyItemId !== null || !generationEnabled}
          onClick={() => void handleGenerate()}
          type="button"
          variant="outline"
        >
          {isGenerating ? "生成中…" : "生成唤醒回复"}
        </Button>
        <Button disabled={isBusy || isSavingDraft || isGenerating || busyItemId !== null} onClick={() => void handleSave()} type="button">
          {isSavingDraft ? "保存中…" : "保存"}
        </Button>
        {isDirty ? (
          <Button
            disabled={isBusy || isSavingDraft || isGenerating || busyItemId !== null}
            onClick={handleDiscardChanges}
            type="button"
            variant="outline"
          >
            放弃唤醒修改
          </Button>
        ) : null}
        {!generationEnabled ? (
          <span className="text-xs text-muted-foreground">
            需在「设置 → AI 与服务」启用「角色文案生成」后才能 AI 生成短句。
          </span>
        ) : null}
      </div>
      <div className="space-y-4 divide-y">
        {bucketIds.map((bucketId) => (
          <div className="space-y-3 pt-4 first:pt-0" key={bucketId}>
            <div className="space-y-1">
              <h4 className="text-sm font-medium">{bucketLabels[bucketId]}</h4>
              <p className="text-sm text-muted-foreground">唤醒时会从这个时段的已合成短句中随机选择一条。</p>
            </div>
            <div className="space-y-2">
              {draftConfig.buckets[bucketId].map((item, index) => {
                const isPendingSynthesis = !item.audio_url;
                const isItemBusy = busyItemId === item.id;
                const isItemPlaying = playingItemId === item.id;
                const isSynthesizingThis = isItemBusy && busyItemAction === "synthesize";
                const isDeletingThis = isItemBusy && busyItemAction === "delete";
                return (
                  <div className="flex flex-wrap items-center gap-2" key={item.id}>
                    <Input
                      aria-label={`${bucketLabels[bucketId]}回复 ${index + 1}`}
                      className="min-w-0 flex-1"
                      disabled={isBusy || isSavingDraft || isItemBusy}
                      onChange={(event) => {
                        setSuccessMessage(null);
                        updateItemText(bucketId, item.id, event.target.value);
                      }}
                      value={item.text}
                    />
                    {isPendingSynthesis ? <Badge variant="warning">待合成</Badge> : null}
                    <Button
                      disabled={isBusy || isSavingDraft || isItemBusy || isPendingSynthesis}
                      onClick={() => handlePreview(item)}
                      size="sm"
                      type="button"
                      variant={isItemPlaying ? "secondary" : "outline"}
                    >
                      {isPendingSynthesis ? "合成后可试听" : isItemPlaying ? "停止" : "试听"}
                    </Button>
                    <Button
                      disabled={isBusy || isSavingDraft || busyItemId !== null || !item.text.trim()}
                      onClick={() => void handleSynthesize(bucketId, item)}
                      size="sm"
                      type="button"
                      variant="outline"
                    >
                      {isSynthesizingThis ? "合成中…" : "合成"}
                    </Button>
                    <Button
                      className="ml-1 text-destructive hover:bg-destructive/10 hover:text-destructive"
                      disabled={isBusy || isSavingDraft || busyItemId !== null}
                      onClick={() => requestRemoveItem(bucketId, item)}
                      size="sm"
                      type="button"
                      variant="ghost"
                    >
                      {isDeletingThis ? "删除中…" : "删除"}
                    </Button>
                  </div>
                );
              })}
              <div>
                <Button disabled={isBusy || isSavingDraft || busyItemId !== null} onClick={() => addItem(bucketId)} size="sm" type="button" variant="outline">
                  新增回复
                </Button>
              </div>
            </div>
          </div>
        ))}
      </div>

      <ConfirmDialog
        cancelLabel="取消"
        confirmLabel="确认删除"
        description={
          deleteCandidate !== null
            ? `确定要永久删除已保存的唤醒回复「${deleteCandidate.item.text || "空短句"}」及其合成音频吗？此操作会立即生效，不会影响其他行的未保存编辑。`
            : ""
        }
        errorMessage={deleteDialogError}
        onConfirm={handleConfirmDeleteSavedItem}
        onOpenChange={(open) => {
          if (!open && !isDeletingConfirmed) {
            setDeleteCandidate(null);
            setDeleteDialogError(null);
          }
        }}
        open={deleteCandidate !== null}
        pending={isDeletingConfirmed}
        title="删除已保存的唤醒回复？"
        variant="destructive"
      />
    </section>
  );

  function updateItemText(bucketId: keyof WakeResponseConfig["buckets"], itemId: string, text: string): void {
    if (playingItemId === itemId) {
      stopCurrentPreview();
    }
    setDraftConfig((currentConfig) => ({
      buckets: {
        ...currentConfig.buckets,
        [bucketId]: currentConfig.buckets[bucketId].map((item) =>
          item.id === itemId ? updateDraftItemText(item, text) : item
        )
      }
    }));
  }

  function removeItem(bucketId: keyof WakeResponseConfig["buckets"], itemId: string, markEdited = true): void {
    setDraftConfig(
      (currentConfig) => ({
        buckets: {
          ...currentConfig.buckets,
          [bucketId]: currentConfig.buckets[bucketId].filter((item) => item.id !== itemId)
        }
      }),
      { markEdited }
    );
  }

  function addItem(bucketId: keyof WakeResponseConfig["buckets"]): void {
    setSuccessMessage(null);
    setDraftConfig((currentConfig) => ({
      buckets: {
        ...currentConfig.buckets,
        [bucketId]: [...currentConfig.buckets[bucketId], createDraftItem("")]
      }
    }));
  }
}

function createDraftItem(text: string): WakeResponseItem {
  return {
    id: createDraftId(),
    text
  };
}

function appendGeneratedWakeResponseTexts(
  currentConfig: WakeResponseConfig,
  generated: WakeResponseGeneratedTexts
): WakeResponseConfig {
  // 生成结果只是候选短句，不能覆盖用户已经保存或正在编辑的唤醒回复。
  return {
    buckets: {
      morning: [...currentConfig.buckets.morning, ...generated.buckets.morning.map(createDraftItem)],
      afternoon: [...currentConfig.buckets.afternoon, ...generated.buckets.afternoon.map(createDraftItem)],
      evening: [...currentConfig.buckets.evening, ...generated.buckets.evening.map(createDraftItem)],
      night: [...currentConfig.buckets.night, ...generated.buckets.night.map(createDraftItem)]
    }
  };
}

function trimWakeResponseConfig(config: WakeResponseConfig): WakeResponseConfig {
  return {
    buckets: {
      morning: trimItems(config.buckets.morning),
      afternoon: trimItems(config.buckets.afternoon),
      evening: trimItems(config.buckets.evening),
      night: trimItems(config.buckets.night)
    }
  };
}

function trimItems(items: WakeResponseItem[]): WakeResponseItem[] {
  return items
    .map((item) => trimItem(item))
    .filter((item) => item.text.length > 0);
}

function trimItem(item: WakeResponseItem): WakeResponseItem {
  const trimmedItem: WakeResponseItem = {
    id: item.id,
    text: item.text.trim()
  };
  if (item.audio_path) {
    trimmedItem.audio_path = item.audio_path;
  }
  if (item.audio_url) {
    trimmedItem.audio_url = item.audio_url;
  }
  if (typeof item.synthesized_at === "number") {
    trimmedItem.synthesized_at = item.synthesized_at;
  }
  return trimmedItem;
}

function updateDraftItemText(item: WakeResponseItem, text: string): WakeResponseItem {
  if (item.text === text) {
    return item;
  }
  return {
    ...item,
    text,
    audio_path: null,
    audio_url: null,
    synthesized_at: null
  };
}

function updateItemInConfig(
  config: WakeResponseConfig,
  bucketId: keyof WakeResponseConfig["buckets"],
  synthesizedItem: WakeResponseItem
): WakeResponseConfig {
  const bucketItems = config.buckets[bucketId];
  const hasItem = bucketItems.some((item) => item.id === synthesizedItem.id);
  return {
    buckets: {
      ...config.buckets,
      [bucketId]: hasItem
        ? bucketItems.map((item) => (item.id === synthesizedItem.id ? synthesizedItem : item))
        : [...bucketItems, synthesizedItem]
    }
  };
}

function collectSavedItemIds(config: WakeResponseConfig): Set<string> {
  return new Set(Object.values(config.buckets).flatMap((items) => items.map((item) => item.id)));
}

function createDraftId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `draft-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function formatWakeResponseError(errorMessage: string): string {
  return errorMessage.includes("失败") ? errorMessage : `唤醒回复操作失败：${errorMessage}`;
}
