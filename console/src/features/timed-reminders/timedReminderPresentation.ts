import type {
  TimedReminderFinishReason,
  TimedReminderState
} from "../../api/contracts/timedReminders";

/** 把提醒状态翻译成人类可读文案。 */
export function formatTimedReminderState(
  state: TimedReminderState,
  finishReason: TimedReminderFinishReason | null
): string {
  if (state === "dismissed") {
    return finishReason === "attempt_limit_reached" ? "三次提醒已结束" : "已知道";
  }
  return {
    scheduled: "等待中",
    ringing: "正在提醒",
    cancelled: "已取消"
  }[state];
}

/** 把绝对触发时间格式化为本地日期和分钟。 */
export function formatTimedReminderTime(value: string): string {
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false
  }).format(new Date(value));
}

/** 把触发时间与当前时刻的差值格式化为本地倒计时。 */
export function formatTimedReminderCountdown(triggerAt: string, now: Date): string {
  const seconds = Math.max(0, Math.ceil((Date.parse(triggerAt) - now.getTime()) / 1000));
  const days = Math.floor(seconds / 86_400);
  const hours = Math.floor((seconds % 86_400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const remainingSeconds = seconds % 60;
  const clock = [hours, minutes, remainingSeconds]
    .map(value => String(value).padStart(2, "0"))
    .join(":");
  return days > 0 ? `${days}天 ${clock}` : clock;
}

/** 把绝对时间投影成 datetime-local 输入框需要的本地格式。 */
export function toDateTimeLocal(value: string): string {
  const date = new Date(value);
  const part = (number: number) => String(number).padStart(2, "0");
  return `${date.getFullYear()}-${part(date.getMonth() + 1)}-${part(date.getDate())}`
    + `T${part(date.getHours())}:${part(date.getMinutes())}:${part(date.getSeconds())}`;
}

/**
 * 格式化正在响铃提醒的重响进度与下一次重响倒计时（最多三次）。
 *
 * Args:
 *   ringCount: 已经发起的响铃次数（0..3）。
 *   nextRingAt: 下一次重响的绝对 ISO 时刻；无后续重响时为 null。
 *   now: 页面共享时钟当前时刻。
 *
 * Returns:
 *   面向用户直观展示当前第几次以及何时重响的中文进度文案。
 */
export function formatTimedReminderRingingProgress(
  ringCount: number,
  nextRingAt: string | null,
  now: Date
): string {
  if (ringCount <= 0) {
    return "即将播报";
  }
  if (ringCount >= 3) {
    return "第 3 / 3 次（最后一次）";
  }
  if (nextRingAt !== null) {
    return `第 ${ringCount} / 3 次 · ${formatTimedReminderCountdown(nextRingAt, now)} 后重响`;
  }
  return `第 ${ringCount} / 3 次`;
}
