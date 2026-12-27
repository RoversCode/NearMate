import { type FormEvent, useEffect, useRef, useState } from "react";

import { EmptyState } from "@/components/layout/EmptyState";
import { PageHeader } from "@/components/layout/PageHeader";
import { Badge } from "@/components/ui/badge";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type {
  CharacterCard,
  CharacterCardClonePayload,
  CharacterCardPayload,
  CharacterCardStreamVoxExampleSet,
  CharacterCardsPayload,
  CharacterCardVoiceReferenceUploadResult
} from "../../api/contracts/characterCards";
import type {
  WakeResponseConfig,
  WakeResponseGeneratedTexts,
  WakeResponseItem
} from "../../api/contracts/wakeResponse";
import { CoverCropperDialog } from "./CoverCropperDialog";
import {
  type CoverImagePreview,
  createImagePreview,
  validateCoverSourceFile
} from "./coverImageProcessing";
import { CharacterCardGallery } from "./CharacterCardGallery";
import { CoverPanel, PreviewPanel, ValidationPanel } from "./CharacterCardPanels";
import {
  BackgroundContextSectionEditor,
  CHARACTER_CARD_SECTIONS,
  type SectionId,
  IdentitySectionEditor,
  InnerCoreSectionEditor,
  ModelConstraintsSectionEditor,
  RelationshipsSectionEditor,
  VoiceprintSectionEditor,
  WakeEntrySectionEditor
} from "./CharacterCardSections";
import { StreamVoxExamplesSectionEditor } from "./CharacterCardStreamVoxExamplesSection";
import {
  type BackgroundContextRow,
  type ExampleDialogueRow,
  type ListFieldPath,
  type RelationshipRow,
  type StreamVoxExampleRow,
  type TextFieldPath,
  areCharacterCardsEquivalent,
  buildCloneCardId,
  cloneCard,
  mergeCharacterCardDraft,
  parseVoiceInferenceOptionsText,
  parseVoiceSeedText,
  prepareCharacterCardForSave,
  shouldSyncDraftFromActivePayload,
  updateBackgroundContextTermsField,
  updateEmotionGradingField,
  updateExampleDialoguesField,
  updateListField,
  updateRelationshipsField,
  updateStreamVoxExamplesField,
  updateTextField,
  updateVoiceInferenceOptionsField,
  updateVoiceReferenceAudioDraft,
  updateWakewordKeywordsDraft,
  validateEmotionGradingText
} from "./characterCardDraft";
import {
  formatEmotionGrading,
  formatVoiceInferenceOptions,
  formatVoiceSeed
} from "./characterCardFormat";
import { VoiceBindingSectionEditor } from "./CharacterCardVoiceBindingSection";
import { revokeCoverObjectUrl } from "./characterCardCoverUrl";

type CharacterCardPageProps = {
  baseUrl?: string;
  cardsPayload: CharacterCardsPayload | null;
  activeCard: CharacterCardPayload | null;
  characterAuthoringEnabled?: boolean;
  isLoading: boolean;
  errorMessage?: string | null;
  warningMessage?: string | null;
  isSaving?: boolean;
  onDirtyChange?: (dirty: boolean) => void;
  onRetryLoad?: () => void;
  onSelectCard?: (cardId: string) => Promise<void>;
  onSave: (card: CharacterCard) => Promise<CharacterCardPayload | null | void>;
  onActivate: (cardId: string) => Promise<void>;
  onApplyVoice?: (cardId: string) => Promise<void>;
  onCalibrateVoiceCaption?: (cardId: string) => Promise<CharacterCardPayload>;
  onClone: (payload: CharacterCardClonePayload) => Promise<void>;
  onUploadCover?: (cardId: string, imageFile: File) => Promise<boolean | void>;
  onDeleteCover?: (cardId: string) => Promise<void>;
  onUploadVoiceReference?: (cardId: string, audioFile: File) => Promise<CharacterCardVoiceReferenceUploadResult>;
  onGenerateStreamVoxExamples?: (
    cardId: string,
    targetModel: string,
    card: CharacterCard
  ) => Promise<CharacterCardStreamVoxExampleSet>;
  wakeResponseCardId?: string | null;
  wakeResponseConfig?: WakeResponseConfig;
  onGenerateWakeResponse?: (cardId: string) => Promise<WakeResponseGeneratedTexts>;
  onDeleteWakeResponseItem?: (cardId: string, itemId: string) => Promise<void>;
  onSynthesizeWakeResponse?: (cardId: string, itemId: string, bucket: string, text: string) => Promise<WakeResponseItem>;
  onSaveWakeResponse?: (cardId: string, config: WakeResponseConfig) => Promise<WakeResponseConfig>;
};

type ViewMode = "gallery" | "detail";

/**
 * 渲染角色卡控制台页面容器。
 *
 * Args:
 *   cardsPayload: 角色卡列表、当前激活卡编号和共享世界观。
 *   activeCard: 当前正在编辑的角色卡响应。
 *   isLoading: 当前是否正在读取角色卡数据。
 *   errorMessage: 最近一次角色卡操作错误。
 *   warningMessage: 写入成功但附属状态读取失败时的提醒。
 *   isSaving: 当前是否存在保存、激活或复制操作。
 *   onDirtyChange: 通知应用壳层当前角色卡是否存在未保存修改，用于主导航拦截。
 *   onRetryLoad: 首屏加载失败时重新拉取角色卡列表与激活卡。
 *   onSelectCard: 选择卡槽后读取对应角色卡。
 *   onSave: 保存当前编辑卡的完整内容。
 *   onActivate: 激活当前卡。
 *   onClone: 复制当前卡。
 *
 * Returns:
 *   角色卡图库、编辑区、预览区和校验区。
 */
export function CharacterCardPage({
  baseUrl,
  cardsPayload,
  activeCard,
  characterAuthoringEnabled = true,
  isLoading,
  errorMessage = null,
  warningMessage = null,
  isSaving = false,
  onDirtyChange,
  onRetryLoad,
  onSelectCard,
  onSave,
  onActivate,
  onApplyVoice,
  onCalibrateVoiceCaption,
  onClone,
  onUploadCover,
  onDeleteCover,
  onUploadVoiceReference,
  onGenerateStreamVoxExamples,
  wakeResponseCardId,
  wakeResponseConfig,
  onGenerateWakeResponse,
  onDeleteWakeResponseItem,
  onSynthesizeWakeResponse,
  onSaveWakeResponse
}: CharacterCardPageProps): JSX.Element {
  const initialCard = activeCard?.card ?? null;
  const [draftCard, setDraftCard] = useState<CharacterCard | null>(initialCard);
  const [hasLocalCardEdit, setHasLocalCardEdit] = useState(false);
  const [committedBaseline, setCommittedBaseline] = useState<{
    card: CharacterCard;
    sourceActiveCard: CharacterCardPayload | null;
    sourceCardsPayload: CharacterCardsPayload | null;
  } | null>(null);
  const [rowKeyEpoch, setRowKeyEpoch] = useState(0);
  const [isWakeResponseDirty, setIsWakeResponseDirty] = useState(false);
  const [wakeResponseResetVersion, setWakeResponseResetVersion] = useState(0);
  const [unscopedWakeCardId, setUnscopedWakeCardId] = useState<string | null>(initialCard?.meta.card_id ?? null);
  const previousWakeResponseConfigRef = useRef(wakeResponseConfig);
  const [emotionGradingText, setEmotionGradingText] = useState<string>(
    initialCard ? formatEmotionGrading(initialCard.voiceprint.emotion_grading) : ""
  );
  const [seedText, setSeedText] = useState<string>(
    initialCard ? formatVoiceSeed(initialCard.meta.voice_binding.seed) : ""
  );
  const [inferenceOptionsText, setInferenceOptionsText] = useState<string>(
    initialCard ? formatVoiceInferenceOptions(initialCard.meta.voice_binding.inference_options) : "{}"
  );
  const [localValidationError, setLocalValidationError] = useState<string | null>(null);
  const savedDraftRef = useRef<CharacterCard | null>(initialCard);
  const submittedDraftRef = useRef<CharacterCard | null>(null);
  const draftSessionRef = useRef(0);
  const [activeSectionId, setActiveSectionId] = useState<SectionId>("identity");
  const [pendingCard, setPendingCard] = useState<CharacterCard | null>(null);
  const [confirmDiscardOpen, setConfirmDiscardOpen] = useState(false);
  const [viewMode, setViewMode] = useState<ViewMode>("gallery");
  const [coverDraft, setCoverDraft] = useState<CoverImagePreview | null>(null);
  const [coverDraftCardId, setCoverDraftCardId] = useState<string | null>(null);
  const [coverUploadAttempted, setCoverUploadAttempted] = useState(false);
  const [coverLocalError, setCoverLocalError] = useState<string | null>(null);
  const [voiceReferenceUploadMessage, setVoiceReferenceUploadMessage] = useState<string | null>(null);
  const [voiceReferenceDisplayName, setVoiceReferenceDisplayName] = useState<string | null>(null);
  const [voiceCaptionCalibrationMessage, setVoiceCaptionCalibrationMessage] = useState<string | null>(null);
  const [hideVoiceStatusUntilSave, setHideVoiceStatusUntilSave] = useState(false);
  const [streamVoxExampleTargetModel, setStreamVoxExampleTargetModel] = useState("generic");
  const [streamVoxExampleMessage, setStreamVoxExampleMessage] = useState<string | null>(null);
  const [isGeneratingExamples, setIsGeneratingExamples] = useState(false);
  const [isErrorDismissed, setIsErrorDismissed] = useState(false);
  const [isWarningDismissed, setIsWarningDismissed] = useState(false);
  const [isEffectDismissed, setIsEffectDismissed] = useState(false);

  const emotionGradingValidation = validateEmotionGradingText(emotionGradingText);
  const seedValidation = parseVoiceSeedText(seedText);
  const inferenceOptionsValidation = parseVoiceInferenceOptionsText(inferenceOptionsText);

  // 当保存或校准先于列表刷新完成（或列表刷新降级告警）时，立即采用最新提交点作为干净基线；当前激活卡优先信任 activeCard 快照。
  const savedCard =
    committedBaseline !== null &&
    committedBaseline.sourceCardsPayload === cardsPayload &&
    committedBaseline.sourceActiveCard === activeCard &&
    committedBaseline.card.meta.card_id === draftCard?.meta.card_id
      ? committedBaseline.card
      : activeCard?.card !== null &&
          activeCard?.card !== undefined &&
          activeCard.card.meta.card_id === draftCard?.meta.card_id
        ? activeCard.card
        : cardsPayload?.cards.find((card) => card.meta.card_id === draftCard?.meta.card_id);

  // 严格遵守表单硬不变量：用户触发编辑事件前绝不误报脏状态；编辑后按语义等价与文本校验判定。
  const isCardDraftDirty =
    hasLocalCardEdit &&
    draftCard !== null &&
    savedCard !== undefined &&
    (!areCharacterCardsEquivalent(draftCard, savedCard) ||
      emotionGradingValidation.error !== null ||
      seedValidation.error !== null ||
      inferenceOptionsValidation.error !== null);

  const wakeResponseMatchesCard =
    draftCard !== null &&
    (wakeResponseCardId !== undefined
      ? wakeResponseCardId === draftCard.meta.card_id
      : unscopedWakeCardId === draftCard.meta.card_id);
  const effectiveWakeResponseDirty = wakeResponseMatchesCard && isWakeResponseDirty;
  const hasUnsavedChanges = isCardDraftDirty || effectiveWakeResponseDirty;

  useEffect(() => {
    setIsErrorDismissed(false);
  }, [errorMessage]);

  useEffect(() => {
    setIsWarningDismissed(false);
  }, [warningMessage]);

  useEffect(() => {
    setIsEffectDismissed(false);
  }, [activeCard]);

  useEffect(() => {
    if (previousWakeResponseConfigRef.current === wakeResponseConfig) {
      return;
    }
    previousWakeResponseConfigRef.current = wakeResponseConfig;
    if (wakeResponseCardId === undefined) {
      setUnscopedWakeCardId(draftCard?.meta.card_id ?? null);
    }
  }, [draftCard?.meta.card_id, wakeResponseCardId, wakeResponseConfig]);

  useEffect(() => {
    onDirtyChange?.(hasUnsavedChanges);
  }, [hasUnsavedChanges, onDirtyChange]);

  useEffect(() => () => {
    onDirtyChange?.(false);
  }, [onDirtyChange]);

  // 无论是当前激活卡刷新还是编辑非激活卡时的封面/语音资产写回，统一追踪当前打开卡片对应的权威已保存快照。
  const incomingSavedCard: CharacterCard | null | undefined =
    draftCard === null
      ? (activeCard?.card ?? null)
      : (savedCard ??
        (shouldSyncDraftFromActivePayload(draftCard, activeCard)
          ? (activeCard?.card ?? null)
          : undefined));

  useEffect(() => {
    if (incomingSavedCard === undefined || incomingSavedCard === savedDraftRef.current) {
      return;
    }
    // 保存响应可能先于保存回调到达；用提交时草稿识别期间的新输入，包括改回旧值。
    const previousSavedCard = submittedDraftRef.current ?? savedDraftRef.current;
    savedDraftRef.current = incomingSavedCard;
    setDraftCard((currentCard) => {
      if (currentCard === null || incomingSavedCard === null) {
        return incomingSavedCard;
      }
      if (currentCard.meta.card_id !== incomingSavedCard.meta.card_id) {
        return currentCard;
      }

      // 同一卡的封面或语音更新不能覆盖人格草稿，服务端只接管未编辑字段。
      if (previousSavedCard === null) {
        return incomingSavedCard;
      }
      if (areCharacterCardsEquivalent(currentCard, previousSavedCard)) {
        clearVoiceDraftMessages();
        setStreamVoxExampleMessage(null);
        if (!areCharacterCardsEquivalent(previousSavedCard, incomingSavedCard)) {
          setRowKeyEpoch((epoch) => epoch + 1);
        }
      }
      return mergeCharacterCardDraft(currentCard, previousSavedCard, incomingSavedCard);
    });
    if (incomingSavedCard !== null) {
      if (wakeResponseCardId === undefined) {
        setUnscopedWakeCardId((currentId) => currentId ?? incomingSavedCard.meta.card_id);
      }
      setEmotionGradingText((currentText) => {
        const baselineText = previousSavedCard ? formatEmotionGrading(previousSavedCard.voiceprint.emotion_grading) : null;
        return baselineText === null || currentText === baselineText
          ? formatEmotionGrading(incomingSavedCard.voiceprint.emotion_grading)
          : currentText;
      });
      setSeedText((currentText) => {
        const baselineText = previousSavedCard ? formatVoiceSeed(previousSavedCard.meta.voice_binding.seed) : null;
        return baselineText === null || currentText === baselineText
          ? formatVoiceSeed(incomingSavedCard.meta.voice_binding.seed)
          : currentText;
      });
      setInferenceOptionsText((currentText) => {
        const baselineText = previousSavedCard
          ? formatVoiceInferenceOptions(previousSavedCard.meta.voice_binding.inference_options)
          : null;
        return baselineText === null || currentText === baselineText
          ? formatVoiceInferenceOptions(incomingSavedCard.meta.voice_binding.inference_options)
          : currentText;
      });
    }
  }, [incomingSavedCard, wakeResponseCardId]);

  useEffect(() => () => { draftSessionRef.current += 1; }, []);

  useEffect(() => {
    return () => {
      if (coverDraft !== null) {
        revokeCoverObjectUrl(coverDraft.objectUrl);
      }
    };
  }, [coverDraft]);

  if (isLoading && activeCard === null) {
    return (
      <section className="space-y-6">
        <PageHeader title="角色卡" description="正在读取角色卡列表和当前激活角色卡。" />
        <EmptyState>角色卡尚未可用。</EmptyState>
      </section>
    );
  }

  if (errorMessage !== null && (cardsPayload === null || activeCard === null)) {
    return (
      <section className="space-y-6">
        <PageHeader title="角色卡" description="管理新会话生效的角色人格、羁绊和表达方式。" />
        <EmptyState>
          <p className="font-medium text-destructive">角色卡加载失败</p>
          <p>{errorMessage}</p>
          {onRetryLoad !== undefined ? (
            <Button className="mt-3" onClick={onRetryLoad} type="button" variant="outline">
              重新加载角色卡
            </Button>
          ) : null}
        </EmptyState>
      </section>
    );
  }

  if (cardsPayload === null || activeCard === null || draftCard === null) {
    return (
      <section className="space-y-6">
        <PageHeader title="角色卡" description="管理新会话生效的角色人格、羁绊和表达方式。" />
        <EmptyState>没有可编辑的角色卡。</EmptyState>
      </section>
    );
  }

  /**
   * 校验原始文本草稿并提交保存当前角色卡。
   *
   * Returns:
   *   保存成功时返回 true；本地校验未通过或后端拒绝保存时返回 false。
   */
  async function submitDraftSave(): Promise<boolean> {
    if (draftCard === null || isSaving || submittedDraftRef.current !== null) {
      return false;
    }

    const voiceBindingError = seedValidation.error ?? inferenceOptionsValidation.error;
    if (activeSectionId === "voice_binding" && voiceBindingError !== null) {
      setLocalValidationError(voiceBindingError);
      return false;
    }
    if (emotionGradingValidation.error !== null) {
      setLocalValidationError(emotionGradingValidation.error);
      setActiveSectionId("voiceprint");
      return false;
    }
    if (voiceBindingError !== null) {
      setLocalValidationError(voiceBindingError);
      setActiveSectionId("voice_binding");
      return false;
    }

    setLocalValidationError(null);
    const submittedDraft = draftCard;
    const submittedEmotionText = emotionGradingText;
    const submittedSeedText = seedText;
    const submittedInferenceText = inferenceOptionsText;
    const draftSession = draftSessionRef.current;
    submittedDraftRef.current = submittedDraft;
    try {
      const savedPayload = await onSave(prepareCharacterCardForSave(submittedDraft));
      if (savedPayload === null) {
        return false;
      }
      const savedCardResult = savedPayload?.card;
      if (savedCardResult && draftSession === draftSessionRef.current) {
        savedDraftRef.current = savedCardResult;
        setCommittedBaseline({
          card: savedCardResult,
          sourceActiveCard: activeCard,
          sourceCardsPayload: cardsPayload
        });
        // 提交后的新输入继续留在草稿；已提交字段接受服务端的裁剪、资产摘要等规范化结果。
        setDraftCard((currentCard) => {
          if (currentCard?.meta.card_id !== savedCardResult.meta.card_id) {
            return currentCard;
          }
          if (areCharacterCardsEquivalent(currentCard, submittedDraft)) {
            setRowKeyEpoch((epoch) => epoch + 1);
          }
          return mergeCharacterCardDraft(currentCard, submittedDraft, savedCardResult);
        });
        setEmotionGradingText((currentText) =>
          currentText === submittedEmotionText
            ? formatEmotionGrading(savedCardResult.voiceprint.emotion_grading)
            : currentText
        );
        setSeedText((currentText) =>
          currentText === submittedSeedText
            ? formatVoiceSeed(savedCardResult.meta.voice_binding.seed)
            : currentText
        );
        setInferenceOptionsText((currentText) =>
          currentText === submittedInferenceText
            ? formatVoiceInferenceOptions(savedCardResult.meta.voice_binding.inference_options)
            : currentText
        );
      }
      return true;
    } finally {
      submittedDraftRef.current = null;
    }
  }

  async function handleSave(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (!isCardDraftDirty && effectiveWakeResponseDirty) {
      setActiveSectionId("wake_entry");
      setLocalValidationError("唤醒回复存在未保存修改，请在下方「唤醒入口」面板点击独立的「保存」按钮。");
      return;
    }
    const saved = await submitDraftSave();
    if (saved && effectiveWakeResponseDirty) {
      setActiveSectionId("wake_entry");
    }
  }

  async function handleSaveAndActivate(): Promise<void> {
    if (draftCard === null) {
      return;
    }
    if (effectiveWakeResponseDirty) {
      if (isCardDraftDirty) {
        await submitDraftSave();
      }
      setActiveSectionId("wake_entry");
      setLocalValidationError("请先在「唤醒入口」保存或还原唤醒回复修改，再激活此角色卡。");
      return;
    }
    const cardId = draftCard.meta.card_id;
    const saved = await submitDraftSave();
    if (saved) {
      await onActivate(cardId);
    }
  }

  function handleRestoreSavedDraft(): void {
    setWakeResponseResetVersion((version) => version + 1);
    setIsWakeResponseDirty(false);
    setHasLocalCardEdit(false);
    setRowKeyEpoch((epoch) => epoch + 1);
    if (savedCard === undefined) {
      setConfirmDiscardOpen(false);
      return;
    }
    draftSessionRef.current += 1;
    savedDraftRef.current = savedCard;
    setDraftCard(cloneCard(savedCard));
    setEmotionGradingText(formatEmotionGrading(savedCard.voiceprint.emotion_grading));
    setSeedText(formatVoiceSeed(savedCard.meta.voice_binding.seed));
    setInferenceOptionsText(formatVoiceInferenceOptions(savedCard.meta.voice_binding.inference_options));
    setLocalValidationError(null);
    clearVoiceDraftMessages();
    setStreamVoxExampleMessage(null);
    setConfirmDiscardOpen(false);
  }

  function handleTextChanged(path: TextFieldPath, value: string): void {
    setHasLocalCardEdit(true);
    if (path.startsWith("meta.voice_binding.")) {
      clearVoiceDraftMessages();
    }
    setDraftCard((currentCard) => (currentCard === null ? currentCard : updateTextField(currentCard, path, value)));
  }

  function handleSeedTextChanged(value: string): void {
    setHasLocalCardEdit(true);
    clearVoiceDraftMessages();
    setLocalValidationError(null);
    setSeedText(value);
    const parsed = parseVoiceSeedText(value);
    if (parsed.error === null) {
      setDraftCard((currentCard) =>
        currentCard === null ? currentCard : updateTextField(currentCard, "meta.voice_binding.seed", value)
      );
    }
  }

  function handleListChanged(path: ListFieldPath, value: string): void {
    setHasLocalCardEdit(true);
    setDraftCard((currentCard) => (currentCard === null ? currentCard : updateListField(currentCard, path, value)));
  }

  function handleWakewordKeywordsChanged(keywords: string[]): void {
    setHasLocalCardEdit(true);
    setDraftCard((currentCard) => (currentCard === null ? currentCard : updateWakewordKeywordsDraft(currentCard, keywords)));
  }

  function handleBackgroundContextChanged(nextTerms: BackgroundContextRow[]): void {
    setHasLocalCardEdit(true);
    setDraftCard((currentCard) => (currentCard === null ? currentCard : updateBackgroundContextTermsField(currentCard, nextTerms)));
  }

  function handleRelationshipsChanged(nextRelationships: RelationshipRow[]): void {
    setHasLocalCardEdit(true);
    setDraftCard((currentCard) =>
      currentCard === null ? currentCard : updateRelationshipsField(currentCard, nextRelationships)
    );
  }

  function handleExamplesChanged(nextExamples: ExampleDialogueRow[]): void {
    setHasLocalCardEdit(true);
    setDraftCard((currentCard) => (currentCard === null ? currentCard : updateExampleDialoguesField(currentCard, nextExamples)));
  }

  function handleStreamVoxExamplesChanged(targetModel: string, nextExamples: StreamVoxExampleRow[]): void {
    setHasLocalCardEdit(true);
    setDraftCard((currentCard) =>
      currentCard === null ? currentCard : updateStreamVoxExamplesField(currentCard, targetModel, { items: nextExamples })
    );
  }

  async function handleGenerateStreamVoxExamples(): Promise<void> {
    if (draftCard === null || onGenerateStreamVoxExamples === undefined || isSaving || isGeneratingExamples) {
      return;
    }

    const cardId = draftCard.meta.card_id;
    const draftSession = draftSessionRef.current;
    setIsGeneratingExamples(true);
    setStreamVoxExampleMessage(null);
    try {
      const generatedExamples = await onGenerateStreamVoxExamples(
        cardId,
        streamVoxExampleTargetModel,
        prepareCharacterCardForSave(draftCard)
      );
      if (draftSession !== draftSessionRef.current) return;
      setHasLocalCardEdit(true);
      setRowKeyEpoch((epoch) => epoch + 1);
      setDraftCard((currentCard) =>
        currentCard?.meta.card_id === cardId
          ? updateStreamVoxExamplesField(currentCard, streamVoxExampleTargetModel, generatedExamples)
          : currentCard
      );
      setStreamVoxExampleMessage("模型示例已生成，保存当前卡后生效");
    } finally {
      if (draftSession === draftSessionRef.current) {
        setIsGeneratingExamples(false);
      }
    }
  }

  function handleEmotionGradingChanged(value: string): void {
    setHasLocalCardEdit(true);
    setLocalValidationError(null);
    setEmotionGradingText(value);
    setDraftCard((currentCard) => (currentCard === null ? currentCard : updateEmotionGradingField(currentCard, value)));
  }

  function handleVoiceInferenceOptionsChanged(value: string): void {
    setHasLocalCardEdit(true);
    setVoiceCaptionCalibrationMessage(null);
    setLocalValidationError(null);
    setInferenceOptionsText(value);
    const parsed = parseVoiceInferenceOptionsText(value);
    if (parsed.value !== null) {
      setDraftCard((currentCard) =>
        currentCard === null ? currentCard : updateVoiceInferenceOptionsField(currentCard, value)
      );
    }
  }

  async function handleVoiceReferenceSelected(audioFile: File): Promise<void> {
    if (draftCard === null || onUploadVoiceReference === undefined) {
      return;
    }

    const cardId = draftCard.meta.card_id;
    const draftSession = draftSessionRef.current;
    const result = await onUploadVoiceReference(cardId, audioFile);
    if (draftSession !== draftSessionRef.current) return;
    setHasLocalCardEdit(true);
    setDraftCard((currentCard) =>
      currentCard?.meta.card_id === cardId ? updateVoiceReferenceAudioDraft(currentCard, result.reference_audio_path) : currentCard
    );
    setVoiceReferenceUploadMessage(result.effect_message);
    setVoiceReferenceDisplayName(audioFile.name);
    setVoiceCaptionCalibrationMessage(null);
    setHideVoiceStatusUntilSave(true);
  }

  async function handleVoiceCaptionCalibration(): Promise<void> {
    if (draftCard === null || onCalibrateVoiceCaption === undefined || isSaving) {
      return;
    }

    const previousSavedCard = savedDraftRef.current;
    const draftSession = draftSessionRef.current;
    const result = await onCalibrateVoiceCaption(draftCard.meta.card_id);
    if (draftSession !== draftSessionRef.current) return;
    if (result.card !== null && previousSavedCard !== null) {
      const calibratedCard = result.card;
      if (savedDraftRef.current?.meta.card_id !== calibratedCard.meta.card_id) return;
      savedDraftRef.current = calibratedCard;
      setCommittedBaseline({
        card: calibratedCard,
        sourceActiveCard: activeCard,
        sourceCardsPayload: cardsPayload
      });
      setDraftCard((currentCard) =>
        currentCard?.meta.card_id === calibratedCard.meta.card_id
          ? mergeCharacterCardDraft(currentCard, previousSavedCard, calibratedCard)
          : currentCard
      );
    }
    setVoiceReferenceUploadMessage(null);
    setVoiceCaptionCalibrationMessage(result.effect_message ?? "字幕语速已测算");
    setHideVoiceStatusUntilSave(false);
  }

  async function handleCoverSourceSelected(cardId: string, imageFile: File): Promise<void> {
    const validationMessage = validateCoverSourceFile(imageFile);
    if (validationMessage !== null) {
      closeCoverDraft();
      setCoverLocalError(validationMessage);
      return;
    }

    try {
      const preview = await createImagePreview(imageFile);
      closeCoverDraft();
      setCoverLocalError(null);
      setCoverUploadAttempted(false);
      setCoverDraft(preview);
      setCoverDraftCardId(cardId);
    } catch (error) {
      closeCoverDraft();
      setCoverLocalError(error instanceof Error ? error.message : "形象照片读取失败");
    }
  }

  async function handleCroppedCoverConfirmed(imageFile: File): Promise<boolean> {
    if (coverDraftCardId === null || onUploadCover === undefined) {
      return false;
    }

    setCoverUploadAttempted(true);
    const uploadResult = await onUploadCover(coverDraftCardId, imageFile);
    if (uploadResult === false) {
      return false;
    }
    closeCoverDraft();
    return true;
  }

  function closeCoverDraft(): void {
    setCoverDraft((currentDraft) => {
      if (currentDraft !== null) {
        revokeCoverObjectUrl(currentDraft.objectUrl);
      }
      return null;
    });
    setCoverDraftCardId(null);
    setCoverUploadAttempted(false);
  }

  function clearVoiceDraftMessages(): void {
    setVoiceReferenceUploadMessage(null);
    setVoiceReferenceDisplayName(null);
    setVoiceCaptionCalibrationMessage(null);
    setHideVoiceStatusUntilSave(false);
  }

  function handleOpenCard(card: CharacterCard, discardCurrentDraft = false): void {
    const isSwitchingToAnotherCard = card.meta.card_id !== draftCard?.meta.card_id;
    if (isSwitchingToAnotherCard && hasUnsavedChanges && !discardCurrentDraft) {
      setPendingCard(card);
      return;
    }
    const isSameDirtyCard = hasUnsavedChanges && !discardCurrentDraft && !isSwitchingToAnotherCard;
    setPendingCard(null);
    if (isSwitchingToAnotherCard || discardCurrentDraft) {
      draftSessionRef.current += 1;
      setIsGeneratingExamples(false);
    }
    if (!isSameDirtyCard) {
      const targetBaseline =
        activeCard?.card !== null &&
        activeCard?.card !== undefined &&
        activeCard.card.meta.card_id === card.meta.card_id
          ? activeCard.card
          : cardsPayload?.cards.find((saved) => saved.meta.card_id === card.meta.card_id) ?? card;
      savedDraftRef.current = targetBaseline;
      // 图库里的卡片已经是完整角色卡，直接进入详情能避免一次不必要的网络请求。
      setDraftCard(cloneCard(discardCurrentDraft ? targetBaseline : card));
      setHasLocalCardEdit(false);
      setIsWakeResponseDirty(false);
      setWakeResponseResetVersion((version) => version + 1);
      setRowKeyEpoch((epoch) => epoch + 1);
      if (isSwitchingToAnotherCard && wakeResponseCardId === undefined) {
        setUnscopedWakeCardId(null);
      }
      setEmotionGradingText(formatEmotionGrading(targetBaseline.voiceprint.emotion_grading));
      setSeedText(formatVoiceSeed(targetBaseline.meta.voice_binding.seed));
      setInferenceOptionsText(formatVoiceInferenceOptions(targetBaseline.meta.voice_binding.inference_options));
      setLocalValidationError(null);
    }
    setActiveSectionId("identity");
    setViewMode("detail");
    clearVoiceDraftMessages();
    setStreamVoxExampleMessage(null);
    // 再次打开同一张脏卡时沿用草稿，避免服务端旧快照把未保存编辑覆盖。
    if (onSelectCard !== undefined && !isSameDirtyCard) {
      void onSelectCard(card.meta.card_id);
    }
  }

  const showErrorBanner = errorMessage !== null && !isErrorDismissed;
  const showWarningBanner = warningMessage !== null && !isWarningDismissed;
  const showEffectBanner = activeCard.effect_message !== null && !isEffectDismissed;

  const activeSection = CHARACTER_CARD_SECTIONS.find((section) => section.id === activeSectionId) ?? CHARACTER_CARD_SECTIONS[0];
  const galleryCards = cardsPayload.cards.map((card) => (card.meta.card_id === draftCard.meta.card_id ? draftCard : card));
  const selectedCard = galleryCards.find((card) => card.meta.card_id === draftCard.meta.card_id) ?? draftCard;
  const isCurrentCardActive = activeCard.active_card_id === draftCard.meta.card_id;

  return (
    <section className="space-y-6">
      {viewMode === "gallery" ? (
        <div className="space-y-6">
          <PageHeader title="角色卡图库" description="选择一张角色卡进入编辑；激活后会在新会话生效。" />
          {showErrorBanner ? (
            <InlineBanner
              message={errorMessage}
              onDismiss={() => setIsErrorDismissed(true)}
              tone="error"
            />
          ) : null}
          {showWarningBanner ? (
            <InlineBanner
              message={warningMessage}
              onDismiss={() => setIsWarningDismissed(true)}
              tone="warning"
            />
          ) : null}
          {showEffectBanner ? (
            <InlineBanner
              message={activeCard.effect_message}
              onDismiss={() => setIsEffectDismissed(true)}
              tone="success"
            />
          ) : null}
          {hasUnsavedChanges ? (
            <InlineBanner
              action={
                <Button onClick={() => setViewMode("detail")} size="sm" type="button" variant="outline">
                  继续编辑
                </Button>
              }
              message={`${draftCard.meta.name} 有未保存的修改，重新打开可继续编辑。`}
              tone="warning"
            />
          ) : null}
          <Dialog open={pendingCard !== null} onOpenChange={(open) => { if (!open) setPendingCard(null); }}>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>当前角色卡有未保存修改</DialogTitle>
                <DialogDescription>切换角色卡会丢弃这些修改。你可以返回编辑并保存。</DialogDescription>
              </DialogHeader>
              <DialogFooter>
                <Button onClick={() => { setPendingCard(null); setViewMode("detail"); }} type="button" variant="outline">
                  继续编辑
                </Button>
                <Button
                  onClick={() => { if (pendingCard) handleOpenCard(pendingCard, true); }}
                  type="button"
                  variant="destructive"
                >
                  放弃修改并切换
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
          <CharacterCardGallery
            activeCardId={activeCard.active_card_id}
            cards={galleryCards}
            dirtyCardId={hasUnsavedChanges ? draftCard.meta.card_id : null}
            disabled={isSaving}
            selectedCardId={selectedCard.meta.card_id}
            onOpenCard={handleOpenCard}
          />
        </div>
      ) : (
        <div className="space-y-6">
          <div className="space-y-4">
            <Button onClick={() => setViewMode("gallery")} type="button" variant="outline">
              返回角色库
            </Button>
            <PageHeader title={draftCard.meta.name || "未命名角色"} description={draftCard.meta.title || "未填写卡片标题 / 人物画像"} />
          </div>
          {showErrorBanner ? (
            <InlineBanner
              message={errorMessage}
              onDismiss={() => setIsErrorDismissed(true)}
              tone="error"
            />
          ) : null}
          {localValidationError !== null ? (
            <InlineBanner
              message={localValidationError}
              onDismiss={() => setLocalValidationError(null)}
              tone="error"
            />
          ) : null}
          {showWarningBanner ? (
            <InlineBanner
              message={warningMessage}
              onDismiss={() => setIsWarningDismissed(true)}
              tone="warning"
            />
          ) : null}
          {showEffectBanner ? (
            <InlineBanner
              message={activeCard.effect_message}
              onDismiss={() => setIsEffectDismissed(true)}
              tone="success"
            />
          ) : null}
        </div>
      )}

      <div
        className={viewMode === "detail" ? "grid gap-6 xl:grid-cols-[minmax(0,1fr)_320px]" : undefined}
        hidden={viewMode !== "detail"}
      >
        <form className="min-w-0" onSubmit={(event) => void handleSave(event)}>
          <Card>
            {viewMode === "detail" ? (
              <CardHeader>
                <CardTitle>{activeSection.label}</CardTitle>
                <CardDescription>{activeSection.description}</CardDescription>
              </CardHeader>
            ) : null}
            <CardContent className="min-w-0 space-y-5">
              {viewMode === "detail" ? (
                <>
                  <div className="sticky top-3 z-20 flex flex-wrap items-center gap-2 rounded-lg border bg-card/95 p-3 shadow-sm backdrop-blur">
                    <Button disabled={isSaving} type="submit">
                      {isSaving ? "保存中…" : "保存当前卡"}
                    </Button>
                    {isCardDraftDirty && !effectiveWakeResponseDirty && !isCurrentCardActive ? (
                      <Button
                        disabled={isSaving}
                        onClick={() => void handleSaveAndActivate()}
                        type="button"
                        variant="secondary"
                      >
                        保存并激活
                      </Button>
                    ) : null}
                    <Button
                      disabled={isSaving || hasUnsavedChanges}
                      onClick={() => void onActivate(draftCard.meta.card_id)}
                      title={hasUnsavedChanges ? "请先保存修改后再激活此角色卡" : undefined}
                      type="button"
                      variant="outline"
                    >
                      激活卡
                    </Button>
                    <Button
                      disabled={isSaving || hasUnsavedChanges || onApplyVoice === undefined}
                      onClick={() => void onApplyVoice?.(draftCard.meta.card_id)}
                      title={hasUnsavedChanges ? "请先保存修改后再应用此角色语音" : undefined}
                      type="button"
                      variant="outline"
                    >
                      应用此角色语音
                    </Button>
                    <Button
                      disabled={isSaving || hasUnsavedChanges}
                      onClick={() =>
                        void onClone({
                          source_card_id: draftCard.meta.card_id,
                          card_id: buildCloneCardId(draftCard.meta.card_id, cardsPayload.cards),
                          name: draftCard.meta.name,
                          title: draftCard.meta.title
                        })
                      }
                      title={hasUnsavedChanges ? "请先保存修改后再复制角色卡" : undefined}
                      type="button"
                      variant="outline"
                    >
                      复制当前卡
                    </Button>
                    {hasUnsavedChanges ? (
                      <div className="ml-auto flex flex-wrap items-center gap-2">
                        <Badge variant="warning">
                          {effectiveWakeResponseDirty && !isCardDraftDirty
                            ? "唤醒回复未保存 · 需在唤醒入口单独保存"
                            : "未保存 · 保存后可激活"}
                        </Badge>
                        <Button
                          className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                          disabled={isSaving}
                          onClick={() => setConfirmDiscardOpen(true)}
                          size="sm"
                          type="button"
                          variant="ghost"
                        >
                          还原修改
                        </Button>
                      </div>
                    ) : null}
                  </div>

                  <nav aria-label="角色卡制作阶段" className="flex gap-1 overflow-x-auto border-b pb-3">
                    {CHARACTER_CARD_SECTIONS.map((section) => (
                      <Button
                        aria-current={section.id === activeSectionId ? "step" : undefined}
                        className="shrink-0"
                        size="sm"
                        key={section.id}
                        onClick={() => setActiveSectionId(section.id)}
                        type="button"
                        variant={section.id === activeSectionId ? "secondary" : "ghost"}
                      >
                        {section.label}
                      </Button>
                    ))}
                  </nav>
                </>
              ) : null}

              <div className="space-y-6">
                {viewMode === "detail" && activeSectionId === "identity" ? (
                  <IdentitySectionEditor card={draftCard} onTextChange={handleTextChanged} />
                ) : null}
                {viewMode === "detail" && activeSectionId === "background_context" ? (
                  <BackgroundContextSectionEditor
                    card={draftCard}
                    onTermsChange={handleBackgroundContextChanged}
                    rowKeyEpoch={rowKeyEpoch}
                  />
                ) : null}
                {viewMode === "detail" && activeSectionId === "inner_core" ? (
                  <InnerCoreSectionEditor card={draftCard} onListChange={handleListChanged} onTextChange={handleTextChanged} />
                ) : null}
                {viewMode === "detail" && activeSectionId === "relationships" ? (
                  <RelationshipsSectionEditor
                    card={draftCard}
                    onListChange={handleListChanged}
                    onRelationshipsChange={handleRelationshipsChanged}
                    onTextChange={handleTextChanged}
                    rowKeyEpoch={rowKeyEpoch}
                  />
                ) : null}
                {viewMode === "detail" && activeSectionId === "voiceprint" ? (
                  <VoiceprintSectionEditor
                    card={draftCard}
                    emotionGradingError={emotionGradingValidation.error}
                    emotionGradingText={emotionGradingText}
                    onEmotionGradingChange={handleEmotionGradingChanged}
                    onExamplesChange={handleExamplesChanged}
                    onListChange={handleListChanged}
                    onTextChange={handleTextChanged}
                    rowKeyEpoch={rowKeyEpoch}
                  />
                ) : null}
                {viewMode === "detail" && activeSectionId === "streamvox_examples" ? (
                  <StreamVoxExamplesSectionEditor
                    card={draftCard}
                    characterAuthoringEnabled={characterAuthoringEnabled}
                    disabled={
                      isSaving ||
                      !characterAuthoringEnabled ||
                      onGenerateStreamVoxExamples === undefined
                    }
                    generationMessage={streamVoxExampleMessage}
                    isGenerating={isGeneratingExamples}
                    onExamplesChange={handleStreamVoxExamplesChanged}
                    onGenerate={() => void handleGenerateStreamVoxExamples()}
                    onTargetModelChange={setStreamVoxExampleTargetModel}
                    rowKeyEpoch={rowKeyEpoch}
                    targetModel={streamVoxExampleTargetModel}
                  />
                ) : null}
                {viewMode === "detail" && activeSectionId === "model_constraints" ? (
                  <ModelConstraintsSectionEditor card={draftCard} onTextChange={handleTextChanged} />
                ) : null}
                {/* 唤醒回复拥有独立保存动作，在切换编辑阶段或暂时返回图库期间保持挂载，避免静默丢失未保存草稿。 */}
                <div hidden={viewMode !== "detail" || activeSectionId !== "wake_entry"}>
                  <WakeEntrySectionEditor
                    card={draftCard}
                    characterAuthoringEnabled={characterAuthoringEnabled}
                    isBusy={isSaving}
                    isWakeResponseLoading={isLoading}
                    onDeleteWakeResponseItem={onDeleteWakeResponseItem}
                    onGenerateWakeResponse={onGenerateWakeResponse}
                    onKeywordsChange={handleWakewordKeywordsChanged}
                    onRetryLoadWakeResponse={
                      onSelectCard !== undefined
                        ? () => {
                            void onSelectCard(draftCard.meta.card_id);
                          }
                        : undefined
                    }
                    onSaveWakeResponse={onSaveWakeResponse}
                    onSynthesizeWakeResponse={onSynthesizeWakeResponse}
                    onWakeResponseDirtyChange={setIsWakeResponseDirty}
                    rowKeyEpoch={rowKeyEpoch}
                    wakeResponseConfig={wakeResponseConfig}
                    wakeResponseMatchesCard={wakeResponseMatchesCard}
                    wakeResponseResetVersion={wakeResponseResetVersion}
                  />
                </div>
                {viewMode === "detail" && activeSectionId === "voice_binding" ? (
                  <VoiceBindingSectionEditor
                    baseUrl={baseUrl}
                    card={draftCard}
                    inferenceOptionsError={inferenceOptionsValidation.error}
                    inferenceOptionsText={inferenceOptionsText}
                    isBusy={isSaving}
                    calibrationMessage={voiceCaptionCalibrationMessage}
                    onInferenceOptionsChange={handleVoiceInferenceOptionsChanged}
                    onSeedTextChange={handleSeedTextChanged}
                    onTextChange={handleTextChanged}
                    onVoiceCaptionCalibration={handleVoiceCaptionCalibration}
                    onVoiceReferenceSelected={handleVoiceReferenceSelected}
                    seedError={seedValidation.error}
                    seedText={seedText}
                    uploadMessage={voiceReferenceUploadMessage}
                    voiceReferenceDisplayName={voiceReferenceDisplayName}
                    voiceMatchStatus={hideVoiceStatusUntilSave ? null : activeCard.voice_match_status}
                  />
                ) : null}
              </div>

            </CardContent>
          </Card>
        </form>

        {viewMode === "detail" ? (
          <aside className="space-y-6">
            <CoverPanel
              card={draftCard}
              disabled={isSaving}
              onDeleteCover={onDeleteCover}
              onUploadCover={handleCoverSourceSelected}
            />
            {coverLocalError !== null ? (
              <InlineBanner
                message={coverLocalError}
                onDismiss={() => setCoverLocalError(null)}
                tone="error"
              />
            ) : null}
            <PreviewPanel card={draftCard} sharedWorldCanon={activeCard.shared_world_canon} />
            <ValidationPanel payload={activeCard} />
          </aside>
        ) : null}
      </div>

      {viewMode === "detail" ? (
        <>
          <ConfirmDialog
            confirmLabel="放弃修改"
            description={`确定将「${draftCard.meta.name || "当前角色卡"}」恢复到上次保存的内容吗？未保存的编辑将被丢弃。`}
            onConfirm={handleRestoreSavedDraft}
            onOpenChange={setConfirmDiscardOpen}
            open={confirmDiscardOpen}
            title="还原未保存修改"
            variant="destructive"
          />
          {coverDraft !== null ? (
            <CoverCropperDialog
              disabled={isSaving}
              externalErrorMessage={coverUploadAttempted ? errorMessage : null}
              onCancel={closeCoverDraft}
              onConfirm={handleCroppedCoverConfirmed}
              onError={setCoverLocalError}
              preview={coverDraft}
            />
          ) : null}
        </>
      ) : null}
    </section>
  );
}
