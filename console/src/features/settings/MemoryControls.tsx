import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SettingRow } from "@/components/layout/SettingRow";
import { Switch } from "@/components/ui/switch";
import {
  kindLabels,
  statusLabels,
  localDay,
  type MemoryChange,
  type MemoryDetails,
  type MemoryEntry,
  type MemoryKind,
  type MemoryStatus,
  type MemorySnapshot
} from "../../../../shared/personalMemory";

const selectStyle =
  "h-9 rounded-md border border-input bg-background px-2 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50";

type ControlsProps = { data: MemorySnapshot; locked: boolean; apply(change: MemoryChange): Promise<void> };

export function LearningControls({ data, locked, apply }: ControlsProps) {
  if (data.online_enabled === undefined) return null;
  const task = data.learning;
  const working = task?.phase === "working";
  const active = data.suggestions_enabled && data.online_enabled;
  return (
    <>
      <SettingRow
        title="在线提炼"
        description="对话停顿后，把本段文字、必要的助手提问和相关已确认记忆发送给已配置的 DeepSeek Flash。按用量计费，不等待提炼就能继续聊天。"
      >
        <Switch
          aria-label="在线提炼"
          checked={data.online_enabled}
          disabled={locked || !data.suggestions_enabled}
          onCheckedChange={(enabled) => void apply({ action: "online", enabled })}
        />
      </SettingRow>
      {active && (
        <div className="space-y-3 py-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <span className="text-sm font-medium">提炼与归纳 · DeepSeek Flash</span>
            <Button
              size="sm"
              variant="outline"
              disabled={locked || working || !task?.queued}
              onClick={() => void apply({ action: "analyze" })}
            >
              {task?.phase === "error" ? "重试提炼" : "现在提炼"}
            </Button>
          </div>
          {task && (
            <div
              role="status"
              className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-muted/60 px-3 py-2 text-xs text-muted-foreground"
            >
              <span>
                {working
                  ? "正在提炼，确认后才保存"
                  : task.phase === "error"
                    ? "本次提炼失败，请检查 DeepSeek 设置后重试"
                    : task.phase === "retry"
                      ? "连接暂时失败，稍后自动重试"
                      : task.phase === "unavailable"
                        ? "在线服务不可用"
                        : task.queued
                          ? "等待对话停顿，已有 " + task.queued + " 轮"
                          : task.last === "reflect"
                            ? "已归纳已确认的记忆"
                            : task.last === "extract"
                              ? "本段已整理"
                              : "等待新对话"}
                {task.skipped > 0 ? " · 有 " + task.skipped + " 轮因积压跳过" : ""}
              </span>
              <span>记忆整理已请求 {task.requests} 次</span>
            </div>
          )}
          <p className="text-xs leading-relaxed text-muted-foreground">
            只处理开启后的新对话。关闭提炼会丢弃待处理内容和建议，已发送的请求无法收回。
          </p>
          {data.reminder_sync_enabled !== undefined && (
            <SettingRow
              className="pb-0 pt-1"
              title="改期时询问同步提醒"
              description="提到改期时，后台将这段话和待响铃的日程交给 Flash 匹配。保留原来的提前量，在聊天窗或桌宠上询问，确认后才调整。"
            >
              <Switch
                aria-label="改期时询问同步提醒"
                checked={data.reminder_sync_enabled}
                disabled={locked}
                onCheckedChange={(enabled) => void apply({ action: "reminder_sync", enabled })}
              />
            </SettingRow>
          )}
          <SettingRow
            className="pb-0 pt-1"
            title="跨会话归纳"
            description="空闲时从不同日期或会话的已确认记录中找出重复习惯，最多每日自动整理一次。归纳仍需确认。"
          >
            <div className="flex items-center gap-3">
              <Button
                size="sm"
                variant="ghost"
                disabled={
                  locked ||
                  working ||
                  !data.recall_enabled ||
                  !data.consolidation_enabled ||
                  data.entries.length < 2
                }
                onClick={() => void apply({ action: "consolidate" })}
              >
                现在归纳
              </Button>
              <Switch
                aria-label="跨会话归纳"
                checked={!!data.consolidation_enabled}
                disabled={locked || !data.recall_enabled}
                onCheckedChange={(enabled) => void apply({ action: "consolidation", enabled })}
              />
            </div>
          </SettingRow>
        </div>
      )}
      <SettingRow
        title="主动关心"
        description={
          <>
            只跟进你单独允许的事项。当地时间 9–21 点，聊天窗口空闲时用文字问一次，至少间隔 24
            小时。不会播报或创建提醒。
            {data.care_paused && (
              <p className="mt-1 text-xs text-primary">已按你的要求暂停，本次重新开启可恢复。</p>
            )}
            {!data.recall_enabled && <p>开启回忆后才可使用。</p>}
          </>
        }
      >
        <Switch
          aria-label="主动关心"
          checked={!!data.proactive_enabled}
          disabled={locked || (!data.recall_enabled && !data.proactive_enabled)}
          onCheckedChange={(enabled) => void apply({ action: "proactive", enabled })}
        />
      </SettingRow>
    </>
  );
}

export function MemoryFields({
  row,
  locked,
  avoid,
  update
}: {
  row: MemoryDetails;
  locked: boolean;
  avoid: boolean;
  update(fields: MemoryDetails): void;
}) {
  const isEvent = row.kind === "event";
  const open = isEvent && (row.status === "planned" || row.status === "ongoing");
  function patch(partial: Partial<MemoryDetails>) {
    update({ ...row, ...partial });
  }
  return (
    <fieldset disabled={locked} className="space-y-3 rounded-lg border bg-muted/20 p-3 text-xs">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1">
          类别
          <select
            className={selectStyle}
            aria-label="类别"
            value={row.kind}
            onChange={(e) =>
              patch({
                kind: e.target.value as MemoryKind,
                status: e.target.value === "event" ? "ongoing" : "active",
                event_date: null,
                global_scope: false,
                follow_up: false
              })
            }
          >
            {Object.entries(kindLabels).map(([key, value]) => (
              <option key={key} value={key}>
                {value}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          主题
          <Input
            maxLength={48}
            placeholder="例如，第一次画展"
            value={row.topic}
            onChange={(e) => patch({ topic: e.target.value })}
          />
        </label>
        <label className="flex flex-col gap-1 sm:col-span-2">
          适用场景
          <Input
            maxLength={64}
            value={row.scope}
            placeholder="例如，出差坐高铁时。没有限制可留空"
            onChange={(e) => patch({ scope: e.target.value, global_scope: false })}
          />
        </label>
        {isEvent && (
          <>
            <label className="flex flex-col gap-1">
              进展
              <select
                aria-label="进展"
                className={selectStyle}
                value={row.status}
                onChange={(e) =>
                  patch({
                    status: e.target.value as MemoryStatus,
                    follow_up: row.follow_up && ["planned", "ongoing"].includes(e.target.value)
                  })
                }
              >
                {Object.entries(statusLabels).map(([key, value]) => (
                  <option key={key} value={key}>
                    {value}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1">
              发生日期
              <Input
                type="date"
                value={row.event_date ?? ""}
                onChange={(e) => patch({ event_date: e.target.value || null })}
              />
            </label>
          </>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={row.important}
            onChange={(e) => patch({ important: e.target.checked })}
          />
          重要经历
        </label>
        {row.kind === "interaction" && !row.scope && (
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={row.global_scope}
              onChange={(e) => patch({ global_scope: e.target.checked })}
            />
            全局称呼或表达习惯
          </label>
        )}
        {open && !avoid && (
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={row.follow_up}
              onChange={(e) => patch({ follow_up: e.target.checked })}
            />
            允许跟进一次
          </label>
        )}
        {avoid && <span className="text-muted-foreground">按你的要求不主动追问</span>}
      </div>
    </fieldset>
  );
}

export const memoryGroups = {
  all: "全部",
  profile: "背景与偏好",
  recent: "近况",
  important: "重要经历",
  interaction: "相处方式",
  event: "全部事件"
};
export type MemoryGroup = keyof typeof memoryGroups;
export function matchesGroup(row: MemoryEntry, group: MemoryGroup) {
  if (group === "all") return true;
  if (group === "important") return !!row.important;
  if (group === "recent") {
    if (row.kind !== "event" || row.status === "cancelled") return false;
    const day = row.event_date || row.observed_on || row.updated_at.slice(0, 10);
    const days = (Date.parse(day) - Date.parse(localDay())) / 86400000;
    return days >= -14 && days <= 30;
  }
  return group === (row.kind || "profile");
}
