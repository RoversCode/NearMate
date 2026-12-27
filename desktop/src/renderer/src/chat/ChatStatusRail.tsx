import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import {
  Bell,
  BellOff,
  BellRing,
  CheckCircle2,
  ChevronRight,
  CircleAlert,
  CircleHelp,
  CircleX,
  Clock3,
  ListChecks,
  LoaderCircle,
  Pencil,
  TextSearch,
  Sparkles,
  WalletCards,
  X
} from "lucide-react";
import {
  MAX_TIMED_REMINDER_CONTENT_LENGTH,
  type ActivityCompact,
  type TimedReminderCompact
} from "../types/backendEvents";
import type { TimedReminderUpdate } from "../lib/timedReminderClient";
import type { ChatRuntime, ChatVoiceState } from "./useChatRuntime";
import { ChatVoiceOrb } from "./ChatVoiceOrb";
import type { CompanionStatusPresentation } from "../companion/companionStatus";
import type { LlmAccountStatusSnapshot, LlmAccountProvider } from "./llmAccountStatus";
import { useInlineConfirm } from "./useInlineConfirm";

type Workspace = ChatRuntime["workspace"];

export type PendingActivityInteraction = {
  requestId: string;
  kind: "permission" | "question";
};

/** 窗口收窄或详情收起时，紧急事项仍在对话中显示，操作复用同一快照。 */
export function ChatNotices({ workspace }: { workspace: Workspace }) {
  return (
    <>
      <RingingNotices workspace={workspace} />
      <RestartNotice workspace={workspace} />
    </>
  );
}

function RestartNotice({ workspace }: { workspace: Workspace }) {
  if (!workspace.runtimeRestartMessage) return null;
  return (
    <div className="chat-status-notice" role="status">
      <CircleAlert size={14} aria-hidden="true" />
      <span>{workspace.runtimeRestartMessage}</span>
      {workspace.dismissRuntimeRestartMessage ? (
        <button
          type="button"
          className="chat-status-dismiss"
          aria-label="关闭重启提示"
          title="关闭"
          onClick={workspace.dismissRuntimeRestartMessage}
        >
          <X size={14} aria-hidden="true" />
        </button>
      ) : null}
    </div>
  );
}

function RingingNotices({ workspace }: { workspace: Workspace }) {
  const ringing = workspace.reminderSnapshot.active.filter(item => item.state === "ringing");
  if (!ringing.length) return null;
  return (
    <RingingReminderGroup
      reminders={ringing}
      runtimeId={workspace.reminderSnapshot.runtime_id}
      requestingIds={workspace.requestingReminderIds}
      onDismiss={ids => void workspace.requestDismissReminders(workspace.reminderSnapshot.runtime_id, ids)}
    />
  );
}

/** 收起时暂停倒计时，保留进行中的编辑和分组展开状态。 */
export function ChatStatusRail(props: {
  hidden?: boolean;
  micUnavailable?: boolean;
  onOpenSettings?(): void;
  companionName: string;
  voiceState: ChatVoiceState;
  companionStatus?: CompanionStatusPresentation;
  workspace: Workspace;
  llmAccountStatus?: LlmAccountStatusSnapshot;
  pendingInteractionsByActivityId?: ReadonlyMap<string, PendingActivityInteraction>;
  onFocusInteraction?(requestId: string): void;
}) {
  const llmAccountStatus = props.llmAccountStatus ?? props.workspace.llmAccountStatus;
  // 厂商错误会随 HTTP 200 返回，重试入口必须同时检查账户状态和传输错误。
  const hasLlmAccountError = Boolean(props.workspace.llmAccountStatusError)
    || llmAccountStatus?.providers.some(provider => provider.status === "error");
  const now = useCurrentTime(
    !props.hidden && (props.workspace.activitySnapshot.active.length > 0
      || props.workspace.reminderSnapshot.active.length > 0)
  );
  const ringing = props.workspace.reminderSnapshot.active.filter(item => item.state === "ringing");
  const scheduled = props.workspace.reminderSnapshot.active.filter(item => item.state === "scheduled");
  const hasActivity = props.workspace.activitySnapshot.active.length > 0 || scheduled.length > 0 || ringing.length > 0;

  return (
    <aside id="chat-details" className="chat-status-rail" aria-label="当前状态" hidden={props.hidden} data-active={hasActivity}>
      {!props.hidden && (
        <>
          <ChatVoiceOrb
            state={props.voiceState}
            companionName={props.companionName}
            companionStatus={props.companionStatus}
            micUnavailable={props.micUnavailable}
            onOpenSettings={props.onOpenSettings}
          />
          <ChatNotices workspace={props.workspace} />
        </>
      )}
      <div className="chat-status-scroll">
        <StatusGroup
          icon={ringing.length > 0 ? <BellRing size={15} aria-hidden="true" /> : <Bell size={15} aria-hidden="true" />}
          title="提醒"
          count={props.workspace.reminderSnapshot.active.length}
          attentionTokens={[
            ...props.workspace.reminderSnapshot.active.map(item => `active:${item.reminder_id}`),
            ...ringing.map(item => `ringing:${item.reminder_id}`),
            ...(props.workspace.errors.reminder ? [`error:${props.workspace.errors.reminder}`] : [])
          ]}
        >
          {props.workspace.errors.reminder ? (
            <GroupErrorBanner
              message={props.workspace.errors.reminder}
              onDismiss={props.workspace.clearWorkspaceError
                ? () => props.workspace.clearWorkspaceError?.("reminder")
                : undefined}
            />
          ) : null}
          {scheduled.length === 0 && ringing.length === 0 ? (
            <StatusEmpty message="当前没有待处理提醒" />
          ) : null}
          {scheduled.map(reminder => (
            <ReminderCard
              key={reminder.reminder_id}
              reminder={reminder}
              now={now}
              requesting={props.workspace.requestingReminderIds.has(reminder.reminder_id)}
              onUpdate={update => props.workspace.requestUpdateReminder(reminder.reminder_id, update)}
              onCancel={() => void props.workspace.requestCancelReminder(reminder.reminder_id)}
            />
          ))}
        </StatusGroup>
        <StatusGroup
          icon={<ListChecks size={15} aria-hidden="true" />}
          title="进行中的任务"
          count={props.workspace.activitySnapshot.active.length}
          attentionTokens={[
            ...props.workspace.activitySnapshot.active.map(item => `active:${item.activity_id}`),
            ...props.workspace.activitySnapshot.active
              .filter(item => item.status === "waiting_user")
              .map(item => `waiting:${item.activity_id}`),
            ...(props.workspace.errors.activity ? [`error:${props.workspace.errors.activity}`] : [])
          ]}
        >
          {props.workspace.errors.activity ? (
            <GroupErrorBanner
              message={props.workspace.errors.activity}
              onDismiss={props.workspace.clearWorkspaceError
                ? () => props.workspace.clearWorkspaceError?.("activity")
                : undefined}
            />
          ) : null}
          {props.workspace.activitySnapshot.active.length === 0 ? (
            <StatusEmpty message="当前没有活动任务" />
          ) : props.workspace.activitySnapshot.active.map(activity => (
            <ActivityCard
              key={activity.activity_id}
              activity={activity}
              now={now}
              requesting={props.workspace.requestingActivityIds.has(activity.activity_id)}
              pendingInteraction={props.pendingInteractionsByActivityId?.get(activity.activity_id)}
              onFocusInteraction={props.onFocusInteraction}
              onCancel={() => void props.workspace.requestCancelActivity(activity.activity_id)}
              onDetail={() => props.workspace.openActivityDetail(activity.activity_id)}
            />
          ))}
        </StatusGroup>
        <StatusGroup
          icon={<WalletCards size={15} aria-hidden="true" />}
          title="模型账户余额"
          count={llmAccountStatus?.providers.length ?? null}
          attentionTokens={hasLlmAccountError ? ["llm-error"] : []}
        >
          {props.workspace.llmAccountStatusError ? (
            <div role="status">
              <StatusEmpty message={props.workspace.llmAccountStatusError} />
            </div>
          ) : !llmAccountStatus ? (
            <StatusEmpty message="正在读取余额…" />
          ) : llmAccountStatus.providers.length === 0 ? (
            <StatusEmpty message="暂无已配置的模型账户" />
          ) : (
            <div className="chat-llm-account-list">
              {llmAccountStatus.providers.map(provider => (
                <LlmAccountCard key={provider.provider_id} provider={provider} />
              ))}
            </div>
          )}
          {hasLlmAccountError && props.workspace.refreshLlmAccountStatus ? (
            <div className="chat-status-card-actions">
              <button type="button" onClick={() => void props.workspace.refreshLlmAccountStatus?.()}>
                重新读取余额
              </button>
            </div>
          ) : null}
        </StatusGroup>
        <StatusGroup
          icon={<Sparkles size={15} aria-hidden="true" />}
          title="已启用技能"
          count={props.workspace.enabledSkills.length}
        >
          {props.workspace.enabledSkills.length === 0 ? (
            <StatusEmpty message="暂无已启用技能" />
          ) : (
            <ul className="chat-skill-list">
              {props.workspace.enabledSkills.map(skill => (
                <li key={skill.id} data-ready={skill.ready && skill.usable}>
                  <span>{skill.name}</span>
                  {!skill.usable ? <small>当前不可用</small> : null}
                </li>
              ))}
            </ul>
          )}
        </StatusGroup>
      </div>
    </aside>
  );
}

function GroupErrorBanner(props: { message: string; onDismiss?(): void }) {
  return (
    <div className="chat-status-error" role="status">
      <span>{props.message}</span>
      {props.onDismiss ? (
        <button
          type="button"
          className="chat-status-dismiss"
          aria-label="关闭错误提示"
          title="关闭"
          onClick={props.onDismiss}
        >
          <X size={12} aria-hidden="true" />
        </button>
      ) : null}
    </div>
  );
}

function LlmAccountCard(props: { provider: LlmAccountProvider }) {
  const { provider } = props;
  const balanceText = provider.status === "available"
    ? `余额 ${provider.balance ?? "—"}${provider.currency ? ` ${provider.currency}` : ""}`
    : provider.message ?? accountStatusLabel(provider.status);
  return (
    <article className="chat-status-card chat-llm-account-card" data-status={provider.status}>
      <div className="chat-status-card-main">
        <div className="chat-status-card-copy">
          <strong>{provider.display_name}</strong>
          <span>{provider.active ? "当前对话" : "已配置"}</span>
        </div>
      </div>
      <small className="chat-status-card-time">{balanceText}</small>
    </article>
  );
}

function accountStatusLabel(status: LlmAccountProvider["status"]): string {
  return {
    available: "余额已读取",
    not_configured: "尚未配置 API Key",
    unsupported: "暂不支持余额查询",
    error: "暂时无法读取余额"
  }[status];
}

function StatusGroup(props: {
  icon: ReactNode;
  title: string;
  count: number | null;
  attentionTokens?: readonly string[];
  children: ReactNode;
}) {
  const [expanded, setExpanded] = useState(true);
  const previousTokensRef = useRef<Set<string>>(new Set(props.attentionTokens ?? []));

  useEffect(() => {
    const currentTokens = props.attentionTokens ?? [];
    // 用户曾手动折叠某分组，但一旦出现新增任务/提醒、提醒转响铃、任务转等待用户或组内报错，自动展开确保不漏看关键操作。
    const hasNewAttentionToken = currentTokens.some(token => !previousTokensRef.current.has(token));
    if (hasNewAttentionToken) {
      setExpanded(true);
    }
    previousTokensRef.current = new Set(currentTokens);
  }, [props.attentionTokens]);

  return (
    <section className="chat-status-group" data-count={props.count} data-expanded={expanded ? "true" : "false"}>
      <button
        type="button"
        className="chat-status-group-heading"
        aria-expanded={expanded}
        onClick={() => setExpanded(current => !current)}
      >
        <h2>{props.icon}<span>{props.title}</span><span className="chat-status-group-count">{props.count ?? "—"}</span></h2>
        <ChevronRight className="chat-status-group-chevron" size={17} aria-hidden="true" />
      </button>
      {expanded ? <div className="chat-status-group-body">{props.children}</div> : null}
    </section>
  );
}

function StatusEmpty(props: { message: string }) {
  return (
    <div className="chat-status-empty" data-empty="true">
      <strong>{props.message}</strong>
    </div>
  );
}

function ActivityCard(props: {
  activity: ActivityCompact;
  now: number;
  requesting: boolean;
  pendingInteraction?: PendingActivityInteraction;
  onFocusInteraction?(requestId: string): void;
  onCancel(): void;
  onDetail(): void;
}) {
  const { activity, pendingInteraction } = props;
  const cancelConfirm = useInlineConfirm();
  const isActive = activity.finished_at === null;
  const canCancel = isActive && activity.can_cancel && !props.requesting;
  const isCancelArmed = cancelConfirm.isArmed();
  const activeStatusText = activity.status === "waiting_user"
    ? (pendingInteraction?.kind === "permission"
      ? "等你授权"
      : pendingInteraction?.kind === "question"
        ? "等你补充"
        : "等待你处理")
    : statusLabel(activity.status);
  const durationText = isActive ? formatSafeDuration(activity.started_at, props.now) : null;
  const timeOrStatusLine = isActive
    ? [activeStatusText, durationText].filter(Boolean).join(" · ")
    : statusLabel(activity.status);
  const cancelDisabledTitle = props.requesting
    ? "正在提交取消请求"
    : !activity.can_cancel
      ? (activity.status === "cancelling" ? "任务正在取消中" : "任务当前阶段不可取消")
      : undefined;

  const StatusIcon = activity.status === "waiting_user"
    ? CircleHelp
    : activity.status === "cancelling" || activity.status === "failed" || activity.status === "cancelled"
      ? CircleX
      : isActive
        ? LoaderCircle
        : CheckCircle2;

  return (
    <article className="chat-status-card chat-activity-card" data-status={activity.status}>
      <div className="chat-status-card-main">
        <span className="chat-status-card-icon" data-status={activity.status} aria-hidden="true">
          <StatusIcon
            size={19}
            strokeWidth={1.8}
            className={isActive && activity.status === "running" ? "chat-spin" : undefined}
          />
        </span>
        <strong title={activity.goal_summary}>{activity.goal_summary || activity.type_label}</strong>
      </div>
      <div className="chat-status-meta">
        <span>{[activity.type_label, activity.stage_label].filter(Boolean).join(" · ")}</span>
        <small className="chat-status-card-time">{timeOrStatusLine}</small>
      </div>
      <div className="chat-status-card-actions">
        {activity.status === "waiting_user" && pendingInteraction && props.onFocusInteraction ? (
          <button
            type="button"
            className="chat-status-action-primary"
            onClick={() => props.onFocusInteraction?.(pendingInteraction.requestId)}
          >
            去处理
          </button>
        ) : null}
        <button type="button" aria-label="详情" title="查看任务详情" onClick={props.onDetail}>
          <TextSearch size={15} aria-hidden="true" />
        </button>
        {isActive ? (
          <button
            type="button"
            className={isCancelArmed ? "chat-status-action-danger-confirm" : "chat-status-action-danger"}
            disabled={!canCancel}
            aria-label={props.requesting || isCancelArmed ? undefined : "取消"}
            title={cancelDisabledTitle ?? "取消任务"}
            onClick={() => {
              if (!isCancelArmed) {
                cancelConfirm.arm();
                return;
              }
              cancelConfirm.reset();
              props.onCancel();
            }}
          >
            {props.requesting ? "取消中" : isCancelArmed ? "确认取消？" : <X size={15} aria-hidden="true" />}
          </button>
        ) : null}
      </div>
    </article>
  );
}

function RingingReminderGroup(props: {
  reminders: TimedReminderCompact[];
  runtimeId: string;
  requestingIds: ReadonlySet<string>;
  onDismiss(ids: string[]): void;
}) {
  const ids = props.reminders.map(item => item.reminder_id);
  const requesting = ids.some(id => props.requestingIds.has(id));
  return (
    <section className="chat-ringing-reminders" aria-label="提醒响铃" aria-live="polite" data-status="ringing">
      <BellRing size={16} aria-hidden="true" />
      <div className="chat-ringing-list">
        {props.reminders.map(reminder => <strong key={reminder.reminder_id}>{reminder.content}</strong>)}
      </div>
      <button
        type="button"
        disabled={requesting || !props.runtimeId}
        onClick={() => props.onDismiss(ids)}
      >
        <BellOff size={13} aria-hidden="true" /> {requesting ? "处理中" : "知道了"}
      </button>
    </section>
  );
}

function ReminderCard(props: {
  reminder: TimedReminderCompact;
  now: number;
  requesting: boolean;
  onUpdate(update: TimedReminderUpdate): Promise<void>;
  onCancel(): void;
}) {
  const [editing, setEditing] = useState(false);
  const [content, setContent] = useState(props.reminder.content);
  const [triggerAt, setTriggerAt] = useState(() => toDateTimeLocal(props.reminder.trigger_at));
  const [error, setError] = useState<string | null>(null);
  const cancelConfirm = useInlineConfirm();

  useEffect(() => {
    if (!editing) {
      setContent(props.reminder.content);
      setTriggerAt(toDateTimeLocal(props.reminder.trigger_at));
    }
  }, [editing, props.reminder.content, props.reminder.trigger_at]);

  async function save(): Promise<void> {
    const nextContent = content.trim();
    if (!nextContent) {
      setError("请填写提醒内容。");
      return;
    }
    if (Array.from(nextContent).length > MAX_TIMED_REMINDER_CONTENT_LENGTH) {
      setError("提醒内容不能超过五百个字符");
      return;
    }
    const update: TimedReminderUpdate = {};
    if (nextContent !== props.reminder.content) update.content = nextContent;
    if (triggerAt !== toDateTimeLocal(props.reminder.trigger_at)) {
      const nextDate = new Date(triggerAt);
      if (!Number.isFinite(nextDate.getTime())) {
        setError("请填写有效时间。");
        return;
      }
      update.triggerAt = nextDate.toISOString();
    }
    if (Object.keys(update).length === 0) {
      setEditing(false);
      return;
    }
    setError(null);
    try {
      await props.onUpdate(update);
      setEditing(false);
    } catch {
      // 权威错误由右栏统一展示，保留编辑态方便修正。
    }
  }

  function handleEditKeyDown(event: KeyboardEvent<HTMLInputElement>): void {
    if (event.nativeEvent.isComposing || event.keyCode === 229) {
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      setEditing(false);
      setError(null);
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      void save();
    }
  }

  if (editing) {
    return (
      <article className="chat-status-card chat-reminder-card" data-status="scheduled">
        <label>
          内容
          <input
            value={content}
            disabled={props.requesting}
            onChange={event => setContent(event.currentTarget.value)}
            onKeyDown={handleEditKeyDown}
          />
        </label>
        <label>
          时间
          <input
            type="datetime-local"
            step={1}
            value={triggerAt}
            disabled={props.requesting}
            onChange={event => setTriggerAt(event.currentTarget.value)}
            onKeyDown={handleEditKeyDown}
          />
        </label>
        {error ? <small className="chat-status-inline-error">{error}</small> : null}
        <div className="chat-status-card-actions">
          <button type="button" disabled={props.requesting} onClick={() => void save()}>{props.requesting ? "保存中" : "保存"}</button>
          <button type="button" disabled={props.requesting} onClick={() => setEditing(false)}>放弃</button>
        </div>
      </article>
    );
  }

  const isCancelArmed = cancelConfirm.isArmed();
  const triggerTimestamp = Date.parse(props.reminder.trigger_at);
  const countdownText = Number.isFinite(triggerTimestamp)
    ? `还有 ${formatCountdown(Math.max(0, triggerTimestamp - props.now))}`
    : null;
  return (
    <article className="chat-status-card chat-reminder-card" data-status={props.reminder.state}>
      <div className="chat-status-card-main">
        <span className="chat-status-card-icon" aria-hidden="true"><Clock3 size={18} strokeWidth={1.8} /></span>
        <strong title={props.reminder.content}>{props.reminder.content}</strong>
      </div>
      <div className="chat-status-meta">
        <time dateTime={props.reminder.trigger_at}>{formatReminderTime(props.reminder.trigger_at)}</time>
        {countdownText ? <small className="chat-status-card-time">{countdownText}</small> : null}
      </div>
      <div className="chat-status-card-actions">
        {props.reminder.can_modify ? (
          <button
            type="button"
            disabled={props.requesting}
            onClick={() => {
              cancelConfirm.reset();
              setEditing(true);
            }}
            aria-label="修改"
            title="修改提醒"
          >
            <Pencil size={14} aria-hidden="true" />
          </button>
        ) : null}
        {props.reminder.can_cancel ? (
          <button
            type="button"
            className={isCancelArmed ? "chat-status-action-danger-confirm" : "chat-status-action-danger"}
            aria-label={props.requesting || isCancelArmed ? undefined : "取消"}
            title="取消提醒"
            disabled={props.requesting}
            onClick={() => {
              if (!isCancelArmed) {
                cancelConfirm.arm();
                return;
              }
              cancelConfirm.reset();
              props.onCancel();
            }}
          >
            {props.requesting ? "处理中" : isCancelArmed ? "确认取消？" : <X size={15} aria-hidden="true" />}
          </button>
        ) : null}
      </div>
    </article>
  );
}

function useCurrentTime(enabled: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!enabled) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [enabled]);
  return now;
}

function statusLabel(status: ActivityCompact["status"]): string {
  return {
    running: "执行中",
    waiting_user: "等待你处理",
    cancelling: "取消中",
    completed: "已完成",
    failed: "执行失败",
    cancelled: "已取消",
    interrupted: "已中断"
  }[status];
}

function formatSafeDuration(startedAt: string | null, now: number): string | null {
  if (!startedAt) {
    return null;
  }
  const parsed = Date.parse(startedAt);
  if (!Number.isFinite(parsed)) {
    return null;
  }
  return formatDuration(Math.max(0, now - parsed));
}

function formatDuration(value: number): string {
  const seconds = Math.floor(value / 1000);
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

function formatReminderTime(value: string): string {
  const parsed = Date.parse(value);
  if (!Number.isFinite(parsed)) {
    return "时间待定";
  }
  return new Intl.DateTimeFormat("zh-CN", {
    month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false
  }).format(new Date(parsed));
}

function formatCountdown(value: number): string {
  const seconds = Math.ceil(value / 1000);
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

function toDateTimeLocal(value: string): string {
  const parsed = Date.parse(value);
  if (!Number.isFinite(parsed)) {
    return "";
  }
  const date = new Date(parsed);
  const part = (number: number) => String(number).padStart(2, "0");
  return `${date.getFullYear()}-${part(date.getMonth() + 1)}-${part(date.getDate())}T${part(date.getHours())}:${part(date.getMinutes())}:${part(date.getSeconds())}`;
}
