import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { InlineBanner } from "@/components/ui/InlineBanner";
import type { BootstrapStatus } from "../../api/contracts/bootstrap";
import { ConversationRule } from "./ConversationReadiness";
import { TtsExecutionPanel } from "./TtsExecutionPanel";
import { TtsModelLibrary } from "./TtsModelLibrary";
import { VoiceVersionPicker } from "./VoiceVersionPicker";
import { BREEZE_REALTIME } from "../streamvox/streamVoxModelOptions";
import { TtsTaskProgress, getTtsFailureGuidance } from "./TtsTaskProgress";
import { useTtsSetupController } from "./useTtsSetupController";

type TtsSetupPanelProps = {
  baseUrl: string;
  status: BootstrapStatus;
  versionsOnly?: boolean;
  onVoiceSwitchChange?: (active: boolean) => void;
  onStatusChange: (status: BootstrapStatus) => void;
};

/**
 * 在「语音与音色」管理页管理本地语音，和首次向导共用任务控制器与自动试听拉取体验。
 *
 * Args:
 *   baseUrl: NearMate 本地服务地址。
 *   status: 当前 Bootstrap 门禁状态。
 *   versionsOnly: 仅显示设置页的实时版与原版选择。
 *   onVoiceSwitchChange: 从设置切换时，在当前面板内完成试听。
 *   onStatusChange: 确认音色后接收完整门禁状态。
 * Returns:
 *   本地语音执行配置与受管模型准备面板。
 */
export function TtsSetupPanel({
  baseUrl, status, onStatusChange, versionsOnly = false, onVoiceSwitchChange
}: TtsSetupPanelProps): JSX.Element | null {
  const controller = useTtsSetupController(baseUrl, next => {
    onStatusChange(next);
    onVoiceSwitchChange?.(false);
  });
  useEffect(() => () => onVoiceSwitchChange?.(false), [onVoiceSwitchChange]);
  const [startingModelId, setStartingModelId] = useState<string | null>(null);
  const [playbackFailed, setPlaybackFailed] = useState(false);
  const [isExecutionOpen, setIsExecutionOpen] = useState(false);
  const requestedPreviewTaskRef = useRef<string | null>(null);
  const { models, task, downloadTask, busy, anyTaskRunning, configurationMatches, previewUrl, reloadVersion } = controller;
  const currentModelId = status.voice.is_ready ? status.voice.model_id : null;
  const currentModel = models.find((item) => item.model_id === currentModelId);
  const startingModel = models.find((item) => item.model_id === startingModelId);

  useEffect(() => {
    requestedPreviewTaskRef.current = null;
  }, [reloadVersion]);

  useEffect(() => {
    // 尚未确认配置或存在未保存修改时展开运行设置，以触发只读探测与推荐预填；确认后默认折叠让注意力留在模型管理。
    if (controller.configuration !== null && !configurationMatches) {
      setIsExecutionOpen(true);
    }
  }, [configurationMatches, controller.configuration]);

  useEffect(() => {
    // 进入待确认阶段后自动拉取试听音频（不自动播放），与首次引导保持一致，免去多点一次“加载并恢复试听”。
    if (
      !task?.can_confirm ||
      !task.task_id ||
      busy ||
      !configurationMatches ||
      previewUrl !== null ||
      requestedPreviewTaskRef.current === task.task_id
    ) {
      return;
    }
    requestedPreviewTaskRef.current = task.task_id;
    void controller.preview().then((loaded) => {
      if (loaded) setPlaybackFailed(false);
    });
  }, [task?.task_id, task?.can_confirm, busy, configurationMatches, previewUrl, controller.preview]);

  const startModelPreparation = (modelId: string): void => {
    // 后端需要先回收旧语音运行时；请求返回前没有任务快照，先把这段等待明确告诉用户。
    setStartingModelId(modelId);
    onVoiceSwitchChange?.(true);
    void controller.start(modelId).then(started => {
      if (!started) onVoiceSwitchChange?.(false);
    }).finally(() => setStartingModelId(null));
  };

  if (versionsOnly && !models.some(model => model.model_id === BREEZE_REALTIME)) return null;

  return (
    <Card>
      <CardHeader>
        <CardTitle>{versionsOnly ? "实时语音合成" : "语音模型"}</CardTitle>
        <CardDescription>
          {versionsOnly
            ? "选择 StreamVox 24k 版本。下载期间可以继续对话。准备试听会暂停当前语音，听完并确认后切换。其他模型可在「语音与音色」中管理。"
            : "下载其他模型时，现有语音可以继续使用。下载完成后，选择“准备并试听”来切换语音。"}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="rounded-lg bg-muted/50 px-4 py-3 text-sm">
          <p>当前语音模型：{currentModel?.display_name ?? (currentModelId || "尚未确认")}。</p>
          <p className="mt-1 text-muted-foreground">当前角色音色：{status.voice.role_name ?? "尚未绑定"}。</p>
        </div>

        {versionsOnly ? (
          <VoiceVersionPicker
            models={models}
            current={currentModelId}
            choice={controller.selectedModel}
            metal={controller.selection?.llama_backend === "metal"}
            disabled={busy || anyTaskRunning || !configurationMatches || task?.phase === "awaiting_confirmation"}
            onSelect={controller.setSelectedModel}
            onRefresh={() => void controller.refreshModels()}
            onDownload={(modelId) => void controller.download(modelId)}
            onPrepare={startModelPreparation}
          />
        ) : (
          <section className="space-y-3" aria-label="模型管理">
            <div className="flex items-center justify-between gap-3">
              <h3 className="font-medium">模型库</h3>
              <Button type="button" variant="ghost" disabled={busy} onClick={() => void controller.refreshModels()}>
                刷新下载状态
              </Button>
            </div>
            <TtsModelLibrary
              currentModelId={currentModelId}
              metalEnabled={controller.selection?.llama_backend === "metal"}
              disabled={busy || anyTaskRunning || !configurationMatches}
              downloadRunning={controller.downloadRunning}
              downloadTask={downloadTask}
              models={models}
              onDownload={(modelId) => void controller.download(modelId)}
              onPrepare={startModelPreparation}
            />
            {models.some(model => model.realtime) && (
              <div className="space-y-1 text-xs leading-5 text-muted-foreground">
                <ConversationRule />
                <p>
                  热首包是引擎预热后返回首块音频的时间。最近 12 个完整开头句段中，
                  满 3 段且合计至少 6 秒后，刷新可查看本次会话的结果。
                </p>
              </div>
            )}
            {!configurationMatches && controller.configuration !== null ? (
              <p className="text-xs text-warning" role="status">
                {controller.configuration.confirmed
                  ? "请先在下方确认或放弃未保存的运行方式与模型目录修改。"
                  : "首次在此页面下载或切换语音模型前，请先在下方确认运行方式与模型目录。"}
              </p>
            ) : null}
          </section>
        )}

        {startingModelId !== null && (!task || task.phase === "ready" || task.phase === "unconfigured") ? (
          <section className="space-y-2 rounded-md border border-primary/30 bg-primary/5 p-4" aria-label="语音任务启动中">
            <p role="status" className="text-sm font-medium">
              正在退出当前语音并准备{startingModel?.display_name ?? "新模型"}，请稍候…
            </p>
            <p className="text-xs text-muted-foreground">
              NearMate 正在安全释放旧语音资源。准备任务开始后，此处会显示详细进度。
            </p>
          </section>
        ) : null}

        {downloadTask && downloadTask.phase !== "idle" ? (
          <section className="space-y-3 rounded-md border p-4" aria-label="模型下载任务">
            <h3 className="font-medium">模型下载</h3>
            <TtsTaskProgress task={downloadTask} taskKind="download" />
            <div className="flex flex-wrap gap-2">
              {downloadTask.can_cancel ? (
                <Button type="button" variant="outline" disabled={busy} onClick={() => void controller.cancelDownload()}>
                  取消下载
                </Button>
              ) : null}
              {downloadTask.can_retry ? (
                <Button
                  type="button"
                  variant="outline"
                  disabled={busy || anyTaskRunning || !configurationMatches}
                  onClick={() => void controller.retryDownload()}
                >
                  继续下载
                </Button>
              ) : null}
            </div>
          </section>
        ) : null}

        {task && task.phase !== "unconfigured" && task.phase !== "ready" ? (
          <section className="space-y-3 rounded-md border p-4" aria-label="语音任务">
            <h3 className="font-medium">准备与试听确认</h3>
            <TtsTaskProgress task={task} />
            <div className="flex flex-wrap gap-2">
              {task.can_cancel ? (
                <Button type="button" variant="outline" disabled={busy} onClick={() => void controller.cancel()}>
                  {task.phase === "awaiting_confirmation" ? "放弃这次试听" : "取消准备"}
                </Button>
              ) : null}
              {task.can_retry && task.task_id ? (
                <Button type="button" variant="outline" disabled={busy || !configurationMatches} onClick={() => void controller.retry()}>
                  {getTtsFailureGuidance(task.error)?.retryLabel ?? "重新尝试"}
                </Button>
              ) : null}
              {task.can_confirm ? (
                <>
                  {!previewUrl || playbackFailed ? (
                    <Button
                      type="button"
                      variant="outline"
                      disabled={busy || !configurationMatches}
                      onClick={() =>
                        void controller.preview().then((loaded) => {
                          if (loaded) setPlaybackFailed(false);
                        })
                      }
                    >
                      {busy ? "正在加载试听…" : "重新加载试听"}
                    </Button>
                  ) : null}
                  <Button
                    type="button"
                    disabled={busy || anyTaskRunning || !configurationMatches || !controller.hasPlayedPreview || playbackFailed}
                    onClick={() => void controller.confirm()}
                  >
                    {busy ? "正在确认…" : "确认并使用这套音色"}
                  </Button>
                </>
              ) : null}
            </div>
            {previewUrl ? (
              <audio
                key={previewUrl}
                aria-label="角色语音试听"
                className="w-full"
                controls
                onEnded={() => {
                  setPlaybackFailed(false);
                  controller.markPreviewPlayed();
                }}
                onError={() => setPlaybackFailed(true)}
                src={previewUrl}
              />
            ) : task.can_confirm && busy ? (
              <p role="status" className="text-xs text-muted-foreground">正在自动加载试听音频…</p>
            ) : null}
            {playbackFailed ? <InlineBanner message="试听音频未能播放，请重新加载后再试。" tone="error" /> : null}
            {task.can_confirm && !controller.hasPlayedPreview && !playbackFailed ? (
              <p className="text-xs text-muted-foreground" role="status">
                请完整播放上方试听音频，听完后即可确认使用这套音色。
              </p>
            ) : null}
            {task.can_confirm && controller.hasPlayedPreview && !playbackFailed ? (
              <p className="text-xs font-medium text-success" role="status">
                试听已播放完成，可以点击“确认并使用这套音色”。
              </p>
            ) : null}
          </section>
        ) : null}

        {controller.error ? (
          <InlineBanner
            message={controller.error}
            onRetry={controller.initialError || (controller.pollError && !anyTaskRunning) ? controller.reload : undefined}
            retryLabel="重新读取进度"
            tone="error"
          />
        ) : null}

        <details
          className="rounded-md border p-4"
          onToggle={(event) => setIsExecutionOpen((event.currentTarget as HTMLDetailsElement).open)}
          open={isExecutionOpen}
        >
          <summary className="cursor-pointer text-sm font-medium">保存位置与运行设置</summary>
          <div className="mt-4">
            <TtsExecutionPanel active={isExecutionOpen} controller={controller} />
          </div>
        </details>
      </CardContent>
    </Card>
  );
}
