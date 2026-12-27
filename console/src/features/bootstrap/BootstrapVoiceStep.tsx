import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { BREEZE_REALTIME, requiresNonCommercialUse } from "../streamvox/streamVoxModelOptions";
import { ConversationReadiness, ConversationRule } from "./ConversationReadiness";
import { TtsTaskProgress, formatTtsBytes, getTtsFailureGuidance } from "./TtsTaskProgress";
import type { useTtsSetupController } from "./useTtsSetupController";

type Controller = ReturnType<typeof useTtsSetupController>;

/**
 * 展示一次语音准备的模型选择、等待和恢复操作，不同时提供两个启动入口。
 *
 * Args:
 *   controller: 与向导其他步骤共用的语音任务控制器。
 *   onContinue: 当前试听已准备好时进入试听步骤。
 * Returns:
 *   可比较下载大小的模型选项，或当前任务的进度与恢复按钮。
 */
export function BootstrapModelStep({ controller, onContinue }: { controller: Controller; onContinue: () => void }): JSX.Element {
  const [choosingAgain, setChoosingAgain] = useState(false);
  const { task, busy, running, models, selectedModel, configurationMatches, selection } = controller;
  const hasTask = Boolean(task?.task_id && task.phase !== "unconfigured");
  const showChoices = (!hasTask || choosingAgain) && !running;
  const model = models.find((item) => item.model_id === selectedModel);
  const availableSizes = models
    .filter((item) => item.download_available && item.estimated_size_bytes !== null)
    .map((item) => item.estimated_size_bytes!);
  const smallestSize = availableSizes.length > 0 ? Math.min(...availableSizes) : null;
  const isCpuOnly = selection?.onnx_provider === "cpu" && selection?.llama_backend === "cpu";
  const isMac = controller.macDirectory;
  const hasRealtime = models.some(item => item.model_id === BREEZE_REALTIME && item.download_available);
  const metal = selection?.llama_backend === "metal";

  const startBlockedReason = !configurationMatches
    ? "请先返回「检查电脑」确认运行方式与模型保存位置。"
    : !selectedModel
      ? "请先在上方选择一个语音模型。"
      : !model?.download_available
        ? "当前安装包暂不提供此模型，请选择其他可用模型。"
        : null;

  return (
    <section className="space-y-6" aria-label="准备语音模型">
      <div className="space-y-2">
        <h2 className="text-xl font-semibold">为角色准备本地语音</h2>
        <p className="text-sm leading-6 text-muted-foreground">
          准备语音时会先检查本地文件。之后可以在控制台「语音与音色」页面更换模型。
        </p>
      </div>
      {showChoices ? (
        <>
          <fieldset className="space-y-3" disabled={busy || running}>
            <legend className="mb-3 text-sm font-medium">选择一个语音模型</legend>
            {models.map((item) => {
              const requiresMetal = item.model_id === BREEZE_REALTIME && !metal;
              const disabled = !item.download_available || requiresMetal;
              const isSmallest = smallestSize !== null && item.estimated_size_bytes === smallestSize;
              return (
                <label
                  key={item.model_id}
                  className={`flex cursor-pointer items-start gap-3 rounded-xl border p-4 transition-colors ${
                    selectedModel === item.model_id ? "border-primary bg-primary/5" : "hover:bg-muted/40"
                  } ${disabled ? "cursor-not-allowed opacity-60" : ""}`}
                >
                  <input
                    type="radio"
                    name="bootstrap-voice-model"
                    className="mt-1 accent-primary"
                    value={item.model_id}
                    checked={selectedModel === item.model_id}
                    disabled={disabled}
                    onChange={() => controller.setSelectedModel(item.model_id)}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex flex-wrap items-center gap-2 font-medium">
                      {item.display_name}
                      {item.is_default && !disabled ? <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs text-primary">默认</span> : null}
                    </span>
                    <span className="mt-1 block text-sm text-muted-foreground">
                      {item.local_state === "downloaded"
                        ? "已下载，可直接准备音色"
                        : item.estimated_size_bytes === null
                        ? "下载大小尚未提供"
                        : `需下载 ${formatTtsBytes(item.estimated_size_bytes)}`}
                      {item.model_id === BREEZE_REALTIME
                        ? " · 中英文实时对话，24 kHz"
                        : isMac && item.model_id === "moss-tts-nano-onnx"
                        ? " · 适合短句交流"
                        : isMac && item.model_id === "breeze-tts-2-gguf"
                        ? " · 中英文，可调语气"
                        : isMac && item.model_id === "s2-pro-4b-gguf"
                        ? isCpuOnly ? " · 处理器模式合成较慢" : " · 44.1 kHz，长句需缓冲"
                        : isSmallest && item.local_state !== "downloaded"
                        ? isCpuOnly
                          ? " · 下载体积较小，更适合处理器运行"
                          : " · 下载体积较小，上手最快"
                        : ""}
                      {requiresNonCommercialUse(item.model_id) ? " · 仅限研究与非商业使用" : null}
                    </span>
                    {requiresMetal ? (
                      <span className="mt-1 block text-sm text-muted-foreground">实时版需要 Metal，请在运行设置中启用。</span>
                    ) : !isCpuOnly && <ConversationReadiness value={item.realtime} />}
                    {!item.download_available ? (
                      <span className="mt-1 block text-sm text-destructive">
                        当前安装包不提供此模型，请选择其他模型。
                      </span>
                    ) : null}
                  </span>
                </label>
              );
            })}
          </fieldset>
          {models.some(item => item.realtime) && <ConversationRule />}
          <p className="text-sm leading-6 text-muted-foreground">
            {hasRealtime && metal
              ? "实时版适合边生成边播放。原版保留原始精度，长句需要更多缓冲。两版均可使用同一份参考音。"
              : isMac && !isCpuOnly
              ? "在 Mac 上可以先试听 MOSS 和 Qwen3-TTS 0.6B。选择模型后，试听满意再确认。"
              : isCpuOnly
              ? "当前为处理器运行模式，建议优先尝试体积较小的模型以获得更快响应；最终音色由下一步试听确认。"
              : "不确定怎么选时，可以先试下载体积较小的选项；最终音色是否合适，由下一步试听确认。"}
          </p>
          {model ? (
            <details className="rounded-lg border p-4 text-sm">
              <summary className="cursor-pointer">模型来源和兼容性说明</summary>
              <div className="mt-3 space-y-2 break-words text-muted-foreground">
                {model.verification_status ? <p>{model.verification_status}</p> : null}
                {model.repository ? <p>来源：{model.repository}</p> : null}
                {model.backend_note ? <p>{model.backend_note}</p> : null}
              </div>
            </details>
          ) : null}
          <div className="flex flex-wrap items-center justify-end gap-3">
            {startBlockedReason ? (
              <span className="mr-auto text-xs text-muted-foreground" role="status">
                {startBlockedReason}
              </span>
            ) : null}
            {choosingAgain ? (
              <Button variant="outline" disabled={busy} onClick={() => setChoosingAgain(false)}>
                保留当前任务
              </Button>
            ) : null}
            <Button
              disabled={busy || !configurationMatches || !model?.download_available}
              onClick={() => void controller.start().then((started) => { if (started) setChoosingAgain(false); })}
            >
              {busy ? "正在启动…" : model?.local_state === "downloaded" ? "准备并试听" : "下载并准备语音"}
            </Button>
          </div>
        </>
      ) : task ? (
        <>
          <div className="rounded-xl border bg-muted/20 p-5">
            <p className="mb-4 text-sm text-muted-foreground">
              {models.find((item) => item.model_id === task.model_id)?.display_name ?? "当前语音模型"}
            </p>
            <TtsTaskProgress task={task} />
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {task.can_cancel ? (
              <Button variant="outline" disabled={busy} onClick={() => void controller.cancel()}>
                取消准备
              </Button>
            ) : null}
            {task.can_retry ? (
              <Button disabled={busy || !configurationMatches} onClick={() => void controller.retry()}>
                {getTtsFailureGuidance(task.error)?.retryLabel ?? "继续准备"}
              </Button>
            ) : null}
            {!running && !task.can_confirm ? (
              <Button variant="outline" disabled={busy} onClick={() => setChoosingAgain(true)}>
                重新选择模型
              </Button>
            ) : null}
            {task.can_confirm ? (
              <Button className="ml-auto" disabled={busy} onClick={onContinue}>
                下一步：试听声音
              </Button>
            ) : null}
          </div>
        </>
      ) : null}
    </section>
  );
}

/**
 * 读取已完成任务的试听，让用户完整听完后再提交语音确认，并清楚说明确认按钮解锁条件。
 *
 * Args:
 *   controller: 持有试听文件、播放资格和确认操作的共享控制器。
 *   onBack: 返回模型步骤，重新选择或处理准备问题。
 * Returns:
 *   音频试听与明确的确认入口；播放失败或未完整播放不会开放确认按钮。
 */
export function BootstrapPreviewStep({ controller, onBack }: { controller: Controller; onBack: () => void }): JSX.Element {
  const requestedTask = useRef<string | null>(null);
  const [playbackError, setPlaybackError] = useState<string | null>(null);
  const [hasStartedPlayback, setHasStartedPlayback] = useState(false);
  const { task, busy, previewUrl, hasPlayedPreview, reloadVersion } = controller;

  useEffect(() => {
    // 用户点击“重新读取进度”重置状态后，允许再次自动拉取一次当前任务的试听音频。
    requestedTask.current = null;
  }, [reloadVersion]);

  useEffect(() => {
    // 待试听只下载当前任务的一份音频，不自动播放，也不因普通状态刷新反复下载。
    if (!task?.can_confirm || !task.task_id || busy || previewUrl || requestedTask.current === task.task_id) return;
    requestedTask.current = task.task_id;
    void controller.preview();
  }, [task?.task_id, task?.can_confirm, busy, previewUrl, controller.preview]);

  const confirmDisabled = busy || !task?.can_confirm || !controller.configurationMatches || !hasPlayedPreview || !!playbackError;

  return (
    <section className="space-y-6" aria-label="试听与确认">
      <div className="space-y-2">
        <h2 className="text-xl font-semibold">听一听，确认角色的声音</h2>
        <p className="text-sm leading-6 text-muted-foreground">
          点击下方播放，听完整段音频。声音正常且符合预期后，再确认使用；没有声音时先检查电脑音量和输出设备。
        </p>
      </div>
      <div className="space-y-4 rounded-xl border bg-muted/20 p-5">
        <p className="font-medium">角色语音试听</p>
        {previewUrl ? (
          <audio
            key={previewUrl}
            aria-label="角色语音试听"
            className="w-full"
            controls
            onEnded={() => {
              setPlaybackError(null);
              controller.markPreviewPlayed();
            }}
            onError={() => setPlaybackError("试听音频未能播放，请重新加载后再试。")}
            onPlay={() => setHasStartedPlayback(true)}
            src={previewUrl}
          />
        ) : (
          <p role="status" className="text-sm text-muted-foreground">
            {busy ? "正在读取试听音频…" : "试听音频尚未载入。"}
          </p>
        )}
        {playbackError ? <p role="alert" className="text-sm text-destructive">{playbackError}</p> : null}
        {hasPlayedPreview && !playbackError ? (
          <p role="status" className="text-sm font-medium text-success">
            试听已播放完成，可以确认使用。
          </p>
        ) : !playbackError && previewUrl ? (
          <p role="status" className="text-xs text-muted-foreground">
            {hasStartedPlayback
              ? "试听尚未播放结束，请完整听完整段音频后即可点击完成设置。"
              : "没有自动播放属于正常情况；请点击播放并听完整段音频以解锁确认按钮。"}
          </p>
        ) : null}
        {!previewUrl || playbackError ? (
          <Button
            variant="outline"
            disabled={busy || !task?.can_confirm}
            onClick={() => {
              setPlaybackError(null);
              setHasStartedPlayback(false);
              void controller.preview();
            }}
          >
            重新加载试听
          </Button>
        ) : null}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Button variant="outline" disabled={busy} onClick={onBack}>
          返回查看语音准备
        </Button>
        <Button disabled={confirmDisabled} onClick={() => void controller.confirm()}>
          {busy ? "正在确认…" : "声音没问题，完成设置"}
        </Button>
      </div>
    </section>
  );
}
