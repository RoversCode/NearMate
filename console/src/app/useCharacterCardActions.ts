import { useRef, useState } from "react";

import type {
  CharacterCard,
  CharacterCardClonePayload,
  CharacterCardPayload,
  CharacterCardStreamVoxExampleSet,
  CharacterCardVoiceReferenceUploadResult,
  CharacterVoiceStatusPayload
} from "../api/contracts/characterCards";
import type { StreamVoxRuntimeState } from "../api/contracts/streamvox";
import {
  activateCharacterCard,
  applyCharacterCardVoice,
  calibrateCharacterCardVoiceCaption,
  cloneCharacterCard,
  deleteCharacterCardCover,
  fetchCharacterCards,
  fetchCharacterCardVoiceStatus,
  generateCharacterCardStreamVoxExamples,
  updateCharacterCard,
  uploadCharacterCardCover,
  uploadCharacterCardVoiceReference
} from "../api/services/characterCards";
import { fetchStreamVoxRuntime } from "../api/services/streamvox";
import { fetchWakeResponseConfig } from "../api/services/wakeResponse";
import { formatSavedRefreshWarning } from "../lib/mutationFeedback";
import type { ConsoleActionContext } from "./consoleActionTypes";
import { initialConsoleData, type ConsoleData } from "./consoleTypes";

type PendingVoiceSyncActivation = {
  cardId: string;
  cardName: string;
};

export type CharacterCardActionsState = {
  isSavingCharacterCard: boolean;
  characterCardSaveErrorMessage: string | null;
  characterCardSaveWarningMessage: string | null;
  pendingVoiceSyncActivation: PendingVoiceSyncActivation | null;
  handleSaveCharacterCard: (card: CharacterCard) => Promise<CharacterCardPayload | null>;
  handleActivateCharacterCard: (cardId: string) => Promise<void>;
  confirmActivateCharacterCard: (applyVoice: boolean) => Promise<void>;
  cancelActivateCharacterCard: () => void;
  handleUploadCharacterCardVoiceReference: (
    cardId: string,
    audioFile: File
  ) => Promise<CharacterCardVoiceReferenceUploadResult>;
  handleApplyCharacterCardVoice: (cardId: string) => Promise<void>;
  handleCalibrateCharacterCardVoiceCaption: (cardId: string) => Promise<CharacterCardPayload>;
  handleGenerateCharacterCardStreamVoxExamples: (
    cardId: string,
    targetModel: string,
    card: CharacterCard
  ) => Promise<CharacterCardStreamVoxExampleSet>;
  handleCloneCharacterCard: (payload: CharacterCardClonePayload) => Promise<void>;
  handleUploadCharacterCardCover: (cardId: string, imageFile: File) => Promise<boolean>;
  handleDeleteCharacterCardCover: (cardId: string) => Promise<void>;
};

/**
 * 管理角色卡编辑、激活和资产同步动作。
 *
 * Args:
 *   context: 控制台公共上下文。
 *
 * Returns:
 *   角色卡相关的保存状态与提交方法。
 */
export function useCharacterCardActions({
  baseUrl,
  consoleData,
  setConsoleData,
  refreshSettingsSnapshot
}: ConsoleActionContext): CharacterCardActionsState {
  const [isSavingCharacterCard, setIsSavingCharacterCard] = useState(false);
  const [characterCardSaveErrorMessage, setCharacterCardSaveErrorMessage] = useState<string | null>(null);
  const [characterCardSaveWarningMessage, setCharacterCardSaveWarningMessage] = useState<string | null>(null);
  const [pendingVoiceSyncActivation, setPendingVoiceSyncActivation] = useState<PendingVoiceSyncActivation | null>(null);
  // React state 在同一事件帧内不会立即更新；使用同步 ref 防止双击并发触发重复写请求。
  const characterCardSaveInFlightRef = useRef(false);

  function acquireSaveLock(): boolean {
    if (characterCardSaveInFlightRef.current) {
      return false;
    }
    characterCardSaveInFlightRef.current = true;
    setIsSavingCharacterCard(true);
    setCharacterCardSaveErrorMessage(null);
    setCharacterCardSaveWarningMessage(null);
    return true;
  }

  function releaseSaveLock(): void {
    characterCardSaveInFlightRef.current = false;
    setIsSavingCharacterCard(false);
  }

  /**
   * 保存角色卡并返回权威结果，供编辑页保留请求期间新增的草稿。
   *
   * Args:
   *   card: 本次明确提交的完整角色卡。
   *
   * Returns:
   *   保存成功的角色卡快照；失败或已有保存时返回 null。
   */
  async function handleSaveCharacterCard(card: CharacterCard): Promise<CharacterCardPayload | null> {
    if (!acquireSaveLock()) {
      return null;
    }

    try {
      const nextPayload = await updateCharacterCard(baseUrl, card.meta.card_id, card);
      // PUT 已经是成功提交点；立即同步 characterCards.cards 与当前激活卡，
      // 防止附属列表查询期间或查询失败时 savedCard 停在旧基线，同时避免非激活卡污染 activeCharacterCard。
      setConsoleData((currentData) => applyCharacterCardWritePayload(currentData, nextPayload, "replace"));

      try {
        const nextCards = await fetchCharacterCards(baseUrl);
        setConsoleData((currentData) =>
          applyCharacterCardWritePayload(
            { ...currentData, characterCards: nextCards },
            nextPayload,
            "replace"
          )
        );
      } catch (refreshError) {
        setCharacterCardSaveWarningMessage(formatSavedRefreshWarning(refreshError, "角色卡列表暂时不可用"));
      }
      return nextPayload;
    } catch (error) {
      setCharacterCardSaveErrorMessage(error instanceof Error ? error.message : "未知角色卡保存错误");
      return null;
    } finally {
      releaseSaveLock();
    }
  }

  /**
   * 发起角色卡激活：若声明的语音与当前运行语音未匹配，先弹出三选项确认框，由用户决定同步、仅激活或取消。
   *
   * Args:
   *   cardId: 待激活角色卡编号。
   *
   * Returns:
   *   需要用户选择语音同步策略时挂起确认状态；否则直接完成激活。
   */
  async function handleActivateCharacterCard(cardId: string): Promise<void> {
    if (!acquireSaveLock()) {
      return;
    }

    const refreshWarnings: string[] = [];
    try {
      const voiceStatus = await fetchCharacterCardVoiceStatus(baseUrl, cardId);
      if (shouldPromptCharacterVoiceSync(voiceStatus)) {
        const matchedCard = consoleData.characterCards?.cards.find((item) => item.meta.card_id === cardId)
          ?? (consoleData.activeCharacterCard?.card?.meta.card_id === cardId ? consoleData.activeCharacterCard.card : null);
        setPendingVoiceSyncActivation({
          cardId,
          cardName: matchedCard?.meta.name ?? cardId
        });
        releaseSaveLock();
        return;
      }
    } catch (voiceStatusError) {
      // 语音状态只是激活前的提示信息；语音服务暂时不可用时仍允许切换角色卡。
      refreshWarnings.push(
        `角色卡语音状态暂时不可用，已跳过自动同步：${toErrorMessage(voiceStatusError, "请稍后重试")}`
      );
    }

    await executeActivateCharacterCard(cardId, false, refreshWarnings);
  }

  /**
   * 在三选项语音同步弹窗中确认“激活并同步语音”或“仅激活角色卡”。
   *
   * Args:
   *   applyVoice: 为 true 时同步切换当前语音；为 false 时仅激活角色卡。
   *
   * Returns:
   *   激活完成后关闭确认弹窗。
   */
  async function confirmActivateCharacterCard(applyVoice: boolean): Promise<void> {
    if (pendingVoiceSyncActivation === null || !acquireSaveLock()) {
      return;
    }
    const { cardId } = pendingVoiceSyncActivation;
    await executeActivateCharacterCard(cardId, applyVoice, []);
    setPendingVoiceSyncActivation(null);
  }

  /** 取消语音未匹配时的角色卡激活，确保不产生任何激活副作用。 */
  function cancelActivateCharacterCard(): void {
    if (characterCardSaveInFlightRef.current) {
      return;
    }
    setPendingVoiceSyncActivation(null);
  }

  /** 执行真正的角色卡激活及可选语音同步，并在最后统一释放保存锁。 */
  async function executeActivateCharacterCard(
    cardId: string,
    shouldApplyCharacterVoice: boolean,
    initialWarnings: string[]
  ): Promise<void> {
    try {
      const refreshWarnings = [...initialWarnings];
      const nextPayload = await activateCharacterCard(baseUrl, cardId);
      let nextActiveCard = nextPayload;
      const nextRuntime: StreamVoxRuntimeState | null = consoleData.streamVoxRuntime;

      // 激活接口已经完成持久化；先采用它返回的当前角色，避免后续附属读取失败
      // 时把一次成功激活误报成失败。
      setConsoleData((currentData) => applyCharacterCardWritePayload(currentData, nextPayload, "replace"));
      // 激活本身已经提交了共享设置事务；先同步 revision，再读取角色卡附属
      // 视图。附属读取失败时也不能让下一次普通设置继续携带旧版本。
      try {
        const refreshedSettings = await refreshSettingsSnapshot(nextPayload.settings);
        if (refreshedSettings === null) {
          refreshWarnings.push(formatSavedRefreshWarning(null, "设置快照暂时不可用"));
        }
      } catch (refreshError) {
        refreshWarnings.push(formatSavedRefreshWarning(refreshError, "设置快照暂时不可用"));
      }

      if (shouldApplyCharacterVoice) {
        try {
          const nextVoiceStatus = await applyCharacterCardVoice(baseUrl, cardId);
          // 语音应用是第二个独立设置事务，必须再次接收它生成的 revision。
          try {
            const refreshedSettings = await refreshSettingsSnapshot(nextVoiceStatus.settings);
            if (refreshedSettings === null) {
              refreshWarnings.push(formatSavedRefreshWarning(null, "设置快照暂时不可用"));
            }
          } catch (refreshError) {
            refreshWarnings.push(formatSavedRefreshWarning(refreshError, "设置快照暂时不可用"));
          }
          nextActiveCard = {
            ...nextPayload,
            voice_match_status: nextVoiceStatus.voice_match_status,
            // 语音应用是第二个独立设置事务；把它返回的提交点一起留在
            // 当前角色响应中，避免后续调用方继续携带激活阶段的旧快照。
            settings: nextVoiceStatus.settings ?? nextPayload.settings,
            effect_message:
              nextVoiceStatus.voice_match_status === "matched" ? "角色卡已激活，角色语音已应用" : nextPayload.effect_message
          };
          setConsoleData((currentData) => applyCharacterCardWritePayload(currentData, nextActiveCard, "replace"));
        } catch (voiceError) {
          // 角色卡激活和语音应用是两个提交点；前者成功后，后者失败不能把
          // 已经切换的当前角色回滚成“激活失败”。
          refreshWarnings.push(`角色卡已激活，但语音应用失败：${toErrorMessage(voiceError, "请稍后重试")}`);
        }
      }

      const [cardsResult, wakeResponseResult] = await Promise.allSettled([
        fetchCharacterCards(baseUrl),
        fetchWakeResponseConfig(baseUrl, cardId)
      ]);
      const runtimeResult = shouldApplyCharacterVoice
        ? (await Promise.allSettled([fetchStreamVoxRuntime(baseUrl)]))[0]
        : undefined;
      const nextCards = cardsResult.status === "fulfilled" ? cardsResult.value : undefined;
      const nextWakeResponseConfig = wakeResponseResult.status === "fulfilled" ? wakeResponseResult.value : undefined;
      if (cardsResult.status === "rejected") {
        refreshWarnings.push(formatSavedRefreshWarning(cardsResult.reason, "角色卡列表暂时不可用"));
      }
      if (wakeResponseResult.status === "rejected") {
        refreshWarnings.push(formatSavedRefreshWarning(wakeResponseResult.reason, "唤醒回复暂时不可用"));
      }
      if (runtimeResult?.status === "rejected") {
        refreshWarnings.push(formatSavedRefreshWarning(runtimeResult.reason, "语音服务状态暂时不可用"));
      }

      setConsoleData((currentData) => {
        const shouldResetWakeResponse =
          nextWakeResponseConfig === undefined && currentData.wakeResponseCardId !== cardId;
        return {
          ...currentData,
          characterCards: nextCards ?? currentData.characterCards,
          activeCharacterCard: nextActiveCard,
          streamVoxRuntime: runtimeResult?.status === "fulfilled" ? runtimeResult.value : nextRuntime,
          wakeResponseCardId:
            nextWakeResponseConfig !== undefined
              ? cardId
              : shouldResetWakeResponse
                ? null
                : currentData.wakeResponseCardId,
          wakeResponseConfig:
            nextWakeResponseConfig !== undefined
              ? nextWakeResponseConfig
              : shouldResetWakeResponse
                ? initialConsoleData.wakeResponseConfig
                : currentData.wakeResponseConfig
        };
      });
      if (refreshWarnings.length > 0) {
        setCharacterCardSaveWarningMessage(refreshWarnings.join("；"));
      }
    } catch (error) {
      setCharacterCardSaveErrorMessage(error instanceof Error ? error.message : "未知角色卡激活错误");
    } finally {
      releaseSaveLock();
    }
  }

  async function handleUploadCharacterCardVoiceReference(
    cardId: string,
    audioFile: File
  ): Promise<CharacterCardVoiceReferenceUploadResult> {
    if (!acquireSaveLock()) {
      throw new Error("角色卡正在保存中，请稍后再上传参考音频");
    }

    try {
      return await uploadCharacterCardVoiceReference(baseUrl, cardId, audioFile);
    } catch (error) {
      setCharacterCardSaveErrorMessage(error instanceof Error ? error.message : "未知角色卡参考音频上传错误");
      throw error;
    } finally {
      releaseSaveLock();
    }
  }

  async function handleApplyCharacterCardVoice(cardId: string): Promise<void> {
    if (!acquireSaveLock()) {
      return;
    }

    try {
      const voiceStatus = await applyCharacterCardVoice(baseUrl, cardId);
      const nextActiveCard = mergeAppliedVoiceStatus(consoleData.activeCharacterCard, cardId, voiceStatus);
      // 语音应用响应本身已经是成功提交点；先写入当前卡的匹配状态，避免后续
      // 列表或 runtime 读取失败时把成功应用误报成失败。
      setConsoleData((currentData) => ({
        ...currentData,
        activeCharacterCard: mergeAppliedVoiceStatus(currentData.activeCharacterCard, cardId, voiceStatus)
      }));
      // 语音应用已经推进全局 settings_revision；附属角色卡或 runtime 查询
      // 即使随后失败，也不能丢掉这次提交点版本。
      let settingsRefreshWarning: string | null = null;
      try {
        const refreshedSettings = await refreshSettingsSnapshot(voiceStatus.settings);
        if (refreshedSettings === null) {
          settingsRefreshWarning = formatSavedRefreshWarning(null, "设置快照暂时不可用");
        }
      } catch (refreshError) {
        settingsRefreshWarning = formatSavedRefreshWarning(refreshError, "设置快照暂时不可用");
      }
      const [cardsResult, runtimeResult] = await Promise.allSettled([
        fetchCharacterCards(baseUrl),
        fetchStreamVoxRuntime(baseUrl)
      ]);
      const refreshWarnings: string[] = settingsRefreshWarning === null ? [] : [settingsRefreshWarning];
      if (cardsResult.status === "rejected") {
        refreshWarnings.push(formatSavedRefreshWarning(cardsResult.reason, "角色卡列表暂时不可用"));
      }
      if (runtimeResult.status === "rejected") {
        refreshWarnings.push(formatSavedRefreshWarning(runtimeResult.reason, "StreamVox 状态暂时不可用"));
      }

      setConsoleData((currentData) => ({
        ...currentData,
        characterCards: cardsResult.status === "fulfilled" ? cardsResult.value : currentData.characterCards,
        activeCharacterCard:
          mergeAppliedVoiceStatus(currentData.activeCharacterCard, cardId, voiceStatus) ?? nextActiveCard,
        streamVoxRuntime: runtimeResult.status === "fulfilled" ? runtimeResult.value : currentData.streamVoxRuntime
      }));
      if (refreshWarnings.length > 0) {
        setCharacterCardSaveWarningMessage(refreshWarnings.join("；"));
      }
    } catch (error) {
      setCharacterCardSaveErrorMessage(error instanceof Error ? error.message : "未知角色语音应用错误");
    } finally {
      releaseSaveLock();
    }
  }

  async function handleCalibrateCharacterCardVoiceCaption(cardId: string): Promise<CharacterCardPayload> {
    if (!acquireSaveLock()) {
      throw new Error("角色卡正在保存中，请稍后再测算字幕语速");
    }

    try {
      const nextPayload = await calibrateCharacterCardVoiceCaption(baseUrl, cardId);
      // 校准接口已经返回包含新字幕节奏的角色卡；立即同步到列表与（若是当前激活卡）activeCharacterCard。
      setConsoleData((currentData) => applyCharacterCardWritePayload(currentData, nextPayload, "replace"));
      // 字幕校准与普通设置共享 revision，先同步权威快照再读取角色卡列表。
      let settingsRefreshWarning: string | null = null;
      try {
        const refreshedSettings = await refreshSettingsSnapshot(nextPayload.settings);
        if (refreshedSettings === null) {
          settingsRefreshWarning = formatSavedRefreshWarning(null, "设置快照暂时不可用");
        }
      } catch (refreshError) {
        settingsRefreshWarning = formatSavedRefreshWarning(refreshError, "设置快照暂时不可用");
      }
      const refreshWarnings: string[] = settingsRefreshWarning === null ? [] : [settingsRefreshWarning];
      try {
        const nextCards = await fetchCharacterCards(baseUrl);
        setConsoleData((currentData) =>
          applyCharacterCardWritePayload(
            { ...currentData, characterCards: nextCards },
            nextPayload,
            "replace"
          )
        );
      } catch (refreshError) {
        refreshWarnings.push(formatSavedRefreshWarning(refreshError, "角色卡列表暂时不可用"));
      }
      if (refreshWarnings.length > 0) {
        setCharacterCardSaveWarningMessage(refreshWarnings.join("；"));
      }
      return nextPayload;
    } catch (error) {
      setCharacterCardSaveErrorMessage(error instanceof Error ? error.message : "未知角色字幕语速测算错误");
      throw error;
    } finally {
      releaseSaveLock();
    }
  }

  async function handleCloneCharacterCard(payload: CharacterCardClonePayload): Promise<void> {
    if (!acquireSaveLock()) {
      return;
    }

    try {
      const nextPayload = await cloneCharacterCard(baseUrl, payload);
      setConsoleData((currentData) => applyCharacterCardWritePayload(currentData, nextPayload, "clone"));
      try {
        const nextCards = await fetchCharacterCards(baseUrl);
        setConsoleData((currentData) =>
          applyCharacterCardWritePayload(
            { ...currentData, characterCards: nextCards },
            nextPayload,
            "clone"
          )
        );
      } catch (refreshError) {
        setCharacterCardSaveWarningMessage(formatSavedRefreshWarning(refreshError, "角色卡列表暂时不可用"));
      }
    } catch (error) {
      setCharacterCardSaveErrorMessage(error instanceof Error ? error.message : "未知角色卡复制错误");
    } finally {
      releaseSaveLock();
    }
  }

  /**
   * 上传裁剪后的角色卡封面照片。
   *
   * Args:
   *   cardId: 目标角色卡编号。
   *   imageFile: 裁剪生成的封面文件。
   *
   * Returns:
   *   上传成功并同步状态时返回 true；已有保存或请求失败时返回 false，供裁剪弹窗保留构图。
   */
  async function handleUploadCharacterCardCover(cardId: string, imageFile: File): Promise<boolean> {
    if (!acquireSaveLock()) {
      return false;
    }

    try {
      const nextPayload = await uploadCharacterCardCover(baseUrl, cardId, imageFile);
      setConsoleData((currentData) => applyCharacterCardWritePayload(currentData, nextPayload, "replace"));
      try {
        const nextCards = await fetchCharacterCards(baseUrl);
        setConsoleData((currentData) =>
          applyCharacterCardWritePayload(
            { ...currentData, characterCards: nextCards },
            nextPayload,
            "replace"
          )
        );
      } catch (refreshError) {
        setCharacterCardSaveWarningMessage(formatSavedRefreshWarning(refreshError, "角色卡列表暂时不可用"));
      }
      return true;
    } catch (error) {
      setCharacterCardSaveErrorMessage(error instanceof Error ? error.message : "未知角色卡封面上传错误");
      return false;
    } finally {
      releaseSaveLock();
    }
  }

  async function handleDeleteCharacterCardCover(cardId: string): Promise<void> {
    if (!acquireSaveLock()) {
      return;
    }

    try {
      const nextPayload = await deleteCharacterCardCover(baseUrl, cardId);
      setConsoleData((currentData) => applyCharacterCardWritePayload(currentData, nextPayload, "replace"));
      try {
        const nextCards = await fetchCharacterCards(baseUrl);
        setConsoleData((currentData) =>
          applyCharacterCardWritePayload(
            { ...currentData, characterCards: nextCards },
            nextPayload,
            "replace"
          )
        );
      } catch (refreshError) {
        setCharacterCardSaveWarningMessage(formatSavedRefreshWarning(refreshError, "角色卡列表暂时不可用"));
      }
    } catch (error) {
      setCharacterCardSaveErrorMessage(error instanceof Error ? error.message : "未知角色卡封面删除错误");
    } finally {
      releaseSaveLock();
    }
  }

  return {
    isSavingCharacterCard,
    characterCardSaveErrorMessage,
    characterCardSaveWarningMessage,
    pendingVoiceSyncActivation,
    handleSaveCharacterCard,
    handleActivateCharacterCard,
    confirmActivateCharacterCard,
    cancelActivateCharacterCard,
    handleUploadCharacterCardVoiceReference,
    handleApplyCharacterCardVoice,
    handleCalibrateCharacterCardVoiceCaption,
    handleGenerateCharacterCardStreamVoxExamples: (cardId, targetModel, card) =>
      generateCharacterCardStreamVoxExamples(baseUrl, cardId, targetModel, card),
    handleCloneCharacterCard,
    handleUploadCharacterCardCover,
    handleDeleteCharacterCardCover
  };
}

/**
 * 将角色卡写操作的权威返回同步进列表与当前激活卡，防止非激活卡覆盖 activeCharacterCard。
 *
 * Args:
 *   currentData: 控制台当前完整状态。
 *   nextPayload: 单卡写接口返回的最新卡片快照。
 *   mode: replace 替换已有条目，clone 在不存在时追加新条目。
 *
 * Returns:
 *   savedCard 与已落盘事实对齐、且 activeCharacterCard 仅对应真实激活卡的下一状态。
 */
function applyCharacterCardWritePayload(
  currentData: ConsoleData,
  nextPayload: CharacterCardPayload,
  mode: "replace" | "clone"
): ConsoleData {
  const updatedCard = nextPayload.card;
  const nextCharacterCards = (() => {
    if (currentData.characterCards === null || updatedCard === null) {
      return currentData.characterCards;
    }
    const exists = currentData.characterCards.cards.some(
      (item) => item.meta.card_id === updatedCard.meta.card_id
    );
    const cards = exists
      ? currentData.characterCards.cards.map((item) =>
          item.meta.card_id === updatedCard.meta.card_id ? updatedCard : item
        )
      : mode === "clone"
        ? [...currentData.characterCards.cards, updatedCard]
        : currentData.characterCards.cards;
    return {
      ...currentData.characterCards,
      active_card_id: nextPayload.active_card_id,
      cards
    };
  })();

  const isTargetActiveCard =
    updatedCard !== null && updatedCard.meta.card_id === nextPayload.active_card_id;
  const nextActiveCharacterCard = (() => {
    if (isTargetActiveCard) {
      const preservedVoiceMatchStatus =
        nextPayload.voice_match_status !== null
          ? nextPayload.voice_match_status
          : currentData.activeCharacterCard?.card?.meta.card_id === updatedCard.meta.card_id
            ? currentData.activeCharacterCard.voice_match_status
            : null;
      return {
        ...nextPayload,
        voice_match_status: preservedVoiceMatchStatus
      };
    }
    if (currentData.activeCharacterCard === null) {
      return null;
    }
    // 非激活卡保存/复制/封面更新绝不能替换 activeCharacterCard.card，否则 StreamVox 捕获音色会误投非激活卡触发 409。
    return {
      ...currentData.activeCharacterCard,
      active_card_id: nextPayload.active_card_id,
      effect_message: nextPayload.effect_message ?? currentData.activeCharacterCard.effect_message
    };
  })();

  return {
    ...currentData,
    characterCards: nextCharacterCards,
    activeCharacterCard: nextActiveCharacterCard
  };
}

function shouldPromptCharacterVoiceSync(voiceStatus: CharacterVoiceStatusPayload): boolean {
  const expectedVoice = voiceStatus.expected;
  return (
    voiceStatus.voice_match_status !== "matched" &&
    expectedVoice.reference_audio_path !== null &&
    expectedVoice.prompt_text.trim().length > 0
  );
}

function mergeAppliedVoiceStatus(
  activeCard: CharacterCardPayload | null,
  appliedCardId: string,
  voiceStatus: CharacterVoiceStatusPayload
): CharacterCardPayload | null {
  if (activeCard?.card?.meta.card_id !== appliedCardId) {
    return activeCard;
  }

  return {
    ...activeCard,
    voice_match_status: voiceStatus.voice_match_status,
    effect_message: voiceStatus.voice_match_status === "matched" ? "角色语音已应用" : activeCard.effect_message
  };
}

/**
 * 把附属操作异常收窄成可展示文字。
 *
 * Args:
 *   error: 异步角色卡操作抛出的未知异常。
 *   fallback: 异常不是 Error 时使用的稳定说明。
 *
 * Returns:
 *   一段适合拼接到保存提示中的错误文字。
 */
function toErrorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message.trim().length > 0 ? error.message : fallback;
}
