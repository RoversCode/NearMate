import { useEffect, useState } from "react";
import { BellOff } from "lucide-react";
import type {
  TimedReminder,
  TimedReminderSnapshot
} from "../../api/contracts/timedReminders";
import { MAX_TIMED_REMINDER_CONTENT_LENGTH } from "../../api/contracts/timedReminders";
import type { TimedReminderUpdate } from "../../api/services/timedReminders";
import { EmptyState } from "../../components/layout/EmptyState";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "../../components/ui/card";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { InlineBanner } from "../../components/ui/InlineBanner";
import { Input } from "../../components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow
} from "../../components/ui/table";
import {
  formatTimedReminderCountdown,
  formatTimedReminderRingingProgress,
  formatTimedReminderState,
  formatTimedReminderTime,
  toDateTimeLocal
} from "./timedReminderPresentation";

type TimedReminderListProps = {
  snapshot: TimedReminderSnapshot;
  requestingIds: ReadonlySet<string>;
  now: Date;
  getCurrentTime?: () => Date;
  onUpdate(reminderId: string, update: TimedReminderUpdate): Promise<boolean>;
  onCancel(reminderId: string): void;
  onDismiss(runtimeId: string, reminderIds: readonly string[]): void;
};

type ReminderSectionMode = "ringing" | "scheduled" | "recent";

/**
 * 展示当前运行期的活跃提醒和最近终态记录。
 *
 * Args:
 *   props: Reminder 权威快照、页面共享时钟、请求占位和管理动作。
 *
 * Returns:
 *   按需展示的响铃、等待和历史提醒表格，自动隐藏空分区与无用列。
 */
export function TimedReminderList(props: TimedReminderListProps): JSX.Element {
  const [editingReminderId, setEditingReminderId] = useState<string | null>(null);
  const [editInterruptedNotice, setEditInterruptedNotice] = useState<string | null>(null);
  const [pendingCancel, setPendingCancel] = useState<TimedReminder | null>(null);

  const scheduled = props.snapshot.active.filter(reminder => reminder.state === "scheduled");
  const ringing = props.snapshot.active.filter(reminder => reminder.state === "ringing");
  const ringingIds = ringing.map(reminder => reminder.reminder_id);
  const dismissing = ringingIds.some(reminderId => props.requestingIds.has(reminderId));

  useEffect(() => {
    if (editingReminderId === null) {
      return;
    }
    const stillScheduled = scheduled.some(item => item.reminder_id === editingReminderId);
    if (stillScheduled) {
      return;
    }
    const movedToRinging = ringing.some(item => item.reminder_id === editingReminderId);
    setEditingReminderId(null);
    if (movedToRinging) {
      setEditInterruptedNotice("你正在编辑的提醒已到点开始提醒，已自动退出编辑。");
    }
  }, [editingReminderId, ringing, scheduled]);

  useEffect(() => {
    // 取消确认弹窗打开期间，若提醒已到点迁入响铃或已终态，立即关闭弹窗避免挡住「全部知道了」或误发 DELETE 409。
    if (pendingCancel === null) {
      return;
    }
    const liveTarget = scheduled.find(item => item.reminder_id === pendingCancel.reminder_id);
    if (liveTarget !== undefined && liveTarget.can_cancel) {
      return;
    }
    const movedToRinging = ringing.some(item => item.reminder_id === pendingCancel.reminder_id);
    setPendingCancel(null);
    if (movedToRinging) {
      setEditInterruptedNotice("你准备取消的提醒已到点开始提醒，请点击「全部知道了」关闭。");
    }
  }, [pendingCancel, ringing, scheduled]);

  if (props.snapshot.active.length === 0 && props.snapshot.recent.length === 0) {
    return <EmptyState>本次运行还没有定时提醒。</EmptyState>;
  }

  return (
    <div className="space-y-5">
      {editInterruptedNotice !== null ? (
        <InlineBanner
          message={editInterruptedNotice}
          onDismiss={() => setEditInterruptedNotice(null)}
          tone="info"
        />
      ) : null}
      {ringing.length > 0 ? (
        <ReminderTable
          editingReminderId={editingReminderId}
          headerAction={
            <Button
              disabled={dismissing}
              onClick={() => props.onDismiss(props.snapshot.runtime_id, ringingIds)}
              size="sm"
              type="button"
            >
              <BellOff aria-hidden="true" className="mr-2 size-4" />
              {dismissing ? "处理中" : "全部知道了"}
            </Button>
          }
          mode="ringing"
          now={props.now}
          onRequestCancel={setPendingCancel}
          onStartEditing={setEditingReminderId}
          onStopEditing={() => setEditingReminderId(null)}
          onUpdate={props.onUpdate}
          reminders={ringing}
          requestingIds={props.requestingIds}
          title="正在提醒"
        />
      ) : null}
      {scheduled.length > 0 ? (
        <ReminderTable
          editingReminderId={editingReminderId}
          getCurrentTime={props.getCurrentTime}
          mode="scheduled"
          now={props.now}
          onRequestCancel={setPendingCancel}
          onStartEditing={(reminderId) => {
            setEditInterruptedNotice(null);
            setEditingReminderId(reminderId);
          }}
          onStopEditing={() => setEditingReminderId(null)}
          onUpdate={props.onUpdate}
          reminders={scheduled}
          requestingIds={props.requestingIds}
          title="即将提醒"
        />
      ) : null}
      {props.snapshot.recent.length > 0 ? (
        <ReminderTable
          editingReminderId={editingReminderId}
          mode="recent"
          now={props.now}
          onRequestCancel={setPendingCancel}
          onStartEditing={setEditingReminderId}
          onStopEditing={() => setEditingReminderId(null)}
          onUpdate={props.onUpdate}
          reminders={props.snapshot.recent}
          requestingIds={props.requestingIds}
          title="最近提醒"
        />
      ) : null}
      <ConfirmDialog
        cancelLabel="保留提醒"
        confirmLabel="确认取消提醒"
        description={
          pendingCancel !== null
            ? `确定取消「${pendingCancel.content}」吗？取消后到点将不再提醒；如需重新设置，需要在聊天中再次告诉角色。`
            : ""
        }
        onConfirm={() => {
          if (pendingCancel !== null) {
            props.onCancel(pendingCancel.reminder_id);
          }
          setPendingCancel(null);
        }}
        onOpenChange={(open) => {
          if (!open) {
            setPendingCancel(null);
          }
        }}
        open={pendingCancel !== null}
        pending={pendingCancel !== null && props.requestingIds.has(pendingCancel.reminder_id)}
        title="取消这条定时提醒"
        variant="destructive"
      />
    </div>
  );
}

type ReminderTableProps = {
  reminders: TimedReminder[];
  mode: ReminderSectionMode;
  title: string;
  headerAction?: JSX.Element | null;
  editingReminderId: string | null;
  requestingIds: ReadonlySet<string>;
  now: Date;
  getCurrentTime?: () => Date;
  onStartEditing(reminderId: string): void;
  onStopEditing(): void;
  onUpdate(reminderId: string, update: TimedReminderUpdate): Promise<boolean>;
  onRequestCancel(reminder: TimedReminder): void;
};

/** 渲染同一生命周期分区的提醒表格，按分区隐藏无关列。 */
function ReminderTable({
  reminders,
  mode,
  title,
  headerAction,
  editingReminderId,
  requestingIds,
  now,
  getCurrentTime,
  onStartEditing,
  onStopEditing,
  onUpdate,
  onRequestCancel
}: ReminderTableProps): JSX.Element {
  return (
    <Card>
      <CardHeader className="flex-row items-center justify-between gap-3 space-y-0 pb-3">
        <CardTitle className="text-base">{title}</CardTitle>
        {headerAction}
      </CardHeader>
      <CardContent>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>提醒内容</TableHead>
              <TableHead>触发时间</TableHead>
              {mode === "scheduled" ? <TableHead>倒计时</TableHead> : null}
              {mode === "ringing" ? <TableHead>重响进度</TableHead> : null}
              <TableHead>状态</TableHead>
              {mode === "scheduled" ? <TableHead className="text-right">操作</TableHead> : null}
            </TableRow>
          </TableHeader>
          <TableBody>
            {reminders.map(reminder => (
              <TimedReminderRow
                editing={editingReminderId === reminder.reminder_id}
                getCurrentTime={getCurrentTime}
                key={reminder.reminder_id}
                mode={mode}
                now={now}
                onRequestCancel={onRequestCancel}
                onStartEditing={() => onStartEditing(reminder.reminder_id)}
                onStopEditing={onStopEditing}
                onUpdate={onUpdate}
                reminder={reminder}
                requesting={requestingIds.has(reminder.reminder_id)}
              />
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  );
}

type TimedReminderRowProps = {
  reminder: TimedReminder;
  mode: ReminderSectionMode;
  editing: boolean;
  requesting: boolean;
  now: Date;
  getCurrentTime?: () => Date;
  onStartEditing(): void;
  onStopEditing(): void;
  onUpdate(reminderId: string, update: TimedReminderUpdate): Promise<boolean>;
  onRequestCancel(reminder: TimedReminder): void;
};

/** 渲染一条提醒，并在本行内完成支持键盘 Enter/Esc 的修改。 */
function TimedReminderRow(props: TimedReminderRowProps): JSX.Element {
  const [content, setContent] = useState(props.reminder.content);
  const [triggerAt, setTriggerAt] = useState(() => toDateTimeLocal(props.reminder.trigger_at));
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    if (props.editing) {
      return;
    }
    setContent(props.reminder.content);
    setTriggerAt(toDateTimeLocal(props.reminder.trigger_at));
    setLocalError(null);
  }, [props.editing, props.reminder.content, props.reminder.trigger_at]);

  /** 校验本行草稿，只提交相对权威快照实际变化的字段。 */
  async function submitUpdate(): Promise<void> {
    const normalizedContent = content.trim();
    if (!normalizedContent) {
      setLocalError("请填写提醒内容。");
      return;
    }
    if (Array.from(normalizedContent).length > MAX_TIMED_REMINDER_CONTENT_LENGTH) {
      setLocalError("提醒内容不能超过五百个字符。");
      return;
    }
    const update: TimedReminderUpdate = {};
    if (normalizedContent !== props.reminder.content) {
      update.content = normalizedContent;
    }
    const parsedTriggerAt = new Date(triggerAt);
    if (!Number.isFinite(parsedTriggerAt.getTime())) {
      setLocalError("请填写有效时间。");
      return;
    }
    // 浏览器 datetime-local 在 :00 秒时会省略尾部 :00；按秒级时间戳比对可避免未改时间却误带入 PATCH。
    const baselineSecond = Math.floor(Date.parse(props.reminder.trigger_at) / 1000);
    const candidateSecond = Math.floor(parsedTriggerAt.getTime() / 1000);
    if (candidateSecond !== baselineSecond) {
      const currentTimestampMs = (props.getCurrentTime ?? (() => props.now))().getTime();
      if (parsedTriggerAt.getTime() <= currentTimestampMs) {
        setLocalError("提醒时间必须晚于当前时间。");
        return;
      }
      update.triggerAt = parsedTriggerAt.toISOString();
    }
    if (Object.keys(update).length === 0) {
      props.onStopEditing();
      return;
    }
    setLocalError(null);
    const updated = await props.onUpdate(props.reminder.reminder_id, update);
    if (updated) {
      props.onStopEditing();
    }
  }

  if (props.editing) {
    return (
      <TableRow data-state={props.reminder.state}>
        <TableCell colSpan={5}>
          <form
            onKeyDown={(event) => {
              if (event.key === "Escape" && !props.requesting) {
                event.preventDefault();
                props.onStopEditing();
              }
            }}
            onSubmit={(event) => {
              event.preventDefault();
              void submitUpdate();
            }}
          >
            <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_15rem_auto] lg:items-end">
              <label className="grid gap-1.5 text-xs font-medium text-muted-foreground">
                提醒内容
                <Input
                  disabled={props.requesting}
                  onChange={event => setContent(event.currentTarget.value)}
                  value={content}
                />
              </label>
              <label className="grid gap-1.5 text-xs font-medium text-muted-foreground">
                提醒时间
                <Input
                  disabled={props.requesting}
                  onChange={event => setTriggerAt(event.currentTarget.value)}
                  step={1}
                  type="datetime-local"
                  value={triggerAt}
                />
              </label>
              <div className="flex gap-2">
                <Button disabled={props.requesting} size="sm" type="submit">
                  {props.requesting ? "保存中" : "保存"}
                </Button>
                <Button
                  disabled={props.requesting}
                  onClick={props.onStopEditing}
                  size="sm"
                  type="button"
                  variant="outline"
                >
                  放弃
                </Button>
              </div>
            </div>
            {localError ? <p className="mt-2 text-xs text-destructive" role="alert">{localError}</p> : null}
          </form>
        </TableCell>
      </TableRow>
    );
  }

  return (
    <TableRow data-state={props.reminder.state}>
      <TableCell className="max-w-xl">
        <span className="block truncate font-medium" title={props.reminder.content}>
          {props.reminder.content}
        </span>
      </TableCell>
      <TableCell className="whitespace-nowrap text-muted-foreground">
        {formatTimedReminderTime(props.reminder.trigger_at)}
      </TableCell>
      {props.mode === "scheduled" ? (
        <TableCell className="whitespace-nowrap tabular-nums text-muted-foreground">
          {formatTimedReminderCountdown(props.reminder.trigger_at, props.now)}
        </TableCell>
      ) : null}
      {props.mode === "ringing" ? (
        <TableCell className="whitespace-nowrap tabular-nums text-warning">
          {formatTimedReminderRingingProgress(
            props.reminder.ring_count,
            props.reminder.next_ring_at,
            props.now
          )}
        </TableCell>
      ) : null}
      <TableCell>
        <Badge variant={props.reminder.state === "ringing" ? "warning" : "outline"}>
          {formatTimedReminderState(props.reminder.state, props.reminder.finish_reason)}
        </Badge>
      </TableCell>
      {props.mode === "scheduled" ? (
        <TableCell>
          <div className="flex justify-end gap-3">
            {props.reminder.can_modify ? (
              <Button
                disabled={props.requesting}
                onClick={props.onStartEditing}
                size="sm"
                type="button"
                variant="outline"
              >
                修改
              </Button>
            ) : null}
            {props.reminder.can_cancel ? (
              <Button
                className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                disabled={props.requesting}
                onClick={() => props.onRequestCancel(props.reminder)}
                size="sm"
                type="button"
                variant="ghost"
              >
                {props.requesting ? "处理中" : "取消"}
              </Button>
            ) : null}
          </div>
        </TableCell>
      ) : null}
    </TableRow>
  );
}
