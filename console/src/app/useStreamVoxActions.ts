import { useRef, useState } from "react";

import type { StreamVoxConfigPayload, StreamVoxCreateRolePayload, StreamVoxPreviewRolePayload, StreamVoxRuntimeState } from "../api/contracts/streamvox";
import {
  createStreamVoxRole,
  deleteStreamVoxRole,
  fetchStreamVoxRuntime,
  previewStreamVoxRole,
  updateStreamVoxConfig
} from "../api/services/streamvox";
import {
  captureCharacterCardVoiceFromRuntime,
  fetchActiveCharacterCard,
  fetchCharacterCards
} from "../api/services/characterCards";
import { formatSavedRefreshWarning } from "../lib/mutationFeedback";
import type { ConsoleActionContext } from "./consoleActionTypes";

export type StreamVoxActionsState = {
  isSavingStreamVox: boolean;
  streamVoxSaveErrorMessage: string | null;
  streamVoxSaveWarningMessage: string | null;
  streamVoxSaveSuccessMessage: string | null;
  clearStreamVoxFeedback: () => void;
  handleSaveStreamVoxConfig: (payload: StreamVoxConfigPayload) => Promise<void>;
  handleCreateStreamVoxRole: (payload: StreamVoxCreateRolePayload) => Promise<boolean>;
  handlePreviewStreamVoxRole: (payload: StreamVoxPreviewRolePayload) => Promise<Blob | null>;
  handleDeleteStreamVoxRole: (roleName: string) => Promise<boolean>;
  handleCaptureStreamVoxVoiceToCharacterCard: () => Promise<void>;
};

/**
 * 管理本地语音运行配置和音色操作，并在写入成功后提供明确反馈。
 *
 * Args:
 *   context: 控制台公共上下文。
 *
 * Returns:
 *   语音保存状态、反馈提示及其提交动作。
 */
export function useStreamVoxActions({
  baseUrl,
  consoleData,
  setConsoleData,
  refreshSettingsSnapshot
}: ConsoleActionContext): StreamVoxActionsState {
  const [isSavingStreamVox, setIsSavingStreamVox] = useState(false);
  const [streamVoxSaveErrorMessage, setStreamVoxSaveErrorMessage] = useState<string | null>(null);
  const [streamVoxSaveWarningMessage, setStreamVoxSaveWarningMessage] = useState<string | null>(null);
  const [streamVoxSaveSuccessMessage, setStreamVoxSaveSuccessMessage] = useState<string | null>(null);
  // 使用同步互斥引用阻断同帧并发点击，避免异步 setState 尚未重绘前发出重复写请求。
  const streamVoxSaveInFlightRef = useRef(false);

  async function handleSaveStreamVoxConfig(payload: StreamVoxConfigPayload): Promise<void> {
    if (streamVoxSaveInFlightRef.current || isSavingStreamVox) {
      return;
    }

    const currentRuntime = consoleData.streamVoxRuntime;
    if (
      currentRuntime !== null &&
      currentRuntime.model === payload.model &&
      currentRuntime.device === payload.device &&
      currentRuntime.llama_backend === payload.llama_backend &&
      currentRuntime.role_name === payload.role_name &&
      currentRuntime.streamvox_seed === payload.streamvox_seed &&
      shallowRecordEqual(currentRuntime.inference_options, payload.inference_options)
    ) {
      setStreamVoxSaveErrorMessage(null);
      setStreamVoxSaveWarningMessage(null);
      return;
    }

    streamVoxSaveInFlightRef.current = true;
    setIsSavingStreamVox(true);
    setStreamVoxSaveErrorMessage(null);
    setStreamVoxSaveWarningMessage(null);
    setStreamVoxSaveSuccessMessage(null);

    try {
      const nextRuntime = await updateStreamVoxConfig(baseUrl, payload);

      setConsoleData((currentData) => ({
        ...currentData,
        streamVoxRuntime: nextRuntime
      }));
      // 语音配置由统一用户设置事务提交，会推进全局版本；必须同步完整快照防止后续提交 409。
      const refreshWarnings: string[] = [];
      try {
        const refreshedSettings = await refreshSettingsSnapshot(nextRuntime.settings);
        if (refreshedSettings === null) {
          refreshWarnings.push(formatSavedRefreshWarning(null, "设置快照暂时不可用"));
        }
      } catch (refreshError) {
        refreshWarnings.push(formatSavedRefreshWarning(refreshError, "设置快照暂时不可用"));
      }
      try {
        await refreshStreamVoxRuntime();
      } catch (refreshError) {
        refreshWarnings.push(formatSavedRefreshWarning(refreshError, "语音服务状态暂时不可用"));
      }
      if (refreshWarnings.length > 0) {
        setStreamVoxSaveWarningMessage(refreshWarnings.join("；"));
      } else {
        setStreamVoxSaveSuccessMessage(`已将「${payload.role_name}」设为当前默认音色。`);
      }
    } catch (error) {
      setStreamVoxSaveErrorMessage(error instanceof Error ? error.message : "未知语音配置保存错误");
    } finally {
      streamVoxSaveInFlightRef.current = false;
      setIsSavingStreamVox(false);
    }
  }

  /**
   * 创建音色并刷新列表，让表单能依据真实保存结果决定是否清空草稿。
   *
   * Args:
   *   payload: 音色名称、参考文本与参考音频。
   *
   * Returns:
   *   创建提交成功返回 true；提交失败或重复提交返回 false。
   */
  async function handleCreateStreamVoxRole(payload: StreamVoxCreateRolePayload): Promise<boolean> {
    if (streamVoxSaveInFlightRef.current || isSavingStreamVox) {
      return false;
    }

    streamVoxSaveInFlightRef.current = true;
    setIsSavingStreamVox(true);
    setStreamVoxSaveErrorMessage(null);
    setStreamVoxSaveWarningMessage(null);
    setStreamVoxSaveSuccessMessage(null);

    try {
      const nextRuntime = await createStreamVoxRole(baseUrl, payload);
      // 创建接口返回的 runtime 已经包含新音色；先写入本地，后续列表刷新失败不能误报创建失败。
      setConsoleData((currentData) => ({
        ...currentData,
        streamVoxRuntime: nextRuntime
      }));
      try {
        await refreshStreamVoxRuntime();
        setStreamVoxSaveSuccessMessage(`已创建音色「${payload.role_name}」。`);
      } catch (refreshError) {
        setStreamVoxSaveWarningMessage(formatSavedRefreshWarning(refreshError, "语音服务状态暂时不可用"));
      }
      return true;
    } catch (error) {
      setStreamVoxSaveErrorMessage(error instanceof Error ? error.message : "未知音色创建错误");
      return false;
    } finally {
      streamVoxSaveInFlightRef.current = false;
      setIsSavingStreamVox(false);
    }
  }

  async function handlePreviewStreamVoxRole(payload: StreamVoxPreviewRolePayload): Promise<Blob | null> {
    if (streamVoxSaveInFlightRef.current || isSavingStreamVox) {
      return null;
    }

    streamVoxSaveInFlightRef.current = true;
    setIsSavingStreamVox(true);
    setStreamVoxSaveErrorMessage(null);
    setStreamVoxSaveWarningMessage(null);
    setStreamVoxSaveSuccessMessage(null);

    try {
      return await previewStreamVoxRole(baseUrl, payload);
    } catch (error) {
      setStreamVoxSaveErrorMessage(error instanceof Error ? error.message : "未知音色试听错误");
      return null;
    } finally {
      streamVoxSaveInFlightRef.current = false;
      setIsSavingStreamVox(false);
    }
  }

  /**
   * 删除指定自定义音色并返回删除结果，供确认弹窗在失败时保持打开并展示错误。
   *
   * Args:
   *   roleName: 待删除的音色名称。
   *
   * Returns:
   *   删除成功返回 true；删除失败或并发占用时返回 false。
   */
  async function handleDeleteStreamVoxRole(roleName: string): Promise<boolean> {
    if (streamVoxSaveInFlightRef.current || isSavingStreamVox) {
      return false;
    }

    streamVoxSaveInFlightRef.current = true;
    setIsSavingStreamVox(true);
    setStreamVoxSaveErrorMessage(null);
    setStreamVoxSaveWarningMessage(null);
    setStreamVoxSaveSuccessMessage(null);

    try {
      const nextRuntime = await deleteStreamVoxRole(baseUrl, roleName);
      // 删除接口返回删除后的完整 runtime；先采用它，避免附属 GET 失败触发重复删除。
      setConsoleData((currentData) => ({
        ...currentData,
        streamVoxRuntime: nextRuntime
      }));
      try {
        await refreshStreamVoxRuntime();
        setStreamVoxSaveSuccessMessage(`已删除音色「${roleName}」。`);
      } catch (refreshError) {
        setStreamVoxSaveWarningMessage(formatSavedRefreshWarning(refreshError, "语音服务状态暂时不可用"));
      }
      return true;
    } catch (error) {
      setStreamVoxSaveErrorMessage(error instanceof Error ? error.message : "未知音色删除错误");
      return false;
    } finally {
      streamVoxSaveInFlightRef.current = false;
      setIsSavingStreamVox(false);
    }
  }

  async function handleCaptureStreamVoxVoiceToCharacterCard(): Promise<void> {
    if (streamVoxSaveInFlightRef.current || isSavingStreamVox) {
      return;
    }

    streamVoxSaveInFlightRef.current = true;
    setIsSavingStreamVox(true);
    setStreamVoxSaveErrorMessage(null);
    setStreamVoxSaveWarningMessage(null);
    setStreamVoxSaveSuccessMessage(null);

    try {
      const activeCard =
        consoleData.activeCharacterCard?.card === undefined || consoleData.activeCharacterCard.card === null
          ? await fetchActiveCharacterCard(baseUrl)
          : consoleData.activeCharacterCard;

      if (activeCard.card === null) {
        throw new Error("当前没有可更新的激活角色卡");
      }

      const cardId = activeCard.card.meta.card_id;
      const nextActiveCard = await captureCharacterCardVoiceFromRuntime(baseUrl, cardId);
      // 捕获接口已经返回更新后的角色卡；先写入当前卡，后续列表读取只负责补齐附属视图。
      setConsoleData((currentData) => ({
        ...currentData,
        activeCharacterCard: nextActiveCard
      }));
      // 角色卡语音捕获已经提交设置事务；先同步 revision，再读取附属列表和 runtime。
      let settingsRefreshWarning: string | null = null;
      try {
        const refreshedSettings = await refreshSettingsSnapshot(nextActiveCard.settings);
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
        refreshWarnings.push(formatSavedRefreshWarning(runtimeResult.reason, "语音服务状态暂时不可用"));
      }

      setConsoleData((currentData) => ({
        ...currentData,
        characterCards: cardsResult.status === "fulfilled" ? cardsResult.value : currentData.characterCards,
        activeCharacterCard: nextActiveCard,
        streamVoxRuntime: runtimeResult.status === "fulfilled" ? runtimeResult.value : currentData.streamVoxRuntime
      }));
      if (refreshWarnings.length > 0) {
        setStreamVoxSaveWarningMessage(refreshWarnings.join("；"));
      } else {
        setStreamVoxSaveSuccessMessage("已将当前语音绑定更新到激活角色卡。");
      }
    } catch (error) {
      setStreamVoxSaveErrorMessage(error instanceof Error ? error.message : "未知角色卡语音更新错误");
    } finally {
      streamVoxSaveInFlightRef.current = false;
      setIsSavingStreamVox(false);
    }
  }

  async function refreshStreamVoxRuntime(): Promise<StreamVoxRuntimeState> {
    const nextRuntime = await fetchStreamVoxRuntime(baseUrl);
    setConsoleData((currentData) => ({
      ...currentData,
      streamVoxRuntime: nextRuntime
    }));
    return nextRuntime;
  }

  function clearStreamVoxFeedback(): void {
    setStreamVoxSaveErrorMessage(null);
    setStreamVoxSaveWarningMessage(null);
    setStreamVoxSaveSuccessMessage(null);
  }

  return {
    isSavingStreamVox,
    streamVoxSaveErrorMessage,
    streamVoxSaveWarningMessage,
    streamVoxSaveSuccessMessage,
    clearStreamVoxFeedback,
    handleSaveStreamVoxConfig,
    handleCreateStreamVoxRole,
    handlePreviewStreamVoxRole,
    handleDeleteStreamVoxRole,
    handleCaptureStreamVoxVoiceToCharacterCard
  };
}

function shallowRecordEqual(left: Record<string, unknown>, right: Record<string, unknown>): boolean {
  const leftKeys = Object.keys(left);
  const rightKeys = Object.keys(right);
  if (leftKeys.length !== rightKeys.length) {
    return false;
  }
  return leftKeys.every((key) => left[key] === right[key]);
}
