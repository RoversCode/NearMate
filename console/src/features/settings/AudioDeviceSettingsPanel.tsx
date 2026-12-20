import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  type AudioDevice,
  type AudioDeviceApplyResult,
  type AudioDeviceSelectionPayload,
  type AudioDevicesPayload,
  type AudioDeviceTestResult
} from "../../api/contracts/audioDevices";
import { type ConsoleSettings } from "../../api/contracts/settings";
import {
  fetchAudioDevices,
  testAudioDevice,
  updateAudioDeviceSettings
} from "../../api/services/audioDevices";
import { fetchSettings } from "../../api/services/settings";
import { formatSavedRefreshWarning } from "../../lib/mutationFeedback";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Select } from "@/components/ui/select";
import { SettingRow } from "@/components/layout/SettingRow";
import type { ControlConnectionState } from "@/app/consoleTypes";

const AUDIO_DEVICE_STATUS_LABELS: Record<AudioDevice["status"], string> = {
  available: "可用",
  format_incompatible: "格式不兼容",
  permission_or_busy: "被占用或无权限",
  unavailable: "不可用",
  unknown: "状态未知"
};

function deviceStatusLabel(device: AudioDevice, coreAudio: boolean): string {
  if (coreAudio && device.status === "unknown") return "已检测到";
  if (coreAudio && device.status === "permission_or_busy") return "未授权";
  return AUDIO_DEVICE_STATUS_LABELS[device.status];
}

type AudioDeviceSettingsPanelProps = {
  applyResult: AudioDeviceApplyResult | null;
  baseUrl: string;
  connectionState?: ControlConnectionState;
  settings: ConsoleSettings;
  onDirtyChange?: (dirty: boolean) => void;
  onSaved: (settings: ConsoleSettings) => void;
};

/**
 * 渲染音频设备设置面板。
 *
 * Args:
 *   applyResult: 桌面端回传的最近一次音频设备应用结果。
 *   baseUrl: 控制面 HTTP 根地址。
 *   settings: 后端当前设置快照。
 *   onDirtyChange: 向外汇报音频设备选择是否有未保存修改。
 *   onSaved: 保存成功后同步父级设置快照的回调。
 *
 * Returns:
 *   默认态展示简洁设备摘要、手动模式自动预选默认设备并提供 3 秒录音测试的面板。
 */
export function AudioDeviceSettingsPanel({
  applyResult,
  baseUrl,
  connectionState = "connected",
  settings,
  onDirtyChange,
  onSaved
}: AudioDeviceSettingsPanelProps): JSX.Element {
  const [devices, setDevices] = useState<AudioDevicesPayload | null>(null);
  const [mode, setMode] = useState<"system_default" | "manual">(settings.audio_device_mode);
  const [microphoneId, setMicrophoneId] = useState(
    resolveSavedDeviceValue(settings.audio_input_device_id, settings.audio_input_device_name)
  );
  const [speakerLoopbackId, setSpeakerLoopbackId] = useState(
    resolveSavedDeviceValue(
      settings.audio_output_reference_device_id,
      settings.audio_output_reference_device_name
    )
  );
  const [hasLocalEdit, setHasLocalEdit] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [statusTone, setStatusTone] = useState<"info" | "success" | "warning">("info");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [pendingApplyRequestId, setPendingApplyRequestId] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<AudioDeviceTestResult | null>(null);
  const [testCountdown, setTestCountdown] = useState<number | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [deviceLoadError, setDeviceLoadError] = useState<string | null>(null);
  const [refreshSequence, setRefreshSequence] = useState(0);
  const [isSaving, setIsSaving] = useState(false);
  const [isTesting, setIsTesting] = useState(false);
  const isFetchingRef = useRef(false);
  const hasLocalEditRef = useRef(false);
  hasLocalEditRef.current = hasLocalEdit;
  const previousConnectionStateRef = useRef<ControlConnectionState>(connectionState);
  const hasAutoRetriedOnFocusRef = useRef(false);

  const triggerDeviceRefresh = useCallback(() => {
    isFetchingRef.current = true;
    setRefreshSequence((current) => current + 1);
  }, []);

  useEffect(() => {
    // 用户尚未手动修改本面板时才同步外部设置快照，防止气泡开关等其他设置推送冲掉正在选择的音频草稿。
    if (hasLocalEditRef.current) {
      return;
    }
    setMode(settings.audio_device_mode);
    setMicrophoneId(
      resolveSavedDeviceValue(settings.audio_input_device_id, settings.audio_input_device_name)
    );
    setSpeakerLoopbackId(
      resolveSavedDeviceValue(
        settings.audio_output_reference_device_id,
        settings.audio_output_reference_device_name
      )
    );
  }, [
    settings.audio_device_mode,
    settings.audio_input_device_id,
    settings.audio_input_device_name,
    settings.audio_output_reference_device_id,
    settings.audio_output_reference_device_name
  ]);

  useEffect(() => {
    let isActive = true;
    isFetchingRef.current = true;
    setIsLoading(true);
    setDeviceLoadError(null);

    void fetchAudioDevices(baseUrl)
      .then((payload) => {
        if (!isActive) {
          return;
        }
        isFetchingRef.current = false;
        hasAutoRetriedOnFocusRef.current = false;
        // 已保存设备模式与编号始终以权威 settings 快照为唯一来源；设备接口只更新硬件枚举清单，避免慢枚举回写覆盖最新设置版本。
        setDevices(payload);
        setIsLoading(false);
      })
      .catch((error: unknown) => {
        if (!isActive) {
          return;
        }
        isFetchingRef.current = false;
        setDeviceLoadError(error instanceof Error ? error.message : "读取音频设备失败");
        setIsLoading(false);
      });

    return () => {
      isActive = false;
    };
  }, [baseUrl, refreshSequence]);

  // 当服务从断线恢复连接时，若之前未能拉到音频设备列表，自动补拉一次并清除滞留报错。
  useEffect(() => {
    const previousState = previousConnectionStateRef.current;
    previousConnectionStateRef.current = connectionState;
    if (
      previousState === "reconnecting" &&
      connectionState === "connected" &&
      devices === null &&
      deviceLoadError !== null &&
      !isLoading &&
      !isFetchingRef.current
    ) {
      hasAutoRetriedOnFocusRef.current = false;
      triggerDeviceRefresh();
    }
  }, [connectionState, deviceLoadError, devices, isLoading, triggerDeviceRefresh]);

  // 用户切回标签页时若设备列表仍处于首次失败态，也顺手尝试恢复一次（最多自动重试一次，避免死循环）。
  useEffect(() => {
    if (devices !== null || deviceLoadError === null || isLoading) {
      return undefined;
    }
    const handleRecover = (): void => {
      if (document.visibilityState !== "visible" || hasAutoRetriedOnFocusRef.current || isFetchingRef.current) {
        return;
      }
      hasAutoRetriedOnFocusRef.current = true;
      triggerDeviceRefresh();
    };
    window.addEventListener("focus", handleRecover);
    document.addEventListener("visibilitychange", handleRecover);
    return () => {
      window.removeEventListener("focus", handleRecover);
      document.removeEventListener("visibilitychange", handleRecover);
    };
  }, [deviceLoadError, devices, isLoading, triggerDeviceRefresh]);

  useEffect(() => {
    if (!isTesting) {
      return undefined;
    }

    setTestCountdown(3);
    const timerId = window.setInterval(() => {
      setTestCountdown((currentValue) => {
        if (currentValue === null || currentValue <= 1) {
          return 1;
        }
        return currentValue - 1;
      });
    }, 1000);

    return () => {
      window.clearInterval(timerId);
    };
  }, [isTesting]);

  useEffect(() => {
    if (pendingApplyRequestId === null) {
      return undefined;
    }

    const timeoutId = window.setTimeout(() => {
      setPendingApplyRequestId(null);
      setStatusTone("warning");
      setStatusMessage("已保存，但暂未收到桌面端应用结果；请确认 NearMate 桌面端正在运行。");
    }, 8000);

    return () => {
      window.clearTimeout(timeoutId);
    };
  }, [pendingApplyRequestId]);

  useEffect(() => {
    if (pendingApplyRequestId === null || applyResult?.request_id !== pendingApplyRequestId) {
      return;
    }

    setPendingApplyRequestId(null);
    if (applyResult.status === "applied") {
      setStatusTone("success");
      setStatusMessage("音频设备已应用到 NearMate 桌面端语音会话。");
      setErrorMessage(null);
      return;
    }

    setStatusMessage(null);
    setErrorMessage(`已保存，但应用失败：${applyResult.reason ?? "桌面端语音会话重建失败"}`);
  }, [applyResult, pendingApplyRequestId]);

  const savedMicrophoneValue = resolveSavedDeviceValue(
    settings.audio_input_device_id,
    settings.audio_input_device_name
  );
  const savedLoopbackValue = resolveSavedDeviceValue(
    settings.audio_output_reference_device_id,
    settings.audio_output_reference_device_name
  );
  // 按单字段是否仍停留在初始已保存值独立门控名称回退与离线占位，避免用户只改扬声器回采时连累未触碰的麦克风丢失匹配。
  const isMicrophoneAtSavedValue =
    savedMicrophoneValue.length > 0 && microphoneId === savedMicrophoneValue;
  const isLoopbackAtSavedValue =
    savedLoopbackValue.length > 0 && speakerLoopbackId === savedLoopbackValue;

  const selectedMicrophone = useMemo(
    () =>
      findMatchingAudioDevice(
        devices?.microphones,
        microphoneId,
        isMicrophoneAtSavedValue ? settings.audio_input_device_name : null
      ),
    [devices, isMicrophoneAtSavedValue, microphoneId, settings.audio_input_device_name]
  );
  const selectedLoopback = useMemo(
    () =>
      findMatchingAudioDevice(
        devices?.speaker_loopbacks,
        speakerLoopbackId,
        isLoopbackAtSavedValue ? settings.audio_output_reference_device_name : null
      ),
    [devices, isLoopbackAtSavedValue, settings.audio_output_reference_device_name, speakerLoopbackId]
  );
  const defaultMicrophone = useMemo(
    () => devices?.microphones.find((device) => device.is_default) ?? devices?.microphones[0] ?? null,
    [devices]
  );
  const defaultLoopback = useMemo(
    () => devices?.speaker_loopbacks.find((device) => device.is_default) ?? devices?.speaker_loopbacks[0] ?? null,
    [devices]
  );

  const coreAudio = devices?.capture_backend === "core_audio";
  const microphonePermissionDenied = coreAudio && devices?.microphones.some(device => device.status === "permission_or_busy");
  const pendingSelection = useMemo<AudioDeviceSelectionPayload>(
    () => ({
      mode,
      microphone_id: mode === "manual" ? normalizeOptionalText(selectedMicrophone?.id) : null,
      microphone_name: mode === "manual" ? normalizeOptionalText(selectedMicrophone?.name) : null,
      speaker_loopback_id: mode === "manual" ? normalizeOptionalText(selectedLoopback?.id) : null,
      speaker_loopback_name: mode === "manual" ? normalizeOptionalText(selectedLoopback?.name) : null
    }),
    [mode, selectedLoopback, selectedMicrophone]
  );
  const isSelectionUnchanged = useMemo(() => {
    if (pendingSelection.mode !== settings.audio_device_mode) {
      return false;
    }
    // 系统默认模式不绑定具体设备字段，即使历史配置文件残留过旧设备编号也视为一致。
    if (pendingSelection.mode === "system_default") {
      return true;
    }
    return (
      pendingSelection.microphone_id === normalizeOptionalText(settings.audio_input_device_id) &&
      pendingSelection.microphone_name === normalizeOptionalText(settings.audio_input_device_name) &&
      pendingSelection.speaker_loopback_id === normalizeOptionalText(settings.audio_output_reference_device_id) &&
      pendingSelection.speaker_loopback_name === normalizeOptionalText(settings.audio_output_reference_device_name)
    );
  }, [
    pendingSelection,
    settings.audio_device_mode,
    settings.audio_input_device_id,
    settings.audio_input_device_name,
    settings.audio_output_reference_device_id,
    settings.audio_output_reference_device_name
  ]);
  const isManualMicrophoneMissing = mode === "manual" && selectedMicrophone === null;
  const isApplying = pendingApplyRequestId !== null;
  const areDevicesBusy = isLoading || isSaving || isApplying || isTesting;
  // 严守全局表单硬不变量：挂载周期内未经用户主动修改控件前，isDirty 严格为 false。
  const isDirty = hasLocalEdit && devices !== null && !isSelectionUnchanged;
  const testButtonDisabled = areDevicesBusy || devices === null || isManualMicrophoneMissing;
  const submitButtonDisabled = areDevicesBusy || devices === null || isManualMicrophoneMissing || !isDirty;

  useEffect(() => {
    onDirtyChange?.(isDirty);
  }, [isDirty, onDirtyChange]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  function markEdited(): void {
    hasLocalEditRef.current = true;
    setHasLocalEdit(true);
    setErrorMessage(null);
  }

  function handleModeChange(nextMode: "system_default" | "manual"): void {
    markEdited();
    setMode(nextMode);
    // 切到手动模式时若草稿尚未选设备（或上次保存设备当前离线），自动预填当前系统默认设备，避免刚切过来就立即报错。
    if (nextMode === "manual") {
      if ((!microphoneId || selectedMicrophone === null) && defaultMicrophone !== null) {
        setMicrophoneId(resolveDeviceOptionValue(defaultMicrophone));
      }
      if ((!speakerLoopbackId || selectedLoopback === null) && defaultLoopback !== null) {
        setSpeakerLoopbackId(resolveDeviceOptionValue(defaultLoopback));
      }
    }
  }

  function handleMicrophoneChange(nextValue: string): void {
    markEdited();
    setMicrophoneId(nextValue);
  }

  function handleSpeakerLoopbackChange(nextValue: string): void {
    markEdited();
    setSpeakerLoopbackId(nextValue);
  }

  function handleResetDraft(): void {
    hasLocalEditRef.current = false;
    setHasLocalEdit(false);
    setMode(settings.audio_device_mode);
    setMicrophoneId(
      resolveSavedDeviceValue(settings.audio_input_device_id, settings.audio_input_device_name)
    );
    setSpeakerLoopbackId(
      resolveSavedDeviceValue(
        settings.audio_output_reference_device_id,
        settings.audio_output_reference_device_name
      )
    );
    setErrorMessage(null);
  }

  async function handleTestMicrophone(): Promise<void> {
    if (testButtonDisabled) {
      return;
    }

    setIsTesting(true);
    setTestResult(null);
    setStatusMessage(null);
    setErrorMessage(null);
    try {
      const result = await testAudioDevice(baseUrl, {
        microphone_id: mode === "manual" ? normalizeOptionalText(selectedMicrophone?.id) : null,
        microphone_name: mode === "manual" ? normalizeOptionalText(selectedMicrophone?.name) : null
      });
      setTestResult(result);
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "测试麦克风失败");
    } finally {
      setIsTesting(false);
      setTestCountdown(null);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (areDevicesBusy || devices === null) return;
    if (isManualMicrophoneMissing) {
      setErrorMessage("请选择麦克风后再更改音频设备");
      return;
    }
    if (!isDirty) {
      return;
    }

    setIsSaving(true);
    setErrorMessage(null);
    setStatusMessage(null);
    setTestResult(null);

    try {
      const result = await updateAudioDeviceSettings(baseUrl, pendingSelection);
      hasLocalEditRef.current = false;
      setHasLocalEdit(false);
      // 音频接口也会推进全局 settings_revision；必须采用提交后快照。
      let committedSettings = result.settings;
      let refreshWarning: string | null = null;
      if (committedSettings === undefined) {
        try {
          committedSettings = await fetchSettings(baseUrl);
        } catch (refreshError) {
          refreshWarning = formatSavedRefreshWarning(refreshError, "设置快照暂时不可用");
        }
      }
      if (committedSettings !== undefined) {
        onSaved(committedSettings);
      }
      setPendingApplyRequestId(result.request_id);
      setStatusTone(refreshWarning === null ? "info" : "warning");
      setStatusMessage(
        refreshWarning === null
          ? "已保存，正在应用到 NearMate 桌面端语音会话…"
          : `${refreshWarning}；正在应用到 NearMate 桌面端语音会话…`
      );
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "更改音频设备失败");
    } finally {
      setIsSaving(false);
    }
  }

  const savedOfflineMicrophoneLabel =
    isMicrophoneAtSavedValue && mode === "manual" && selectedMicrophone === null
      ? normalizeOptionalText(settings.audio_input_device_name) ??
        normalizeOptionalText(settings.audio_input_device_id)
      : null;
  const savedOfflineLoopbackLabel =
    isLoopbackAtSavedValue && mode === "manual" && selectedLoopback === null
      ? normalizeOptionalText(settings.audio_output_reference_device_name) ??
        normalizeOptionalText(settings.audio_output_reference_device_id)
      : null;

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-4 space-y-0">
        <div className="space-y-1.5">
          <CardTitle>音频设备</CardTitle>
          <CardDescription>选择语音输入设备，连接新设备后可刷新清单。</CardDescription>
        </div>
        <Button
          disabled={areDevicesBusy}
          onClick={triggerDeviceRefresh}
          size="sm"
          type="button"
          variant="outline"
        >
          {isLoading ? "读取中…" : deviceLoadError !== null ? "重新读取设备" : "刷新设备"}
        </Button>
      </CardHeader>
      <CardContent className="space-y-4">
        {deviceLoadError ? (
          <InlineBanner
            message={deviceLoadError}
            onRetry={triggerDeviceRefresh}
            retryLabel="重新读取设备"
            tone="error"
          />
        ) : null}
        {errorMessage ? <InlineBanner message={errorMessage} onDismiss={() => setErrorMessage(null)} tone="error" /> : null}
        {statusMessage ? (
          <InlineBanner message={statusMessage} onDismiss={() => setStatusMessage(null)} tone={statusTone} />
        ) : null}

        {coreAudio ? (
          <div className="space-y-1 text-xs leading-relaxed text-muted-foreground">
            {microphonePermissionDenied ? (
              <p className="text-warning">
                请在 macOS「系统设置 → 隐私与安全性 → 麦克风」中允许 NearMate 访问麦克风，然后重新打开应用。
              </p>
            ) : null}
            <p>
              允许系统音频录制可帮助消除其他应用的播放回声。未授权时，仍可用麦克风对话，回声消除只参考助手音轨。
            </p>
          </div>
        ) : null}
        <form className="space-y-2" onSubmit={(event) => void handleSubmit(event)}>
          <SettingRow
            description="系统默认会自动跟随系统音频并在需要时尝试备用麦克风；手动选择会固定使用指定设备。"
            layout="field"
            title="选择模式"
          >
            <Select
              aria-label="音频设备选择模式"
              disabled={areDevicesBusy || devices === null}
              onChange={(event) => handleModeChange(event.target.value as "system_default" | "manual")}
              value={mode}
            >
              <option value="system_default">使用系统默认</option>
              <option value="manual">手动选择设备</option>
            </Select>
          </SettingRow>

          {mode === "system_default" ? (
            <div className="rounded-lg border bg-muted/40 px-4 py-3 text-sm" role="status">
              <p className="font-medium">当前自动使用系统默认设备</p>
              <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                麦克风：{defaultMicrophone ? `${defaultMicrophone.name.trim()}（${deviceStatusLabel(defaultMicrophone, coreAudio)}）` : isLoading ? "读取中…" : "暂未检测到可用麦克风"}
                {" · "}
                回声消除参考：{defaultLoopback ? `${defaultLoopback.name.trim()}（${deviceStatusLabel(defaultLoopback, coreAudio)}）` : isLoading ? "读取中…" : "系统默认输出"}
              </p>
            </div>
          ) : (
            <>
              <DeviceSelectRow
                coreAudio={coreAudio}
                description={devices && devices.microphones.length > 0 ? "选择用于收音与语音唤醒的麦克风。" : "暂未发现可选择的麦克风。"}
                devices={devices?.microphones ?? []}
                disabled={areDevicesBusy}
                label="麦克风"
                offlineSavedLabel={savedOfflineMicrophoneLabel}
                onChange={handleMicrophoneChange}
                value={selectedMicrophone !== null ? resolveDeviceOptionValue(selectedMicrophone) : microphoneId}
              />
              <DeviceSelectRow
                coreAudio={coreAudio}
                description={devices && devices.speaker_loopbacks.length > 0 ? "用于消除电脑播音回声，避免角色把自己说的话误听成你在说话。" : "暂未发现可选择的扬声器参考设备。"}
                devices={devices?.speaker_loopbacks ?? []}
                disabled={areDevicesBusy}
                label="扬声器参考（回声消除）"
                offlineSavedLabel={savedOfflineLoopbackLabel}
                onChange={handleSpeakerLoopbackChange}
                value={selectedLoopback !== null ? resolveDeviceOptionValue(selectedLoopback) : speakerLoopbackId}
              />
            </>
          )}

          <SettingRow
            description={mode === "manual" ? "录制当前选择的麦克风三秒，并返回音量结果和回放。" : "录制系统默认麦克风三秒，并返回音量结果和回放。"}
            title="设备测试"
          >
            <div className="flex flex-wrap items-center gap-2">
              {isDirty ? (
                <span className="mr-1 text-xs text-muted-foreground" role="status">
                  有未保存的修改
                </span>
              ) : null}
              <Button disabled={testButtonDisabled} onClick={() => void handleTestMicrophone()} type="button" variant="outline">
                {isTesting ? "录音中…" : "开始 3 秒测试"}
              </Button>
              {isDirty ? (
                <Button disabled={areDevicesBusy} onClick={handleResetDraft} type="button" variant="outline">
                  放弃修改
                </Button>
              ) : null}
              <Button disabled={submitButtonDisabled} type="submit">
                {isSaving ? "保存中…" : isApplying ? "应用中…" : "更改音频设备"}
              </Button>
            </div>
          </SettingRow>
          {isManualMicrophoneMissing ? (
            <p className="text-sm text-warning">
              {savedOfflineMicrophoneLabel !== null
                ? `上次保存的麦克风「${savedOfflineMicrophoneLabel}」当前未连接；请接入设备后刷新，或改选其他麦克风 / 切回系统默认。`
                : "请选择麦克风后再开始测试或更改音频设备。"}
            </p>
          ) : null}
          {isTesting ? (
            <section aria-live="polite" className="flex items-center gap-3 rounded-lg border border-primary/30 bg-accent px-4 py-3">
              <strong className="text-sm font-semibold text-accent-foreground">请现在说话</strong>
              <span className="text-sm text-muted-foreground">正在录音 {testCountdown ?? 3} 秒</span>
            </section>
          ) : null}
          {testResult !== null ? <AudioTestResultPanel result={testResult} /> : null}
        </form>
      </CardContent>
    </Card>
  );
}

function normalizeOptionalText(value: string | null | undefined): string | null {
  if (typeof value !== "string") {
    return null;
  }
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function resolveSavedDeviceValue(
  savedId: string | null | undefined,
  savedName: string | null | undefined
): string {
  return normalizeOptionalText(savedId) ?? normalizeOptionalText(savedName) ?? "";
}

function resolveDeviceOptionValue(device: AudioDevice): string {
  return normalizeOptionalText(device.id) ?? device.name.trim();
}

function findMatchingAudioDevice(
  deviceList: AudioDevice[] | undefined,
  selectedKey: string,
  fallbackSavedName: string | null | undefined
): AudioDevice | null {
  if (!deviceList || selectedKey.trim().length === 0) {
    return null;
  }
  const trimmedKey = selectedKey.trim();
  const exactMatch = deviceList.find(
    (device) =>
      resolveDeviceOptionValue(device) === trimmedKey ||
      normalizeOptionalText(device.id) === trimmedKey
  );
  if (exactMatch !== undefined) {
    return exactMatch;
  }
  const normalizedFallbackName = normalizeOptionalText(fallbackSavedName);
  if (normalizedFallbackName !== null) {
    return deviceList.find((device) => device.name.trim() === normalizedFallbackName) ?? null;
  }
  return null;
}

/**
 * 渲染单个设备下拉选择行，设备状态全部以中文呈现。
 */
function DeviceSelectRow({
  coreAudio,
  devices,
  disabled,
  label,
  description,
  offlineSavedLabel = null,
  onChange,
  value
}: {
  coreAudio: boolean;
  devices: AudioDevice[];
  disabled: boolean;
  label: string;
  description: string;
  offlineSavedLabel?: string | null;
  onChange: (value: string) => void;
  value: string;
}): JSX.Element {
  return (
    <SettingRow
      description={description}
      layout="field"
      title={label}
    >
      <Select
        aria-label={label}
        disabled={disabled || (devices.length === 0 && offlineSavedLabel === null)}
        onChange={(event) => onChange(event.target.value)}
        value={value}
      >
        <option value="">未选择</option>
        {offlineSavedLabel !== null && value.length > 0 ? (
          <option disabled value={value}>
            {offlineSavedLabel} · 当前未连接
          </option>
        ) : null}
        {devices.map((device) => {
          const optionValue = resolveDeviceOptionValue(device);
          return (
            <option key={optionValue} value={optionValue}>
              {device.name.trim()} · {deviceStatusLabel(device, coreAudio)}
            </option>
          );
        })}
      </Select>
    </SettingRow>
  );
}

/**
 * 渲染麦克风测试的结果面板。
 */
function AudioTestResultPanel({ result }: { result: AudioDeviceTestResult }): JSX.Element {
  const isAvailable = result.status === "available";
  const audioSource = isAvailable && result.audio_wav_b64 ? `data:audio/wav;base64,${result.audio_wav_b64}` : null;
  const peakPercent = Math.round(result.peak_level * 100);
  const rmsPercent = Math.round(result.rms_level * 100);

  return (
    <section className="space-y-4 rounded-lg border bg-muted/40 p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <strong className="text-sm font-semibold">
          {isAvailable
            ? levelStatusLabel(result.level_status, audioSource !== null)
            : `麦克风不可用：${result.error_message || AUDIO_DEVICE_STATUS_LABELS[result.status]}`}
        </strong>
        {isAvailable ? (
          <span className="text-xs text-muted-foreground">
            {result.duration_ms} ms · {result.sample_rate} Hz
          </span>
        ) : null}
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <AudioLevelMeter label="峰值" value={peakPercent} />
        <AudioLevelMeter label="平均" value={rmsPercent} />
      </div>
      {audioSource !== null ? (
        <audio aria-label="麦克风测试录音" className="w-full" controls src={audioSource} />
      ) : isAvailable ? (
        <p className="text-sm text-muted-foreground">麦克风可用，但没有收到可回放录音。</p>
      ) : null}
    </section>
  );
}

function AudioLevelMeter({ label, value }: { label: string; value: number }): JSX.Element {
  const normalizedValue = Math.max(0, Math.min(100, value));

  return (
    <div className="flex items-center gap-3">
      <span className="w-8 shrink-0 text-xs text-muted-foreground">{label}</span>
      <div aria-hidden="true" className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
        <div className="h-full rounded-full bg-primary transition-[width]" style={{ width: `${normalizedValue}%` }} />
      </div>
      <strong className="w-10 shrink-0 text-right text-xs font-semibold tabular-nums">{normalizedValue}%</strong>
    </div>
  );
}

function levelStatusLabel(status: AudioDeviceTestResult["level_status"], hasAudio: boolean): string {
  if (!hasAudio) {
    return "麦克风可用，但回放音频为空";
  }
  if (status === "silent") {
    return "未检测到明显输入";
  }
  if (status === "low") {
    return "麦克风音量偏低";
  }
  if (status === "clipping") {
    return "麦克风音量过高";
  }
  return "麦克风音量正常";
}
