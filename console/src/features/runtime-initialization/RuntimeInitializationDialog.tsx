import { CheckCircle2, Circle, LoaderCircle, RotateCcw, TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { NEARMATE_HELP_LINKS } from "@/brand/helpLinks";
import type { RuntimeInitializationStatus } from "./runtime-status";

const INIT_PHASES = [
  { id: "cleanup", label: "清理旧会话" },
  { id: "input_models", label: "准备语音识别" },
  { id: "assistant", label: "启动助手" },
  { id: "media", label: "连接语音通道" }
] as const;

/**
 * 显示无法关闭的初始化窗口，呈现真实阶段进度并在失败时提供重试与排障入口。
 *
 * Args:
 *   runtime: NearMate 本地服务确认的当前阶段。
 *   connectionError: 读取进度或重试失败的安全提示。
 *   retrying: 重试请求是否正在提交。
 *   onRetry: 重新初始化操作。
 *   onRead: 重新读取进度操作。
 * Returns:
 *   圈禁焦点并阻止背景交互的进度窗口。
 */
export function RuntimeInitializationDialog({ runtime, connectionError, retrying, onRetry, onRead }: {
  runtime: RuntimeInitializationStatus;
  connectionError: string;
  retrying: boolean;
  onRetry: () => void;
  onRead: () => void;
}): JSX.Element {
  const failed = runtime.state === "failed";
  const currentPhaseIndex = INIT_PHASES.findIndex((item) => item.id === runtime.phase);

  return (
    <Dialog open>
      <DialogContent
        className="max-w-md"
        onEscapeKeyDown={(event) => event.preventDefault()}
        onInteractOutside={(event) => event.preventDefault()}
        onPointerDownOutside={(event) => event.preventDefault()}
        showCloseButton={false}
      >
        <DialogHeader>
          <div className={`mb-3 flex size-12 items-center justify-center rounded-xl ${failed ? "bg-destructive/10 text-destructive" : "bg-primary/10 text-primary"}`}>
            {failed ? <TriangleAlert className="size-6" /> : <LoaderCircle className="size-6 animate-spin" />}
          </div>
          <DialogTitle>{failed ? "NearMate 初始化未完成" : "正在初始化 NearMate"}</DialogTitle>
          <DialogDescription>
            {failed
              ? "必要组件启动遇到问题，你可以重新初始化或查看排查指南。"
              : "必要组件准备完成后会自动继续。"}
          </DialogDescription>
        </DialogHeader>

        {!failed ? (
          <ol aria-label="初始化阶段进度" className="grid grid-cols-2 gap-2 text-xs">
            {INIT_PHASES.map((phase, index) => {
              const isDone = currentPhaseIndex > index;
              const isCurrent = currentPhaseIndex === index;
              return (
                <li
                  aria-current={isCurrent ? "step" : undefined}
                  className={`flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 ${
                    isCurrent
                      ? "border-primary/40 bg-primary/5 font-medium text-foreground"
                      : isDone
                        ? "border-success/30 bg-success/5 text-success"
                        : "border-border/60 text-muted-foreground"
                  }`}
                  key={phase.id}
                >
                  {isDone ? (
                    <CheckCircle2 aria-hidden="true" className="size-3.5 shrink-0" />
                  ) : isCurrent ? (
                    <LoaderCircle aria-hidden="true" className="size-3.5 shrink-0 animate-spin text-primary" />
                  ) : (
                    <Circle aria-hidden="true" className="size-3.5 shrink-0 opacity-40" />
                  )}
                  <span>{phase.label}</span>
                </li>
              );
            })}
          </ol>
        ) : null}

        <div className="rounded-lg border bg-muted/40 p-4" role="status" aria-live="polite">
          <p className="text-sm font-medium">{runtime.message}</p>
        </div>

        {connectionError ? (
          <div className="space-y-3">
            <p role="alert" className="text-sm text-destructive">{connectionError}</p>
            <Button variant="outline" onClick={onRead}>重新读取进度</Button>
          </div>
        ) : null}

        {failed ? (
          <div className="flex flex-wrap items-center gap-3">
            {runtime.retryable ? (
              <Button disabled={retrying} onClick={onRetry}>
                <RotateCcw className="mr-2 size-4" />
                {retrying ? "正在重试…" : "重新初始化"}
              </Button>
            ) : null}
            <a
              className="text-sm text-primary underline underline-offset-4"
              href={NEARMATE_HELP_LINKS.troubleshooting}
              rel="noopener noreferrer"
              target="_blank"
            >
              查看常见问题与排查方法
            </a>
          </div>
        ) : null}

        <p className="text-xs leading-relaxed text-muted-foreground">
          {failed
            ? runtime.retryable
              ? "如果重试仍未恢复，请先检查网络或本机环境后重新启动 NearMate。"
              : "当前无法直接重试，请查看排查指南或重新启动 NearMate 本地服务。"
            : "准备期间请保持 NearMate 开启，完成后即可继续使用。"}
        </p>
      </DialogContent>
    </Dialog>
  );
}
