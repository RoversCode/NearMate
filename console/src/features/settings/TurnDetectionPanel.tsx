import { AudioLines, Check, LoaderCircle } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { HttpApiError } from "@/api/httpClient";
import {
  fetchTurnStatus,
  selectTurnModel,
  type TurnModel,
  type TurnStatus
} from "@/api/services/turnDetection";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { cn } from "@/lib/utils";

const names = { smart_turn: "Smart Turn", voxturn: "VoxTurn" };

function buttonAction(state: TurnStatus, model: TurnModel): string {
  if (state.phase === "preparing") return model === "voxturn" ? "正在准备" : "取消并使用";
  if (state.phase === "paused") return model === "voxturn" ? "提前恢复" : "保持使用";
  if (model === "smart_turn" && state.selected === "voxturn" && state.phase === "error") return "保持使用";
  if (model === state.active) return "使用中";
  if (model === "voxturn" && !state.cached) {
    const action = state.phase === "error" ? "下载修复" : "下载并切换";
    return `${action} · 最多 ${(state.size_mb / 1000).toFixed(2)} GB`;
  }
  return state.phase === "error" ? "重新加载" : "切换";
}

function canSelect(state: TurnStatus, model: TurnModel): boolean {
  return model !== state.selected || state.phase === "error" || state.phase === "paused";
}

export function TurnDetectionPanel({ baseUrl }: { baseUrl: string }) {
  const [state, setState] = useState<TurnStatus | null>(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const readRequest = useRef<AbortController | null>(null);
  const writing = useRef(false);

  const refresh = useCallback(async () => {
    if (writing.current || document.hidden) return;
    readRequest.current?.abort();
    const ticket = new AbortController();
    readRequest.current = ticket;
    try {
      const result = await fetchTurnStatus(baseUrl, ticket.signal);
      if (!ticket.signal.aborted) {
        setState(result);
        setError("");
      }
    } catch (failure) {
      if (ticket.signal.aborted || (failure instanceof HttpApiError && failure.status === 404)) return;
      setError("暂时无法读取接话模型，请刷新后重试。");
    }
  }, [baseUrl]);

  useEffect(() => {
    void refresh();
    const reload = () => void refresh();
    const onVisibilityChange = () => {
      if (document.hidden) readRequest.current?.abort();
      else reload();
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("focus", reload);
    return () => {
      readRequest.current?.abort();
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("focus", reload);
    };
  }, [refresh]);

  useEffect(() => {
    if (!state?.supported || saving || error || document.hidden) return;
    // 仅在此设置页打开时获取本机判断耗时。前一次读取完成后再计时。
    const timer = window.setTimeout(() => void refresh(), state.phase === "preparing" ? 700 : 3000);
    return () => window.clearTimeout(timer);
  }, [state, error, saving, refresh]);

  async function select(model: TurnModel) {
    if (writing.current || !state || !canSelect(state, model)) return;
    writing.current = true;
    readRequest.current?.abort();
    setSaving(true);
    setError("");
    try {
      setState(await selectTurnModel(baseUrl, model, model === "voxturn" && !state.cached && state.phase !== "paused"));
    } catch {
      setError("未能切换接话模型，请刷新后重试。");
    } finally {
      writing.current = false;
      setSaving(false);
    }
  }

  if (state && !state.supported) return null;
  const retry = error && <InlineBanner tone="error" message={error} onRetry={() => void refresh()} />;
  if (!state) return retry || null;

  const preparing = state.phase === "preparing";
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="flex items-center gap-2">
            <AudioLines className="size-5 text-primary" aria-hidden="true" />
            接话模型
          </CardTitle>
          <span className="text-xs font-medium text-primary" role="status">当前使用 {names[state.active]}</span>
        </div>
        <CardDescription>你停下来时，判断该接话还是继续听。切换从下次开口生效，在线对话模型保持不变。</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div role="group" aria-label="选择接话模型" className="grid gap-3 sm:grid-cols-2">
          {(["smart_turn", "voxturn"] as const).map((model) => {
            const active = model === state.active;
            const pending = model === "voxturn" && preparing;
            const action = buttonAction(state, model);
            return (
              <button
                key={model}
                type="button"
                aria-label={names[model]}
                aria-pressed={active}
                aria-describedby={`turn-action-${model} turn-model-${model}`}
                disabled={saving || !canSelect(state, model)}
                onClick={() => void select(model)}
                className={cn(
                  "min-w-0 rounded-lg border p-4 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  active ? "border-primary bg-primary/5" : "bg-card enabled:hover:border-primary/60",
                  saving && "opacity-70"
                )}
              >
                <span className="flex flex-wrap items-center justify-between gap-2 text-sm font-semibold">
                  {names[model]}
                  <span id={`turn-action-${model}`} className="inline-flex items-center gap-1 text-xs font-medium text-primary">
                    {pending ? <LoaderCircle className="size-3 animate-spin" aria-hidden="true" /> :
                      active ? <Check className="size-3" aria-hidden="true" /> : null}
                    {action}
                  </span>
                </span>
                <span className="mt-1.5 block text-xs leading-relaxed text-muted-foreground" id={"turn-model-" + model}>
                  {model === "smart_turn" ? "内置轻量模型，判断快，内存占用小。" :
                    "适合中文长句和思考停顿。权重约 1.3 GB，空间充足时另用约 1.25 GB 磁盘缓存。"}
                </span>
              </button>
            );
          })}
        </div>
        {(preparing || state.phase === "paused") && <p className="break-all text-sm" role="status">{state.message}</p>}
        {state.phase === "error" && <InlineBanner tone="warning" message={state.message} />}
        {retry}
        {state.last_decision && (
          <div className="text-xs tabular-nums text-muted-foreground">
            最近一次判断 · {names[state.last_decision.model]} · {state.last_decision.elapsed_ms} ms
            {state.last_vox_wait_ms != null && `（含等待 VoxTurn ${state.last_vox_wait_ms} ms）`}
          </div>
        )}
        {state.last_unavailable && (
          <div className="text-xs tabular-nums text-muted-foreground">
            本次未取得接话分数，已按停顿规则继续处理。
            {state.last_vox_wait_ms != null && `等待 VoxTurn ${state.last_vox_wait_ms} ms。`}
          </div>
        )}
        <p className="text-xs leading-relaxed text-muted-foreground">
          两种模型都在本机判断。VoxTurn 仅供非商业使用（CC BY-NC 4.0）。切回 Smart Turn 后会保留下载文件。
        </p>
      </CardContent>
    </Card>
  );
}
