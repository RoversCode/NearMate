import { useCallback, useEffect, useRef } from "react";

import type { TaskView } from "../../app/consoleTypes";
import { PageHeader } from "../../components/layout/PageHeader";
import { Badge } from "../../components/ui/badge";
import { connectControlSocket, type ControlSocketHandlers } from "../../lib/controlSocket";
import { cn } from "../../lib/utils";
import { ActivityCenterPage } from "../activities/ActivityCenterPage";
import { useActivitiesRuntime } from "../activities/useActivitiesRuntime";
import { TimedReminderCenterPage } from "../timed-reminders/TimedReminderCenterPage";
import { useTimedRemindersRuntime } from "../timed-reminders/useTimedRemindersRuntime";

type TaskCenterPageProps = {
  baseUrl: string;
  taskView: TaskView;
  activityId: string | null;
  onNavigateTaskView(taskView: TaskView): void;
  onNavigateActivity(activityId: string | null): void;
};

/**
 * 渲染任务中心总入口，并把执行任务与定时提醒保持为两个独立子视图。
 *
 * Args:
 *   props: 控制面地址、URL 子视图、可选 Activity 深链接和导航命令。
 *
 * Returns:
 *   带稳定页签导航与活跃数量徽标的任务中心。
 */
export function TaskCenterPage({
  baseUrl,
  taskView,
  activityId,
  onNavigateTaskView,
  onNavigateActivity
}: TaskCenterPageProps): JSX.Element {
  // 共享单条控制连接同时持活任务与提醒两个领域运行时，任一页签下都能实时收到另一页签的响铃/活跃计数与重启通知。
  const subscribeTaskSocket = useSharedTaskControlSocket(baseUrl);
  const effectiveActivityId = taskView === "activities" ? activityId : null;
  const activitiesRuntime = useActivitiesRuntime(baseUrl, effectiveActivityId, subscribeTaskSocket);
  const remindersRuntime = useTimedRemindersRuntime(baseUrl, subscribeTaskSocket);

  const activeActivityCount = activitiesRuntime.snapshot?.active.length ?? 0;
  const ringingCount = remindersRuntime.snapshot?.active.filter(item => item.state === "ringing").length ?? 0;
  const scheduledCount = remindersRuntime.snapshot?.active.filter(item => item.state === "scheduled").length ?? 0;
  const activeReminderTotal = ringingCount + scheduledCount;

  return (
    <section className="space-y-6">
      <PageHeader
        description="管理本次运行中的任务与定时提醒。应用重启后，这些记录会清空。"
        title="任务中心"
      />
      <div aria-label="任务类型" className="settings-tabs" role="tablist">
        {(["activities", "reminders"] as const).map((view) => {
          const tabLabel = view === "activities" ? "执行任务" : "定时提醒";
          const showActivityBadge = view === "activities" && activeActivityCount > 0;
          const showRingingBadge = view === "reminders" && ringingCount > 0;
          const showScheduledBadge = view === "reminders" && !showRingingBadge && activeReminderTotal > 0;
          const badgeDescriptionId =
            showActivityBadge || showRingingBadge || showScheduledBadge
              ? `task-tab-badge-${view}`
              : undefined;
          return (
            <button
              aria-controls="task-view-panel"
              aria-describedby={badgeDescriptionId}
              aria-label={tabLabel}
              aria-selected={taskView === view}
              className={cn("settings-tab", taskView === view && "settings-tab-active")}
              id={`task-tab-${view}`}
              key={view}
              onClick={() => onNavigateTaskView(view)}
              onKeyDown={(event) => {
                if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
                event.preventDefault();
                const nextView = event.key === "Home" ? "activities" : event.key === "End" ? "reminders" : view === "activities" ? "reminders" : "activities";
                onNavigateTaskView(nextView);
                document.getElementById(`task-tab-${nextView}`)?.focus();
              }}
              role="tab"
              tabIndex={taskView === view ? 0 : -1}
              type="button"
            >
              <span>{tabLabel}</span>
              {showActivityBadge ? (
                <Badge className="px-1.5 py-0 text-[11px] tabular-nums" id={badgeDescriptionId} variant="secondary">
                  {activeActivityCount}
                </Badge>
              ) : null}
              {showRingingBadge ? (
                <Badge className="px-1.5 py-0 text-[11px] tabular-nums" id={badgeDescriptionId} variant="warning">
                  响铃 {ringingCount}
                </Badge>
              ) : null}
              {showScheduledBadge ? (
                <Badge className="px-1.5 py-0 text-[11px] tabular-nums" id={badgeDescriptionId} variant="secondary">
                  {activeReminderTotal}
                </Badge>
              ) : null}
            </button>
          );
        })}
      </div>
      <div aria-labelledby={`task-tab-${taskView}`} id="task-view-panel" role="tabpanel" tabIndex={0}>
        {taskView === "reminders" ? (
          <TimedReminderCenterPage runtime={remindersRuntime} />
        ) : (
          <ActivityCenterPage
            activityId={effectiveActivityId}
            onNavigateActivity={onNavigateActivity}
            runtime={activitiesRuntime}
          />
        )}
      </div>
    </section>
  );
}

/**
 * 在任务中心内复用单一控制 WebSocket 连接并将事件广播给任务与提醒两个子运行时。
 */
function useSharedTaskControlSocket(
  baseUrl: string
): (handlers: ControlSocketHandlers) => () => void {
  const subscribersRef = useRef<Set<ControlSocketHandlers>>(new Set());

  useEffect(() => {
    const connection = connectControlSocket(baseUrl, {
      onOpen() {
        for (const subscriber of subscribersRef.current) {
          subscriber.onOpen?.();
        }
      },
      onClose() {
        for (const subscriber of subscribersRef.current) {
          subscriber.onClose?.();
        }
      },
      onError(event) {
        for (const subscriber of subscribersRef.current) {
          subscriber.onError?.(event);
        }
      },
      onMessage(message) {
        for (const subscriber of subscribersRef.current) {
          subscriber.onMessage(message);
        }
      }
    });
    return () => {
      connection.close();
    };
  }, [baseUrl]);

  return useCallback((handlers: ControlSocketHandlers) => {
    subscribersRef.current.add(handlers);
    return () => {
      subscribersRef.current.delete(handlers);
    };
  }, []);
}
