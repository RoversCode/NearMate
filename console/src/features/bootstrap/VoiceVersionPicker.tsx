import type { TtsModelDescriptor } from "../../api/contracts/bootstrap";
import { Button } from "@/components/ui/button";
import { BREEZE_ORIGINAL, BREEZE_REALTIME, isBreezeModel } from "../streamvox/streamVoxModelOptions";
import { ConversationReadiness, ConversationRule } from "./ConversationReadiness";
import { formatTtsBytes } from "./TtsTaskProgress";

type VoiceVersionPickerProps = {
  models: TtsModelDescriptor[];
  current: string | null;
  choice: string;
  disabled: boolean;
  metal: boolean;
  onSelect: (id: string) => void;
  onDownload: (id: string) => void;
  onPrepare: (id: string) => void;
  onRefresh: () => void;
};

/** The same preview/confirmation task backs both Settings and the full model library. */
export function VoiceVersionPicker({
  models,
  current,
  choice,
  disabled,
  metal,
  onSelect,
  onDownload,
  onPrepare,
  onRefresh
}: VoiceVersionPickerProps): JSX.Element {
  const options = models.filter((model) => isBreezeModel(model.model_id));
  const selected = isBreezeModel(choice) ? choice : metal ? BREEZE_REALTIME : BREEZE_ORIGINAL;
  const target = options.find((option) => option.model_id === selected);
  const same = selected === current;
  const installed = target?.local_state === "downloaded";
  const canDownload = target?.local_state === "not_downloaded" || target?.local_state === "incomplete";
  const timing = metal ? target?.realtime : undefined;
  const lagging = timing?.source === "session" && !timing.supported;
  return (
    <div className="space-y-3">
      <fieldset aria-label="StreamVox 24k 版本" disabled={disabled} className="grid min-w-0 gap-3 sm:grid-cols-2">
        {options.map((model) => {
          const live = model.model_id === BREEZE_REALTIME;
          const pending = model.local_state !== "downloaded";
          const unavailable = !model.download_available || (live && !metal);
          const size = model.total_size_bytes ?? model.estimated_size_bytes;
          return (
            <label
              key={model.model_id}
              className={`flex min-w-0 items-start gap-3 rounded-lg border p-4 ${selected === model.model_id ? "border-primary bg-primary/5" : "bg-background"} ${disabled || unavailable ? "cursor-not-allowed opacity-65" : "cursor-pointer hover:border-primary/60"}`}
            >
              <input
                type="radio"
                name="streamvox-version"
                checked={selected === model.model_id}
                value={model.model_id}
                className="mt-1 shrink-0 accent-primary"
                disabled={unavailable}
                onChange={() => onSelect(model.model_id)}
              />
              <span className="min-w-0">
                <span className="flex flex-wrap items-center gap-2 font-medium">
                  {live ? "实时版" : "原版"}
                  {model.is_default && metal ? (
                    <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs text-primary">默认</span>
                  ) : null}
                  {current === model.model_id ? <span className="text-xs text-primary">当前使用</span> : null}
                </span>
                <span className="mt-1 block text-sm">
                  {live ? "低延迟混合量化，音色和发音可能略有变化" : "保留原始精度，长句需要缓冲"}
                </span>
                <span className="mt-1 block text-xs leading-5 text-muted-foreground">
                  {live && !metal ? (
                    "实时版需要 Metal，请在运行设置中启用。"
                  ) : (
                    <>
                      {model.apple_upgrade ? "当前为通用版" : pending ? "需下载" : "已下载"}
                      {size != null ? ` · ${formatTtsBytes(size)}` : ""}
                    </>
                  )}
                </span>
              </span>
            </label>
          );
        })}
      </fieldset>
      {lagging && (
        <p role="status" className="rounded-md bg-muted px-3 py-2 text-sm">
          {timing.rtf >= 1 ? "本次会话的合成速度低于播放速度，需要先缓冲。" : "本次会话有多处播放中断。"}
          可以减少同时运行的图形或推理任务，再对话几轮并刷新。
        </p>
      )}
      {timing && (
        <details className="text-sm">
          <summary className="cursor-pointer font-medium">查看所选版本的合成表现</summary>
          <div className="mt-2 space-y-2 rounded-md border p-3">
            <ConversationReadiness value={timing} />
            <ConversationRule />
            <p className="text-xs leading-5 text-muted-foreground">
              至少完成 3 个回答的开头句段且累计生成 6 秒音频后，可刷新查看本次会话最近 12 个开头句段的表现。
            </p>
            <Button type="button" variant="outline" disabled={disabled} onClick={onRefresh}>
              刷新合成表现
            </Button>
          </div>
        </details>
      )}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs leading-5 text-muted-foreground">两版均源自 Breeze TTS 2，仅限研究与非商业使用。</p>
        <Button
          type="button"
          disabled={
            disabled ||
            !target?.download_available ||
            same ||
            (!installed && !canDownload) ||
            (!metal && selected === BREEZE_REALTIME)
          }
          onClick={() => (installed ? onPrepare(selected) : onDownload(selected))}
        >
          {same
            ? "正在使用所选版本"
            : installed
              ? "准备并试听所选版本"
              : target?.local_state === "incomplete"
                ? "继续下载所选版本"
                : "下载所选版本"}
        </Button>
      </div>
    </div>
  );
}
