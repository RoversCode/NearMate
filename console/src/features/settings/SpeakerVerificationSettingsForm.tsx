import { useEffect, useRef, useState } from "react";

import {
  type SpeakerRecordingProgress,
  type SpeakerVerificationProfile
} from "../../api/contracts/speakerVerification";
import type { ConsoleSettings } from "../../api/contracts/settings";
import {
  createSpeakerVerificationSample,
  deleteSpeakerVerificationSample,
  fetchSpeakerVerificationProfile,
  updateSpeakerVerificationProfile
} from "../../api/services/speakerVerification";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Switch } from "@/components/ui/switch";
import { formatSavedRefreshWarning } from "../../lib/mutationFeedback";
import { float32ToPcm16 } from "./speakerRecordingAudio";

type SpeakerVerificationSettingsFormProps = {
  baseUrl: string;
  isSavingSettings: boolean;
  /** 说话人配置成功后刷新共享的普通设置快照。 */
  onSettingsSnapshotRefresh?: (candidateSettings?: ConsoleSettings) => Promise<unknown>;
};

type RecordingState = {
  status: "idle" | "connecting" | "recording" | "saving";
  replacingSampleId: string | null;
  speechSeconds: number;
  errorMessage: string | null;
  inputHint?: string;
};

const INPUT_TIMEOUT_MS = 5000;

const initialRecordingState: RecordingState = {
  status: "idle",
  replacingSampleId: null,
  speechSeconds: 0,
  errorMessage: null
};

/**
 * 渲染说话人确认白名单设置卡片。
 *
 * Args:
 *   baseUrl: 控制面 HTTP 根地址。
 *   isSavingSettings: 父级普通设置是否正在保存。
 *   onSettingsSnapshotRefresh: 变更成功后刷新普通设置版本的回调。
 *
 * Returns:
 *   说话人确认开关、区分准备/录音状态的录音控制、试听、替换和带确认的删除控件。
 */
export function SpeakerVerificationSettingsForm({
  baseUrl,
  isSavingSettings,
  onSettingsSnapshotRefresh
}: SpeakerVerificationSettingsFormProps): JSX.Element {
  const [profile, setProfile] = useState<SpeakerVerificationProfile | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [statusTone, setStatusTone] = useState<"success" | "warning" | "info">("info");
  const [recordingState, setRecordingState] = useState<RecordingState>(initialRecordingState);
  const [isSampleListExpanded, setIsSampleListExpanded] = useState(false);
  const [deleteCandidate, setDeleteCandidate] = useState<{ id: string; label: string } | null>(null);
  const [deleteDialogError, setDeleteDialogError] = useState<string | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [pendingWrite, setPendingWrite] = useState<string | null>(null);
  const writeInProgressRef = useRef(false);
  const recordingGenerationRef = useRef(0);
  const recordingInProgressRef = useRef(false);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const inputCheckRef = useRef<number | undefined>(undefined);
  const audioContextRef = useRef<AudioContext | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const sourceRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const websocketRef = useRef<WebSocket | null>(null);
  const replacingSampleIdRef = useRef<string | null>(null);

  useEffect(() => {
    let isActive = true;
    setErrorMessage(null);
    setStatusMessage(null);

    void fetchSpeakerVerificationProfile(baseUrl)
      .then((nextProfile) => {
        if (isActive) {
          setProfile(nextProfile);
        }
      })
      .catch((error) => {
        if (isActive) {
          setErrorMessage(error instanceof Error ? error.message : "未知说话人确认状态读取错误");
        }
      });

    return () => {
      isActive = false;
      stopRecordingResources();
    };
  }, [baseUrl, loadAttempt]);

  const sampleCount = profile?.samples.length ?? 0;
  const canRecord = profile !== null && sampleCount < profile.max_sample_count;
  const isBusy = pendingWrite !== null || recordingState.status !== "idle" || isSavingSettings;
  const canToggle = profile !== null && (profile.enabled || profile.can_enable) && !isBusy;

  useEffect(() => {
    if (sampleCount === 0 && isSampleListExpanded) {
      setIsSampleListExpanded(false);
    }
  }, [sampleCount, isSampleListExpanded]);

  /**
   * 切换说话人确认开关。
   */
  async function handleToggle(enabled: boolean): Promise<void> {
    if (!canToggle || profile === null || writeInProgressRef.current) {
      return;
    }

    writeInProgressRef.current = true;
    setPendingWrite("toggle");
    try {
      setErrorMessage(null);
      setStatusMessage(null);
      const nextProfile = await updateSpeakerVerificationProfile(baseUrl, enabled);
      setProfile(nextProfile);
      const refreshWarning = await refreshSettingsSnapshotAfterMutation(nextProfile.settings);
      if (refreshWarning !== null) {
        setStatusTone("warning");
        setStatusMessage(refreshWarning);
      } else {
        setStatusTone("success");
        setStatusMessage(enabled ? "已开启「只回应我的声音」。" : "已关闭「只回应我的声音」。");
      }
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "未知说话人确认保存错误");
    } finally {
      writeInProgressRef.current = false;
      setPendingWrite(null);
    }
  }

  /**
   * 确认后删除指定声纹样本，并在服务端返回前锁住其他写入。
   */
  async function handleConfirmDelete(): Promise<void> {
    if (deleteCandidate === null || isBusy || writeInProgressRef.current) return;
    const { id: sampleId, label } = deleteCandidate;
    writeInProgressRef.current = true;
    setPendingWrite(sampleId);
    try {
      setErrorMessage(null);
      setDeleteDialogError(null);
      setStatusMessage(null);
      const nextProfile = await deleteSpeakerVerificationSample(baseUrl, sampleId);
      setProfile(nextProfile);
      setDeleteCandidate(null);
      const refreshWarning = await refreshSettingsSnapshotAfterMutation(nextProfile.settings);
      if (refreshWarning !== null) {
        setStatusTone("warning");
        setStatusMessage(refreshWarning);
      } else {
        setStatusTone("success");
        setStatusMessage(`已删除声纹录音（${label}）。`);
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : "未知录音删除错误";
      setDeleteDialogError(formatSpeakerError(message));
      setErrorMessage(message);
    } finally {
      writeInProgressRef.current = false;
      setPendingWrite(null);
    }
  }

  /**
   * 请求麦克风并开始录音；仅在授权与通道就绪后提示“请自然说话”，取消后到达的迟到流会立即释放。
   */
  async function handleStartRecording(replacingSampleId: string | null = null): Promise<void> {
    if (profile === null || isBusy || writeInProgressRef.current || recordingInProgressRef.current) {
      return;
    }
    if (replacingSampleId === null && !canRecord) {
      return;
    }

    const recordingGeneration = ++recordingGenerationRef.current;
    recordingInProgressRef.current = true;
    function failRecording(errorMessage: string): void {
      if (recordingGeneration !== recordingGenerationRef.current) return;
      stopRecordingResources();
      setRecordingState({ ...initialRecordingState, errorMessage });
    }

    try {
      setErrorMessage(null);
      setStatusMessage(null);
      // 麦克风许可与 WebSocket 建连前不能提前提示“请自然说话”，避免用户开口但未开始采集。
      setRecordingState({
        status: "connecting",
        replacingSampleId,
        speechSeconds: 0,
        errorMessage: null
      });
      replacingSampleIdRef.current = replacingSampleId;
      const mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      // 浏览器许可弹窗无法主动关闭；取消后用户才授权时，立即释放迟到的麦克风流。
      if (recordingGeneration !== recordingGenerationRef.current) {
        mediaStream.getTracks().forEach((track) => track.stop());
        return;
      }
      mediaStreamRef.current = mediaStream;
      const track = mediaStream.getTracks()[0];
      const microphone = track?.label ? `麦克风「${track.label}」` : "麦克风";
      const onEnded = () => failRecording(`${microphone}已断开，请检查浏览器输入设备后重新录制。`);
      if (!track || track.readyState === "ended") return onEnded();
      track.onended = onEnded;
      // 没有音频回调时无法继续录制。仍有音频帧但没有人声时只做提示，允许用户停顿。
      let lastFrameAt = Date.now();
      let firstFrameAt: number | undefined;
      inputCheckRef.current = window.setInterval(() => {
        if (recordingGeneration !== recordingGenerationRef.current) return;
        if (track.readyState === "ended") return onEnded();
        const now = Date.now();
        if (now - lastFrameAt >= INPUT_TIMEOUT_MS) {
          return failRecording(websocketRef.current?.readyState === WebSocket.CONNECTING
            ? "录音服务连接超时，请重新录制。"
            : `未收到${microphone}的音频，请检查浏览器输入设备后重新录制。`);
        }
        if (firstFrameAt !== undefined && now - firstFrameAt >= INPUT_TIMEOUT_MS) {
          setRecordingState((current) => current.speechSeconds > 0 || current.inputHint ? current : {
            ...current,
            inputHint: `未检测到人声，请检查浏览器选择的${microphone}是否静音，或取消后重新录制。`
          });
        }
      }, 1000);
      const audioContext = new AudioContext();
      audioContextRef.current = audioContext;
      if (audioContext.state === "suspended") {
        await audioContext.resume();
        if (recordingGeneration !== recordingGenerationRef.current) return;
      }
      sourceRef.current = audioContext.createMediaStreamSource(mediaStream);
      processorRef.current = audioContext.createScriptProcessor(4096, 1, 1);
      const websocket = new WebSocket(buildSpeakerRecordingWebSocketUrl(baseUrl));
      websocket.binaryType = "arraybuffer";
      websocketRef.current = websocket;

      websocket.onmessage = (event) => {
        if (recordingGeneration !== recordingGenerationRef.current) return;
        try {
          void handleRecordingProgress(JSON.parse(event.data) as SpeakerRecordingProgress);
        } catch {
          failRecording("录音服务返回了无法读取的进度，请重新录制。");
        }
      };
      websocket.onerror = () => failRecording("录音校验连接异常");
      websocket.onclose = () => failRecording("录音连接已断开，请重新录制。");
      websocket.onopen = () => {
        if (recordingGeneration !== recordingGenerationRef.current) return;
        const processor = processorRef.current;
        const source = sourceRef.current;
        if (processor === null || source === null) {
          return;
        }

        processor.onaudioprocess = (event) => {
          if (recordingGeneration !== recordingGenerationRef.current || websocket.readyState !== WebSocket.OPEN) return;
          const pcm16 = float32ToPcm16(event.inputBuffer.getChannelData(0), audioContext.sampleRate);
          websocket.send(pcm16);
          lastFrameAt = Date.now();
          if (firstFrameAt === undefined) {
            firstFrameAt = lastFrameAt;
            setRecordingState((current) => ({ ...current, status: "recording" }));
          }
        };
        source.connect(processor);
        processor.connect(audioContext.destination);
      };
    } catch (error) {
      failRecording(error instanceof Error ? error.message : "未知录音启动错误");
    }
  }

  async function handleRecordingProgress(progress: SpeakerRecordingProgress): Promise<void> {
    if (progress.type === "error" || progress.type === "rejected") {
      stopRecordingResources();
      setRecordingState({
        ...initialRecordingState,
        errorMessage: progress.message ?? "录音未通过后端校验"
      });
      return;
    }

    const nextSpeechSeconds = progress.speech_seconds ?? 0;
    setRecordingState((currentState) => ({
      ...currentState,
      inputHint: nextSpeechSeconds > 0 ? undefined : currentState.inputHint,
      speechSeconds: nextSpeechSeconds
    }));

    if (progress.type !== "completed") {
      return;
    }

    const replacingSampleId = replacingSampleIdRef.current;
    const recordingId = progress.recording_id;
    stopRecordingResources();
    if (recordingId === undefined || recordingId.length === 0) {
      setRecordingState({
        ...initialRecordingState,
        errorMessage: "后端未返回录音会话编号"
      });
      return;
    }
    setRecordingState((currentState) => ({
      ...currentState,
      status: "saving",
      speechSeconds: nextSpeechSeconds
    }));
    try {
      const nextProfile = await createSpeakerVerificationSample(baseUrl, {
        recording_id: recordingId,
        replace_sample_id: replacingSampleId
      });
      setProfile(nextProfile);
      const refreshWarning = await refreshSettingsSnapshotAfterMutation(nextProfile.settings);
      if (refreshWarning !== null) {
        setStatusTone("warning");
        setStatusMessage(refreshWarning);
      } else {
        setStatusTone("success");
        setStatusMessage(
          replacingSampleId !== null
            ? "声纹录音已替换并保存。"
            : nextProfile.enabled
              ? "新声纹录音已保存。"
              : "声纹录音已保存，现在可以开启「只回应我的声音」。"
        );
      }
      setRecordingState(initialRecordingState);
    } catch (error) {
      setRecordingState({
        ...initialRecordingState,
        errorMessage: error instanceof Error ? error.message : "未知录音保存错误"
      });
    }
  }

  async function refreshSettingsSnapshotAfterMutation(
    candidateSettings?: ConsoleSettings
  ): Promise<string | null> {
    try {
      const refreshedSettings = await onSettingsSnapshotRefresh?.(candidateSettings);
      return refreshedSettings === null
        ? formatSavedRefreshWarning(null, "设置快照暂时不可用")
        : null;
    } catch (refreshError) {
      return formatSavedRefreshWarning(refreshError, "设置快照暂时不可用");
    }
  }

  function stopRecordingResources(): void {
    // 先失效当前录音，再关闭连接，避免主动关闭产生的回调误报为录音失败。
    recordingGenerationRef.current += 1;
    recordingInProgressRef.current = false;
    window.clearInterval(inputCheckRef.current);
    inputCheckRef.current = undefined;
    if (processorRef.current) processorRef.current.onaudioprocess = null;
    processorRef.current?.disconnect();
    sourceRef.current?.disconnect();
    mediaStreamRef.current?.getTracks().forEach((track) => {
      track.onended = null;
      track.stop();
    });
    if (websocketRef.current !== null && websocketRef.current.readyState <= WebSocket.OPEN) {
      websocketRef.current.close();
    }
    void audioContextRef.current?.close();
    processorRef.current = null;
    sourceRef.current = null;
    mediaStreamRef.current = null;
    audioContextRef.current = null;
    websocketRef.current = null;
    replacingSampleIdRef.current = null;
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>说话人确认</CardTitle>
        <CardDescription>
          录制自己的声音作为唯一白名单；开启后实时语音会只放行通过白名单确认的说话人。
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {errorMessage !== null && deleteCandidate === null ? (
          <InlineBanner
            message={formatSpeakerError(errorMessage)}
            onRetry={profile === null ? () => setLoadAttempt((current) => current + 1) : undefined}
            tone="error"
          />
        ) : null}
        {recordingState.errorMessage !== null ? (
          <InlineBanner
            message={formatRecordingError(recordingState.errorMessage)}
            onDismiss={() => setRecordingState((current) => ({ ...current, errorMessage: null }))}
            tone="error"
          />
        ) : null}
        {statusMessage !== null ? (
          <InlineBanner
            message={statusMessage}
            onDismiss={() => setStatusMessage(null)}
            tone={statusTone}
          />
        ) : null}

        {profile === null ? (
          errorMessage === null ? (
            <p className="py-2 text-sm text-muted-foreground" role="status">
              正在读取说话人确认状态。
            </p>
          ) : null
        ) : (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
              <div className="min-w-0 max-w-xl space-y-1">
                <h3 className="text-sm font-medium">只回应我的声音</h3>
                <p className="text-sm leading-relaxed text-muted-foreground">
                  {profile.can_enable ? "白名单录音已就绪，可以开启确认。" : "至少录制 1 段声音后才能开启。"}
                </p>
                <div className="flex flex-wrap gap-2 pt-1">
                  <Badge variant={profile.enabled ? "success" : "secondary"}>
                    {profile.enabled ? "已开启" : "未开启"}
                  </Badge>
                  <Badge variant="secondary">
                    已录制 {sampleCount} / {profile.max_sample_count} 段
                  </Badge>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <div className="flex items-center gap-2">
                  <span className="text-sm text-muted-foreground">{profile.enabled ? "开启" : "关闭"}</span>
                  <Switch
                    aria-label={profile.enabled ? "关闭说话人确认" : "开启说话人确认"}
                    checked={profile.enabled}
                    disabled={!canToggle}
                    onCheckedChange={(checked) => void handleToggle(checked)}
                  />
                </div>
                <Button
                  disabled={!canRecord || isBusy}
                  onClick={() => void handleStartRecording()}
                  type="button"
                >
                  {sampleCount >= profile.max_sample_count ? "录音已满" : "开始录制"}
                </Button>
                {sampleCount > 0 ? (
                  <Button
                    aria-expanded={isSampleListExpanded}
                    onClick={() => setIsSampleListExpanded((current) => !current)}
                    type="button"
                    variant="outline"
                  >
                    {isSampleListExpanded ? "收起说话人样本" : "管理说话人样本"}
                  </Button>
                ) : null}
              </div>
            </div>

            {recordingState.status !== "idle" ? (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-primary/30 bg-accent px-4 py-2.5">
                <p className="text-sm font-medium text-accent-foreground" role="status">
                  {recordingState.status === "connecting"
                    ? "正在请求麦克风权限并连接录音服务…"
                    : recordingState.status === "saving"
                      ? "正在保存录音…"
                      : `请自然说话 · 有效人声 ${recordingState.speechSeconds.toFixed(1)} / ${profile.required_speech_seconds.toFixed(1)} 秒`}
                  {recordingState.inputHint && <span className="block">{recordingState.inputHint}</span>}
                </p>
                {recordingState.status === "connecting" || recordingState.status === "recording" ? (
                  <Button
                    onClick={() => {
                      stopRecordingResources();
                      setRecordingState(initialRecordingState);
                    }}
                    size="sm"
                    type="button"
                    variant="outline"
                  >
                    取消录音
                  </Button>
                ) : null}
              </div>
            ) : null}
            {pendingWrite !== null ? (
              <p className="text-xs text-muted-foreground" role="status">
                {pendingWrite === "toggle" ? "正在保存说话人设置…" : "正在删除录音…"}
              </p>
            ) : null}

            <p className="rounded-lg border bg-muted/50 px-4 py-3 text-sm text-muted-foreground">
              建议录制自然说、稍轻声和稍大声等不同音量片段，白名单会更稳定。
            </p>

            {isSampleListExpanded && sampleCount > 0 ? (
              <div className="space-y-3">
                {profile.samples.map((sample, index) => {
                  const sampleLabel = `片段 ${index + 1}`;
                  return (
                    <article
                      className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 rounded-lg border p-3"
                      key={sample.id}
                    >
                      <div className="min-w-0 space-y-0.5">
                        <h3 className="text-sm font-medium">{sampleLabel}</h3>
                        <p className="text-xs text-muted-foreground">白名单声纹样本</p>
                      </div>
                      <audio aria-label={`白名单片段 ${index + 1} 音频`} className="h-9 max-w-full" controls src={sample.audio_url} />
                      <div className="flex items-center gap-2">
                        <Button
                          disabled={isBusy}
                          onClick={() => void handleStartRecording(sample.id)}
                          size="sm"
                          type="button"
                          variant="outline"
                        >
                          替换
                        </Button>
                        <Button
                          aria-label={`删除 ${sample.id}`}
                          className="ml-1 text-destructive hover:bg-destructive/10 hover:text-destructive"
                          disabled={isBusy}
                          onClick={() => {
                            setDeleteDialogError(null);
                            setDeleteCandidate({ id: sample.id, label: sampleLabel });
                          }}
                          size="sm"
                          type="button"
                          variant="ghost"
                        >
                          删除
                        </Button>
                      </div>
                    </article>
                  );
                })}
              </div>
            ) : null}
          </div>
        )}
      </CardContent>

      <ConfirmDialog
        cancelLabel="取消"
        confirmLabel="确认删除"
        description={
          deleteCandidate !== null
            ? sampleCount <= 1 && profile?.enabled
              ? `确定要删除最后一段声纹录音（${deleteCandidate.label}）吗？删除后「只回应我的声音」将被自动关闭。`
              : `确定要永久删除声纹录音（${deleteCandidate.label}）吗？删除后需要重新录制才能恢复。`
            : ""
        }
        errorMessage={deleteDialogError}
        onConfirm={handleConfirmDelete}
        onOpenChange={(open) => {
          if (!open && pendingWrite === null) {
            setDeleteCandidate(null);
            setDeleteDialogError(null);
          }
        }}
        open={deleteCandidate !== null}
        pending={pendingWrite !== null && pendingWrite !== "toggle"}
        title="删除声纹样本？"
        variant="destructive"
      />
    </Card>
  );
}

function formatSpeakerError(errorMessage: string): string {
  return errorMessage.includes("失败") || errorMessage.includes("异常")
    ? errorMessage
    : `说话人确认异常：${errorMessage}`;
}

function formatRecordingError(errorMessage: string): string {
  return errorMessage.includes("失败") ? errorMessage : `录音失败：${errorMessage}`;
}

function buildSpeakerRecordingWebSocketUrl(baseUrl: string): string {
  const url = new URL(baseUrl);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  url.pathname = "/api/speaker-verification/recording-stream";
  url.search = "";
  return url.toString();
}
