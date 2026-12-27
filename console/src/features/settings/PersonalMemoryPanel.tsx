import { BookHeart, Check, Download, Pin, Pencil, Plus, RefreshCw, Search, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  MemoryRequestError,
  detailLabel,
  detailsOf,
  learningDelay,
  localDay,
  memoryDefaults,
  type MemoryDetails,
  memoryErrorMessage,
  requestMemory,
  type MemoryChange,
  type MemoryEntry,
  type MemorySnapshot
} from "../../../../shared/personalMemory";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { SettingRow } from "@/components/layout/SettingRow";

import {
  MemoryFields,
  LearningControls,
  memoryGroups,
  matchesGroup,
  type MemoryGroup
} from "./MemoryControls";

type Props = { active: boolean; baseUrl: string; onDirtyChange?(dirty: boolean): void };
type Draft = {
  action: "add" | "edit" | "confirm";
  id: string;
  text: string;
  details?: MemoryDetails;
  avoid?: boolean;
};
type Removal = { action: "clear" } | { action: "delete"; entry: MemoryEntry };

const sourceLabels = { manual: "手动填写", confirmed: "已确认建议", explicit: "对话中指定" };
const devices = { mlx: "Metal", cuda: "CUDA", int8: "CPU INT8" };
const dateFormat = new Intl.DateTimeFormat("zh-CN", { month: "short", day: "numeric", year: "numeric" });

export function PersonalMemoryPanel({ active, baseUrl, onDirtyChange }: Props) {
  const [snapshot, setSnapshot] = useState<MemorySnapshot | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [remove, setRemove] = useState<Removal | null>(null);
  const [group, setGroup] = useState<MemoryGroup>("all");
  const [filter, setFilter] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const suggestionsRef = useRef<HTMLDivElement>(null);
  const savedRef = useRef<HTMLDivElement>(null);
  const ticket = useRef(0);
  const saving = useRef(false);
  const semantic = snapshot?.semantic;
  const editing = !!draft;
  const locked = busy || editing || !!remove;
  const paused = useRef(false);
  paused.current = locked;
  const refresh = useCallback(
    async (signal?: AbortSignal) => {
      if (saving.current) return;
      const id = ++ticket.current;
      try {
        const updated = await requestMemory(baseUrl, { signal });
        if (!signal?.aborted && ticket.current === id) {
          setSnapshot(updated);
          return updated;
        }
      } catch (failure) {
        if (!signal?.aborted && ticket.current === id) {
          setSnapshot(null);
          setError(memoryErrorMessage(failure));
        }
      }
    },
    [baseUrl]
  );

  useEffect(() => {
    if (!active) return;
    const reload = () => {
      if (!paused.current) void refresh();
    };
    reload();
    window.addEventListener("focus", reload);
    return () => {
      ticket.current++;
      window.removeEventListener("focus", reload);
    };
  }, [active, refresh]);

  useEffect(() => {
    const delay = semantic?.phase === "preparing" ? 900 : learningDelay(snapshot);
    if (!active || locked || !delay || document.hidden) return;
    // 等本次请求返回后再计时。进入编辑或确认窗口时废弃在途的轮询。
    const request = new AbortController();
    const timer = window.setTimeout(() => void refresh(request.signal), delay);
    return () => {
      window.clearTimeout(timer);
      request.abort();
    };
  }, [active, locked, semantic, snapshot, refresh]);

  useEffect(() => {
    onDirtyChange?.(editing);
  }, [editing, onDirtyChange]);
  useEffect(() => {
    setFilter("");
    setGroup("all");
  }, [snapshot?.card_id]);

  async function apply(change: MemoryChange) {
    if (!snapshot || saving.current) return;
    saving.current = true;
    ticket.current++;
    setBusy(true);
    setError("");
    try {
      const next = await requestMemory(baseUrl, { write: { current: snapshot, change } });
      setSnapshot(next);
      setDraft(null);
      setRemove(null);
      if (change.action === "add" || change.action === "confirm") {
        setFilter("");
        setGroup("all");
      }
    } catch (failure) {
      setError(memoryErrorMessage(failure));
      if (failure instanceof MemoryRequestError && failure.status === 409) {
        setRemove(null);
        saving.current = false;
        const latest = await refresh();
        const unchanged =
          latest &&
          latest.card_id === snapshot.card_id &&
          draft &&
          (draft.action === "add" ||
            (draft.action === "edit" &&
              latest.entries.some(
                (item) =>
                  item.id === draft.id &&
                  JSON.stringify(item) ===
                    JSON.stringify(snapshot.entries.find((entry) => entry.id === item.id))
              )) ||
            (draft.action === "confirm" &&
              latest.suggestions.some(
                (item) =>
                  item.id === draft.id &&
                  JSON.stringify(item) ===
                    JSON.stringify(snapshot.suggestions.find((entry) => entry.id === item.id))
              )));
        if (unchanged) {
          setError("列表已更新，保留了你的草稿。请核对后再保存。");
        } else {
          setDraft(null);
        }
      }
    } finally {
      saving.current = false;
      setBusy(false);
    }
  }

  function submitDraft() {
    if (!draft || !draft.text.trim()) return;
    const text = draft.text.trim();
    const details = draft.details;
    void apply(
      draft.action === "add"
        ? { action: "add", text, details }
        : { action: draft.action, id: draft.id, text, details }
    );
  }

  const editor = draft && (
    <form
      className="space-y-2"
      onSubmit={(event) => {
        event.preventDefault();
        submitDraft();
      }}
    >
      <Input
        aria-label="记忆内容"
        autoFocus
        disabled={busy}
        maxLength={180}
        value={draft.text}
        placeholder="例如，我喜欢不加糖的拿铁"
        onChange={(event) => setDraft({ ...draft, text: event.target.value })}
      />
      {draft.details && (
        <MemoryFields
          row={draft.details}
          avoid={!!draft.avoid}
          locked={busy}
          update={(details) => setDraft({ ...draft, details })}
        />
      )}
      <div className="flex flex-wrap items-center gap-2">
        <span className="mr-auto text-xs text-muted-foreground">{draft.text.length} / 180</span>
        <Button
          size="sm"
          type="button"
          variant="ghost"
          disabled={busy}
          onClick={() => {
            setDraft(null);
            setError("");
          }}
        >
          取消
        </Button>
        <Button size="sm" type="submit" disabled={busy || !draft.text.trim()}>
          {draft.action === "confirm" ? "确认保存" : "保存记忆"}
        </Button>
      </div>
    </form>
  );
  const banner = error && !remove && (
    <InlineBanner
      tone="error"
      message={error}
      onDismiss={() => setError("")}
      onRetry={
        snapshot
          ? undefined
          : () => {
              setError("");
              void refresh();
            }
      }
    />
  );
  if (!snapshot)
    return banner || (active ? <p className="text-sm text-muted-foreground">正在读取本地记忆…</p> : null);
  const entries = snapshot.entries
    .filter(
      (item) =>
        matchesGroup(item, group) &&
        [item.text, item.topic, item.scope, item.event_date]
          .join(" ")
          .toLowerCase()
          .includes(filter.trim().toLowerCase())
    )
    .sort((a, b) => Number(!!b.pinned) - Number(!!a.pinned));
  const structured = snapshot.online_enabled !== undefined;

  function exportConfirmed(data: MemorySnapshot) {
    const entries = data.entries.map(({ session: _, ...row }: MemoryEntry & { session?: string }) => row);
    const payload = JSON.stringify(
      { card_name: data.card_name, exported_at: new Date().toISOString(), entries },
      null,
      2
    );
    const link = document.createElement("a");
    const url = URL.createObjectURL(new Blob([payload], { type: "application/json" }));
    link.href = url;
    link.download = "NearMate-记忆-" + localDay() + ".json";
    link.click();
    window.setTimeout(URL.revokeObjectURL.bind(URL, url), 1000);
  }

  return (
    <>
      {banner}
      <Card>
        <CardHeader>
          <div className="flex items-center justify-between gap-3">
            <CardTitle className="flex min-w-0 items-center gap-2">
              <BookHeart className="size-5 shrink-0 text-primary" aria-hidden="true" />
              <span className="break-all">{snapshot.card_name}的长期记忆</span>
            </CardTitle>
            <Button
              variant="ghost"
              size="sm"
              disabled={locked}
              onClick={() => {
                setError("");
                void refresh();
              }}
            >
              <RefreshCw />
              刷新
            </Button>
          </div>
          <CardDescription>
            每个角色在本机单独保存。说“记住我喜欢喝茶”可直接保存，说“刚才那段别记”可撤回本次对话的建议。请勿填写敏感信息。
          </CardDescription>
          {structured && (
            <div className="flex flex-wrap gap-2 pt-2">
              {snapshot.suggestions.length > 0 && (
                <Button
                  aria-label="查看待确认建议"
                  disabled={locked}
                  size="sm"
                  onClick={() => suggestionsRef.current?.scrollIntoView({ block: "start" })}
                >
                  待确认 {snapshot.suggestions.length}
                </Button>
              )}
              <Button
                variant="outline"
                size="sm"
                aria-label="查看已保存记忆"
                disabled={locked}
                onClick={() => savedRef.current?.scrollIntoView({ block: "start" })}
              >
                已保存 {snapshot.entries.length}
              </Button>
            </div>
          )}
        </CardHeader>
        <CardContent className="divide-y">
          <SettingRow
            title="从对话中发现偏好"
            description="明确偏好在本机识别。开启在线提炼后还能发现跨轮提到的事情。建议需你确认才保存，关闭或重启后台会清除待确认内容。"
          >
            <Switch
              aria-label="从对话中发现偏好"
              checked={snapshot.suggestions_enabled}
              disabled={locked}
              onCheckedChange={(enabled) => void apply({ action: "suggestions", enabled })}
            />
          </SettingRow>
          <SettingRow
            title="在对话中使用记忆"
            description="开启后，相关条目会随你的问题发送给当前聊天模型。关闭后保留已保存的条目。"
          >
            <Switch
              aria-label="在对话中使用记忆"
              checked={snapshot.recall_enabled}
              disabled={locked}
              onCheckedChange={(enabled) => void apply({ action: "recall", enabled })}
            />
          </SettingRow>
          <LearningControls data={snapshot} locked={locked} apply={apply} />
          {semantic && (
            <SettingRow
              title="本机语义检索"
              description={
                <>
                  <span>
                    换个说法也能找到记忆。此设置对本机所有角色生效，每个角色只能检索自己已保存的内容。
                  </span>
                  <div className="mt-1 text-xs" role="status">
                    {semantic.phase === "off" && (
                      <>首次开启下载约 {semantic.size_mb} MB 的 E5 Small，优先从魔搭下载。</>
                    )}
                    {semantic.phase === "standby" && (
                      <>E5 Small 已启用。有可检索的记忆时自动加载。</>
                    )}
                    {semantic.phase === "preparing" && (
                      <>{semantic.progress || "正在准备模型"}，期间使用关键词。关闭可取消。</>
                    )}
                    {semantic.phase === "ready" && (
                      <>
                        E5 Small · {devices[semantic.backend]} 已就绪。
                        {snapshot.recall_enabled ? "关闭后保留模型文件。" : "当前角色已关闭回忆。"}
                      </>
                    )}
                    {semantic.phase === "error" && (
                      <>模型暂不可用，已回到关键词检索。重试会检查文件并下载缺失的部分。</>
                    )}
                  </div>
                </>
              }
            >
              <div className="flex items-center gap-3">
                {semantic.phase === "error" && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={locked}
                    onClick={() => void apply({ action: "semantic", enabled: true })}
                  >
                    重试加载
                  </Button>
                )}
                <Switch
                  aria-label="本机语义检索"
                  checked={semantic.phase !== "off"}
                  disabled={locked}
                  onCheckedChange={(enabled) => void apply({ action: "semantic", enabled })}
                />
              </div>
            </SettingRow>
          )}
        </CardContent>
      </Card>
      {snapshot.suggestions_enabled && snapshot.suggestions.length > 0 ? (
        <Card ref={suggestionsRef} className="border-primary/25 bg-primary/[0.035]">
          <CardHeader>
            <CardTitle>待确认 · {snapshot.suggestions.length}</CardTitle>
            <CardDescription>先检查文字。只有你确认的内容才会加入长期记忆。</CardDescription>
          </CardHeader>
          <CardContent className="divide-y">
            {snapshot.suggestions.map((row) => (
              <div className="space-y-2 py-3 first:pt-0 last:pb-0" key={row.id}>
                {row.details && (
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                    <span>
                      {row.origin === "reflection"
                        ? "多次经历归纳"
                        : row.origin === "online"
                          ? "在线提炼"
                          : "本机发现"}{" "}
                      · {detailLabel(row.details, row.avoid_asking)}
                    </span>
                  </div>
                )}
                {row.replaces ? (
                  <p className="break-words text-xs text-muted-foreground">
                    确认后将替换「{row.replaces}」
                    {row.replaces_details && "（" + detailLabel(row.replaces_details) + "）"}
                    {row.operation === "transition" ? "，原内容只在回顾时使用。" : "，原内容将移除。"}
                  </p>
                ) : null}
                {draft?.id === row.id ? (
                  editor
                ) : (
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <p className="min-w-0 flex-1 basis-44 break-words text-sm leading-relaxed">{row.text}</p>
                    <div className="flex flex-wrap items-center gap-1">
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={locked}
                        onClick={() => void apply({ action: "dismiss", id: row.id })}
                      >
                        忽略
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={locked}
                        onClick={() =>
                          setDraft({
                            action: "confirm",
                            id: row.id,
                            text: row.text,
                            details: row.details,
                            avoid: row.avoid_asking
                          })
                        }
                      >
                        修改建议
                      </Button>
                      <Button
                        size="sm"
                        disabled={locked}
                        onClick={() => void apply({ action: "confirm", id: row.id })}
                      >
                        <Check />
                        确认保存
                      </Button>
                    </div>
                  </div>
                )}
                {row.evidence?.length && row.origin !== "local" ? (
                  <details className="text-xs text-muted-foreground">
                    <summary className="w-fit cursor-pointer text-primary">
                      {row.origin === "reflection" ? "查看依据" : "查看原话"}
                    </summary>
                    {row.evidence.map((quote, i) => (
                      <blockquote className="mt-2 border-l-2 pl-3 leading-relaxed" key={i}>
                        {quote}
                      </blockquote>
                    ))}
                  </details>
                ) : null}
              </div>
            ))}
          </CardContent>
        </Card>
      ) : null}
      <Card ref={savedRef}>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <CardTitle>
              已保存{" "}
              <span className="ml-1 text-sm font-normal text-muted-foreground">
                {snapshot.entries.length} / {snapshot.capacity}
              </span>
            </CardTitle>
            <Button
              size="sm"
              variant="outline"
              disabled={locked || snapshot.entries.length >= snapshot.capacity}
              onClick={() =>
                setDraft({
                  action: "add",
                  text: "",
                  id: "",
                  details: structured ? memoryDefaults : undefined
                })
              }
            >
              <Plus />
              添加记忆
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          {structured && snapshot.entries.length > 0 && (
            <div role="group" aria-label="记忆分类" className="flex flex-wrap gap-1">
              {(Object.keys(memoryGroups) as MemoryGroup[]).map((key) => (
                <Button
                  key={key}
                  variant={group === key ? "secondary" : "ghost"}
                  size="sm"
                  aria-pressed={group === key}
                  disabled={locked}
                  onClick={() => setGroup(key)}
                >
                  {memoryGroups[key]}{" "}
                  <span className="text-xs text-muted-foreground">
                    {snapshot.entries.filter((e) => matchesGroup(e, key)).length}
                  </span>
                </Button>
              ))}
            </div>
          )}
          {draft?.action === "add" ? editor : null}
          {snapshot.entries.length > 5 ? (
            <div className="relative">
              <Search aria-hidden="true" className="absolute left-3 top-2.5 size-4 text-muted-foreground" />
              <Input
                className="pl-9"
                aria-label="搜索记忆"
                placeholder="搜索已保存的记忆"
                value={filter}
                onChange={(event) => setFilter(event.target.value)}
                disabled={locked}
              />
            </div>
          ) : null}
          {!entries.length && !editing ? (
            <p className="rounded-lg border border-dashed p-5 text-center text-sm text-muted-foreground">
              {snapshot.entries.length
                ? "没有匹配的记忆。"
                : "还没有保存记忆。确认一条建议，或添加你想让角色记住的事。"}
            </p>
          ) : null}
          <div className="divide-y">
            {entries.map((row) => (
              <div className="py-3 first:pt-0 last:pb-0" key={row.id}>
                {draft?.id === row.id ? (
                  editor
                ) : (
                  <div className="flex items-center justify-between gap-4">
                    <div className="min-w-0">
                      {row.kind && (
                        <p className="mb-1 text-xs text-primary">
                          {row.pinned ? "已置顶 · " : ""}
                          {detailLabel(row, row.avoid_asking)}
                        </p>
                      )}
                      <p className="break-words text-sm leading-relaxed">{row.text}</p>
                      <p className="mt-1 text-xs text-muted-foreground">
                        {row.source_ids?.length
                          ? "归纳自 " + row.source_ids.length + " 条记忆"
                          : sourceLabels[row.source]}{" "}
                        · {dateFormat.format(new Date(row.updated_at))}
                        {row.topic && <span> · {row.topic}</span>}
                        {row.contacted_at && <span> · 已关心过</span>}
                      </p>
                      {!!row.previous?.length && (
                        <details className="mt-1 text-xs text-muted-foreground">
                          <summary className="w-fit cursor-pointer">曾经的情况</summary>
                          {row.previous.map((previous, index) => (
                            <p key={index} className="mt-1">
                              {previous.until} 之前 · {previous.text}
                            </p>
                          ))}
                        </details>
                      )}
                      {!!row.source_ids?.length && (
                        <details className="mt-1 text-xs text-muted-foreground">
                          <summary className="w-fit cursor-pointer">查看依据</summary>
                          {row.source_ids.map((id) => (
                            <p key={id} className="mt-1">
                              {snapshot.entries.find((e) => e.id === id)?.text}
                            </p>
                          ))}
                        </details>
                      )}
                      {row.kind === "event" &&
                        !row.avoid_asking &&
                        !row.contacted_at &&
                        (row.status === "planned" || row.status === "ongoing") && (
                          <label className="mt-2 flex items-center gap-2 text-xs text-muted-foreground">
                            <input
                              type="checkbox"
                              checked={!!row.follow_up}
                              disabled={locked}
                              onChange={(e) =>
                                void apply({ action: "follow_up", id: row.id, enabled: e.target.checked })
                              }
                            />
                            允许跟进一次{!snapshot.proactive_enabled ? "（主动关心已关）" : ""}
                          </label>
                        )}
                    </div>
                    <div className="flex shrink-0 gap-1">
                      {structured && (
                        <Button
                          title={row.pinned ? "取消置顶" : "置顶"}
                          aria-label={(row.pinned ? "取消置顶 " : "置顶 ") + row.text}
                          variant="ghost"
                          size="icon"
                          aria-pressed={!!row.pinned}
                          disabled={locked}
                          onClick={() => void apply({ action: "pin", id: row.id, enabled: !row.pinned })}
                        >
                          <Pin
                            className={row.pinned ? "fill-current text-primary" : "text-muted-foreground"}
                          />
                        </Button>
                      )}
                      <Button
                        title="编辑"
                        aria-label={"编辑记忆 " + row.text}
                        variant="ghost"
                        size="icon"
                        disabled={locked}
                        onClick={() =>
                          setDraft({
                            action: "edit",
                            id: row.id,
                            text: row.text,
                            details: structured ? detailsOf(row) : undefined,
                            avoid: row.avoid_asking
                          })
                        }
                      >
                        <Pencil />
                      </Button>
                      <Button
                        title="删除"
                        aria-label={"删除记忆 " + row.text}
                        variant="ghost"
                        size="icon"
                        className="text-muted-foreground hover:text-destructive"
                        disabled={locked}
                        onClick={() => {
                          setError("");
                          setRemove({ action: "delete", entry: row });
                        }}
                      >
                        <Trash2 />
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            ))}
          </div>
          {snapshot.entries.length ? (
            <div className="flex flex-wrap items-center justify-between gap-3 border-t pt-3">
              <span className="text-xs text-muted-foreground">
                编辑或删除会移除依赖该条的归纳和当前待确认建议。原对话不会被删除。
              </span>
              <Button size="sm" variant="outline" disabled={locked} onClick={() => exportConfirmed(snapshot)}>
                <Download />
                导出已保存记忆
              </Button>
              <Button
                size="sm"
                variant="ghost"
                className="text-destructive hover:text-destructive"
                disabled={locked}
                onClick={() => {
                  setError("");
                  setRemove({ action: "clear" });
                }}
              >
                清空记忆
              </Button>
            </div>
          ) : null}
        </CardContent>
      </Card>
      <ConfirmDialog
        open={!!remove}
        onOpenChange={(open) => {
          if (!open && !busy) {
            setRemove(null);
            setError("");
          }
        }}
        title={remove?.action === "clear" ? "清空这位角色的记忆？" : "删除这条记忆？"}
        description={
          remove?.action === "delete"
            ? "将删除「" + remove.entry.text + "」，此操作无法撤销。"
            : "将删除" +
              snapshot.card_name +
              "的全部 " +
              snapshot.entries.length +
              " 条记忆和待确认建议，不影响其他角色。此操作无法撤销。"
        }
        pending={busy}
        errorMessage={error}
        confirmLabel={remove?.action === "clear" ? "确认清空" : "确认删除"}
        variant="destructive"
        onConfirm={() =>
          remove
            ? apply(
                remove.action === "clear"
                  ? { action: "clear", confirmed: true }
                  : { action: "delete", id: remove.entry.id }
              )
            : undefined
        }
      />
    </>
  );
}
