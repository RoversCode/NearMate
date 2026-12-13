import { useEffect, useState } from "react";
import { AlertCircle, LoaderCircle } from "lucide-react";
import { Button } from "../../components/ui/button";
import { InlineBanner } from "../../components/ui/InlineBanner";
import { EmptyState } from "../../components/layout/EmptyState";
import { TimedReminderList } from "./TimedReminderList";
import { useTimedRemindersRuntime } from "./useTimedRemindersRuntime";

type TimedReminderCenterPageProps = {
  runtime: ReturnType<typeof useTimedRemindersRuntime>;
};

/**
 * 渲染任务中心里的定时提醒子视图，由上层任务中心统一保活运行时。
 *
 * Args:
 *   props: 已持活的定时提醒运行时。
 *
 * Returns:
 *   HTTP 权威列表、运行期提示和行内管理界面。
 */
export function TimedReminderCenterPage({
  runtime
}: TimedReminderCenterPageProps): JSX.Element {
  const [now, setNow] = useState(() => new Date());
  const ringingCount = runtime.snapshot?.active.filter(item => item.state === "ringing").length ?? 0;
  const scheduledCount = runtime.snapshot?.active.filter(item => item.state === "scheduled").length ?? 0;
  const hasActiveReminders = ringingCount + scheduledCount > 0;

  useEffect(() => {
    if (!hasActiveReminders) {
      return;
    }
    // 从无活跃提醒转为有活跃提醒或收到新快照时立即校准当前时刻，避免首秒沿用静置前的旧时间。
    setNow(new Date());
    const timer = setInterval(() => setNow(new Date()), 1000);
    const refreshClock = (): void => {
      if (typeof document === "undefined" || document.visibilityState === "visible") {
        setNow(new Date());
      }
    };
    window.addEventListener("focus", refreshClock);
    document.addEventListener("visibilitychange", refreshClock);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", refreshClock);
      document.removeEventListener("visibilitychange", refreshClock);
    };
  }, [hasActiveReminders, runtime.snapshot?.revision]);

  const errorMessage = runtime.mutationErrorMessage ?? runtime.loadErrorMessage;
  return (
    <div className="space-y-6">
      {runtime.restartMessage ? (
        <InlineBanner
          message={runtime.restartMessage}
          onDismiss={runtime.dismissRestartMessage}
          tone="warning"
        />
      ) : null}
      {runtime.connectionMessage ? (
        <InlineBanner message={runtime.connectionMessage} tone="info" />
      ) : null}
      {errorMessage ? (
        <InlineBanner
          message={errorMessage}
          onDismiss={runtime.mutationErrorMessage ? runtime.dismissMutationError : undefined}
          onRetry={runtime.loadErrorMessage ? () => void runtime.reload() : undefined}
          tone="error"
        />
      ) : null}

      {runtime.snapshot === null && runtime.isLoading ? (
        <EmptyState icon={LoaderCircle}>正在加载本次运行的定时提醒。</EmptyState>
      ) : runtime.snapshot === null ? (
        <EmptyState icon={AlertCircle}>
          <p>定时提醒列表暂不可用，请稍后重试。</p>
          <Button className="mt-3" onClick={() => void runtime.reload()} type="button" variant="outline">
            重新加载提醒
          </Button>
        </EmptyState>
      ) : (
        <TimedReminderList
          getCurrentTime={() => new Date()}
          now={now}
          onCancel={reminderId => void runtime.requestCancel(reminderId)}
          onDismiss={(runtimeId, reminderIds) => {
            void runtime.requestDismiss(runtimeId, reminderIds);
          }}
          onUpdate={runtime.requestUpdate}
          requestingIds={runtime.requestingIds}
          snapshot={runtime.snapshot}
        />
      )}
    </div>
  );
}
