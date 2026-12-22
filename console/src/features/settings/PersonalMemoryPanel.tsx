import { BookHeart, Check, Pencil, Plus, RefreshCw, Search, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  MemoryRequestError,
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

type Props = { active: boolean; baseUrl: string; onDirtyChange?(dirty: boolean): void };
type Draft = { action: "add" | "edit" | "confirm"; id: string; text: string };
type Removal = { action: "clear" } | { action: "delete"; entry: MemoryEntry };

const sourceLabels = { manual: "手动填写", confirmed: "已确认建议", explicit: "对话中指定" };
const dateFormat = new Intl.DateTimeFormat("zh-CN", { month: "short", day: "numeric", year: "numeric" });

export function PersonalMemoryPanel({ active, baseUrl, onDirtyChange }: Props) {
  const [snapshot, setSnapshot] = useState<MemorySnapshot | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [remove, setRemove] = useState<Removal | null>(null);
  const [filter, setFilter] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const ticket = useRef(0);
  const saving = useRef(false);
  const editing = !!draft;
  const locked = busy || editing || !!remove;
  const paused = useRef(false);
  paused.current = locked;
  const refresh = useCallback(async () => {
    if (saving.current) return;
    const id = ++ticket.current;
    try {
      const updated = await requestMemory(baseUrl);
      if (ticket.current === id) setSnapshot(updated);
    } catch (failure) {
      if (ticket.current === id) {
        setSnapshot(null);
        setError(memoryErrorMessage(failure));
      }
    }
  }, [baseUrl]);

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
    onDirtyChange?.(editing);
  }, [editing, onDirtyChange]);
  useEffect(() => {
    setFilter("");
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
      if (change.action === "add" || change.action === "confirm") setFilter("");
    } catch (failure) {
      setError(memoryErrorMessage(failure));
      if (failure instanceof MemoryRequestError && failure.status === 409) {
        setSnapshot(null);
        setRemove(null);
        setDraft(null);
        saving.current = false;
        await refresh();
      }
    } finally {
      saving.current = false;
      setBusy(false);
    }
  }

  function submitDraft() {
    if (!draft || !draft.text.trim()) return;
    const text = draft.text.trim();
    void apply(draft.action === "add" ? { action: "add", text } : { action: draft.action, id: draft.id, text });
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
  const entries = snapshot.entries.filter((item) =>
    item.text.toLowerCase().includes(filter.trim().toLowerCase())
  );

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
            每个角色单独保存到这台电脑。你可以说“记住我喜欢喝茶”直接保存，也可以在这里手动添加。请勿填写敏感信息。
          </CardDescription>
        </CardHeader>
        <CardContent className="divide-y">
          <SettingRow
            title="从对话中发现偏好"
            description="在本机提取建议，确认后才会保存。关闭或重启后台将丢弃待确认建议。"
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
        </CardContent>
      </Card>
      {snapshot.suggestions_enabled && snapshot.suggestions.length > 0 ? (
        <Card className="border-primary/25 bg-primary/[0.035]">
          <CardHeader>
            <CardTitle>待确认 · {snapshot.suggestions.length}</CardTitle>
            <CardDescription>先检查文字。只有你确认的内容才会加入长期记忆。</CardDescription>
          </CardHeader>
          <CardContent className="divide-y">
            {snapshot.suggestions.map((row) => (
              <div className="space-y-2 py-3 first:pt-0 last:pb-0" key={row.id}>
                {row.replaces ? (
                  <p className="break-words text-xs text-muted-foreground">确认后将替换「{row.replaces}」</p>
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
                        onClick={() => setDraft({ action: "confirm", id: row.id, text: row.text })}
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
              </div>
            ))}
          </CardContent>
        </Card>
      ) : null}
      <Card>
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
              onClick={() => setDraft({ action: "add", text: "", id: "" })}
            >
              <Plus />
              添加记忆
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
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
                      <p className="break-words text-sm leading-relaxed">{row.text}</p>
                      <p className="mt-1 text-xs text-muted-foreground">
                        {sourceLabels[row.source]} · {dateFormat.format(new Date(row.updated_at))}
                      </p>
                    </div>
                    <div className="flex shrink-0 gap-1">
                      <Button
                        title="编辑"
                        aria-label={"编辑记忆 " + row.text}
                        variant="ghost"
                        size="icon"
                        disabled={locked}
                        onClick={() => setDraft({ action: "edit", id: row.id, text: row.text })}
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
                删除后不再用于长期回忆，当前会话中的原话仍可能保留。
              </span>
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
