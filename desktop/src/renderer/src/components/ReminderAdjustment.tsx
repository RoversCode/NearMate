import { useRef, useState, type CSSProperties } from "react";
import { ArrowRight, BellRing } from "lucide-react";
import type { AvatarDragRegion } from "../avatar/avatarDragRegion";
import type { TimedReminderSnapshot } from "../types/backendEvents";
import { calculateAssistantBubbleLayout, type AssistantBubbleAnchor } from "./assistantBubbleLayout";

type Avatar = { petBounds: AvatarDragRegion | null; anchor: AssistantBubbleAnchor };
type Props = { snapshot: TimedReminderSnapshot; baseUrl: string; avatar?: Avatar };

function time(value: string, showDay: boolean) {
  const date = new Date(value);
  const digits = (n: number) => String(n).padStart(2, "0");
  const day =
    date.toDateString() === new Date().toDateString()
      ? showDay
        ? "今天 "
        : ""
      : (date.getFullYear() !== new Date().getFullYear() ? date.getFullYear() + "年" : "") +
        (date.getMonth() + 1) +
        "月" +
        date.getDate() +
        "日 ";
  return (
    day +
    digits(date.getHours()) +
    ":" +
    digits(date.getMinutes()) +
    (date.getSeconds() ? ":" + digits(date.getSeconds()) : "")
  );
}

function placement(avatar: Avatar, text: string): CSSProperties | undefined {
  if (!avatar.petBounds) return;
  const layout = calculateAssistantBubbleLayout({
    petBounds: avatar.petBounds,
    anchor: avatar.anchor,
    text,
    viewportWidth: window.innerWidth,
    viewportHeight: window.innerHeight
  });
  const maxHeight = Math.min(296, window.innerHeight - 36);
  const width = Math.min(Math.max(layout.style.width, 268), window.innerWidth - 36);
  const left = Math.max(18, Math.min(layout.style.left, window.innerWidth - width - 18));
  const bottom = Math.max(
    18,
    Math.min(window.innerHeight - layout.anchorY + 16, window.innerHeight - maxHeight - 18)
  );
  return { width, left, bottom, maxHeight };
}

function Change({
  label,
  before,
  after,
  showDay
}: {
  label: string;
  before: string;
  after: string;
  showDay: boolean;
}) {
  return (
    <div className="adjustment-times">
      <span>{label}</span>
      <time dateTime={before}>{time(before, showDay)}</time>
      <ArrowRight size={13} aria-label="改到" />
      <time dateTime={after}>{time(after, showDay)}</time>
    </div>
  );
}

export function ReminderAdjustmentCard(props: Props) {
  const { snapshot, avatar } = props;
  const proposal = snapshot.adjustment;
  const alarm = snapshot.active.find((item) => item.reminder_id === proposal?.reminder_id && item.can_modify);
  if (
    !proposal ||
    !alarm ||
    (avatar && !avatar.petBounds) ||
    snapshot.active.some((r) => r.state === "ringing")
  )
    return null;
  return <Question key={proposal.id} {...props} proposal={proposal} alarm={alarm} />;
}

function Question({
  baseUrl,
  avatar,
  proposal,
  alarm
}: Props & {
  proposal: NonNullable<TimedReminderSnapshot["adjustment"]>;
  alarm: TimedReminderSnapshot["active"][number];
}) {
  const [state, setState] = useState<"ready" | "working" | "done" | "stale" | "failed">("ready");
  const sending = useRef(false);
  const lead = (Date.parse(proposal.event_at) - Date.parse(alarm.trigger_at)) / 1000;
  const interval = lead % 60 ? lead + " 秒" : lead / 60 + " 分钟";
  const crossesDay = [proposal.new_trigger_at, proposal.new_event_at].some(
    (value) => new Date(value).toDateString() !== new Date().toDateString()
  );

  const showDay =
    crossesDay ||
    [alarm.trigger_at, proposal.event_at].some(
      (value) => new Date(value).toDateString() !== new Date().toDateString()
    );

  async function decide(accept: boolean) {
    if (sending.current) return;
    sending.current = true;
    setState("working");
    try {
      const res = await fetch(baseUrl.replace(/\/$/, "") + "/api/timed-reminders/adjustment", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: proposal.id, accept })
      });
      if (res.status === 409) {
        setState("stale");
        return;
      }
      if (!res.ok) throw new Error();
      const receipt = await res.json();
      if (
        accept
          ? receipt?.reminder?.reminder_id !== alarm.reminder_id ||
            Date.parse(receipt.reminder.trigger_at) !== Date.parse(proposal.new_trigger_at)
          : receipt?.reminder !== null
      )
        throw new Error();
      setState("done");
    } catch {
      sending.current = false;
      setState("failed");
    }
  }
  if (state === "done") return null;
  return (
    <section
      role="region"
      aria-label="同步提醒"
      aria-live="polite"
      className={"reminder-adjustment" + (avatar ? " reminder-adjustment--avatar" : "")}
      data-avatar-interactive={avatar ? "true" : undefined}
      style={avatar ? placement(avatar, alarm.content) : undefined}
    >
      {state === "stale" ? (
        <span role="alert">建议已失效，请查看当前提醒。</span>
      ) : (
        <>
          <header>
            <BellRing size={16} aria-hidden="true" />
            <strong>要同步调整提醒吗？</strong>
            <span className="adjustment-lead">{lead ? "仍提前 " + interval : "仍准点提醒"}</span>
          </header>
          <p className="adjustment-name">{alarm.content}</p>
          <div className={showDay ? "adjustment-schedule adjustment-schedule--dated" : "adjustment-schedule"}>
            <Change label="日程" before={proposal.event_at} after={proposal.new_event_at} showDay={showDay} />
            <Change
              label="提醒"
              before={alarm.trigger_at}
              after={proposal.new_trigger_at}
              showDay={showDay}
            />
          </div>
          {crossesDay ? <div className="adjustment-info">应用重启后提醒会消失</div> : null}
          {state === "failed" ? <span role="alert">未收到确认结果，请检查提醒后重试。</span> : null}
          <div className="adjustment-actions">
            <span className="adjustment-hint">可说「确认同步提醒」</span>
            <button type="button" disabled={state === "working"} onClick={() => void decide(false)}>
              保留原提醒
            </button>
            <button type="button" disabled={state === "working"} onClick={() => void decide(true)}>
              同步调整
            </button>
          </div>
        </>
      )}
    </section>
  );
}
