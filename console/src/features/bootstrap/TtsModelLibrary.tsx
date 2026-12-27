import { Button } from "@/components/ui/button";
import { BREEZE_REALTIME, requiresNonCommercialUse } from "../streamvox/streamVoxModelOptions";
import { ConversationReadiness } from "./ConversationReadiness";
import type { TtsModelDescriptor, TtsSetupTask } from "../../api/contracts/bootstrap";
import { formatTtsBytes } from "./TtsTaskProgress";

type TtsModelLibraryProps = {
  models: TtsModelDescriptor[];
  currentModelId: string | null;
  downloadTask: TtsSetupTask | null;
  downloadRunning: boolean;
  disabled: boolean;
  metalEnabled?: boolean;
  onDownload: (modelId: string) => void;
  onPrepare: (modelId: string) => void;
};

const LOCAL_STATE_LABELS = {
  unknown: "下载状态待确认", not_downloaded: "未下载", incomplete: "下载未完成",
  downloaded: "已下载", unavailable: "当前版本不可下载"
};

/**
 * 按本机文件事实展示模型，分开下载和切换当前角色语音。
 * Args:
 *   props: 模型清单、当前语音模型、文件任务状态和用户操作。
 * Returns:
 *   每个模型的下载状态与明确操作按钮。
 */
export function TtsModelLibrary({ models, currentModelId, downloadTask, downloadRunning, disabled, metalEnabled, onDownload, onPrepare }: TtsModelLibraryProps): JSX.Element {
  return <div className="grid gap-3 sm:grid-cols-2" aria-label="语音模型库">
    {models.map(model => {
      const localState = model.local_state ?? "unknown";
      const requiresMetal = model.model_id === BREEZE_REALTIME && !metalEnabled;
      const isCurrent = model.model_id === currentModelId;
      const canUpgrade = isCurrent && model.apple_upgrade === true;
      const isDownloading = downloadRunning && downloadTask?.model_id === model.model_id;
      const size = model.total_size_bytes ?? model.estimated_size_bytes;
      return <article key={model.model_id} aria-label={model.display_name} className={`flex flex-col gap-3 rounded-lg border p-4 ${isCurrent ? "border-primary/50 bg-primary/5" : "bg-background"}`}>
        <div className="flex items-start justify-between gap-2">
          <div className="flex min-w-0 flex-wrap items-center gap-1.5">
            <h3 className="font-medium">{model.display_name}</h3>
            {model.is_default && !requiresMetal ? <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">默认</span> : null}
          </div>
          <span className={`shrink-0 rounded-full px-2 py-0.5 text-xs ${localState === "downloaded" ? "bg-primary/10 text-primary" : "bg-muted text-muted-foreground"}`}>{canUpgrade ? "当前为通用版" : isDownloading ? "下载中" : LOCAL_STATE_LABELS[localState]}</span>
        </div>
        <p className="text-sm text-muted-foreground">{size == null ? "大小待确认" : formatTtsBytes(size)}
          {requiresNonCommercialUse(model.model_id) ? " · 仅限研究与非商业使用" : null}
        </p>
        {requiresMetal ? (
          <p className="text-xs leading-5 text-muted-foreground">实时版需要 Metal，请在运行设置中启用。</p>
        ) : canUpgrade ? (
          <p className="text-xs leading-5 text-muted-foreground">
            升级将暂停当前语音并替换为 Mac 权重，保留角色和参考录音。试听确认后即可继续使用。
          </p>
        ) : <ConversationReadiness value={model.realtime} />}
        <div className="mt-auto">
          {canUpgrade ? <Button type="button" variant="outline" disabled={disabled}
            onClick={() => onPrepare(model.model_id)}>升级并试听 Mac 版</Button>
            : isCurrent ? <Button type="button" variant="outline" disabled>当前使用</Button>
            : localState === "downloaded" ? <Button type="button" variant="outline" aria-label={`准备并试听 ${model.display_name}`} disabled={disabled || requiresMetal} onClick={() => onPrepare(model.model_id)}>准备并试听</Button>
              : <Button type="button" variant="outline" aria-label={`下载 ${model.display_name}`} disabled={disabled || model.download_available === false || localState === "unknown" || localState === "unavailable"} onClick={() => onDownload(model.model_id)}>{isDownloading ? "正在下载" : localState === "incomplete" ? "继续下载" : "下载模型"}</Button>}
        </div>
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer">模型信息</summary>
          <div className="mt-2 space-y-1 break-words">
            {model.verification_status ? <p>{model.verification_status}</p> : null}
            {model.repository ? <p>来源：{model.repository}</p> : null}
            {model.backend_note ? <p>{model.backend_note}</p> : null}
            <p>文件完整性会在准备语音前再次校验。</p>
          </div>
        </details>
      </article>;
    })}
  </div>;
}
