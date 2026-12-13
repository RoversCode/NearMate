import { useEffect, useState } from "react";
import { AlertCircle, LoaderCircle } from "lucide-react";
import { EmptyState } from "../../components/layout/EmptyState";
import { InlineBanner } from "../../components/ui/InlineBanner";
import { Button } from "../../components/ui/button";
import { ActivityDetailView } from "./ActivityDetailView";
import { ActivityList } from "./ActivityList";
import { useActivitiesRuntime } from "./useActivitiesRuntime";

type ActivityCenterPageProps = {
  activityId: string | null;
  onNavigateActivity(activityId: string | null): void;
  runtime: ReturnType<typeof useActivitiesRuntime>;
};

/**
 * 渲染本次运行任务中心并按 URL 在列表/详情间切换，由上层任务中心统一保活运行时。
 *
 * Args:
 *   props: 当前深链接 Activity UUID、详情导航回调与已持活的任务运行时。
 *
 * Returns:
 *   可无闪烁刷新、可取消、支持过期深链接的任务中心。
 */
export function ActivityCenterPage({
  activityId,
  onNavigateActivity,
  runtime
}: ActivityCenterPageProps): JSX.Element {
  const errorMessage = runtime.cancelErrorMessage ?? runtime.listErrorMessage;
  const activeCount = runtime.snapshot?.active.length ?? 0;

  // 共享耗时时钟：整个页面只有一个 timer，进入活跃态或窗口恢复可见时立即校准，避免首秒沿用静置旧时刻。
  const hasActiveActivities =
    activeCount > 0 ||
    (runtime.detailState.status === "ready" && runtime.detailState.activity.finished_at === null);
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    if (!hasActiveActivities) {
      return;
    }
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
  }, [hasActiveActivities, runtime.snapshot?.revision]);

  return (
    <div className="space-y-6">
      {runtime.restartMessage !== null ? (
        <InlineBanner
          message={runtime.restartMessage}
          onDismiss={runtime.dismissRestartMessage}
          tone="warning"
        />
      ) : null}
      {runtime.connectionMessage !== null ? (
        <InlineBanner message={runtime.connectionMessage} tone="info" />
      ) : null}
      {errorMessage !== null ? (
        <InlineBanner
          message={errorMessage}
          onDismiss={runtime.cancelErrorMessage !== null ? runtime.dismissCancelError : undefined}
          onRetry={runtime.listErrorMessage !== null ? () => void runtime.reloadList() : undefined}
          tone="error"
        />
      ) : null}

      {activityId === null ? (
        runtime.snapshot === null && runtime.isLoadingList ? (
          <EmptyState icon={LoaderCircle}>正在加载本次运行任务。</EmptyState>
        ) : runtime.snapshot === null ? (
          <EmptyState icon={AlertCircle}>
            <p>任务列表暂不可用，请稍后重试。</p>
            <Button className="mt-3" onClick={() => void runtime.reloadList()} type="button" variant="outline">
              重新加载任务
            </Button>
          </EmptyState>
        ) : (
          <ActivityList
            cancellingIds={runtime.cancellingIds}
            now={now}
            onCancel={targetActivityId => void runtime.requestCancel(targetActivityId)}
            onOpenDetail={onNavigateActivity}
            snapshot={runtime.snapshot}
          />
        )
      ) : (
        <ActivityDetailContent
          activityId={activityId}
          now={now}
          runtime={runtime}
          onBack={() => onNavigateActivity(null)}
        />
      )}
    </div>
  );
}

type ActivityDetailContentProps = {
  activityId: string;
  now: Date;
  runtime: ReturnType<typeof useActivitiesRuntime>;
  onBack(): void;
};

/**
 * 根据详情请求状态渲染加载、过期、失败或公开详情。
 *
 * Args:
 *   props: 当前 Activity UUID、页面共享时钟、feature runtime 和返回动作。
 *
 * Returns:
 *   与详情请求状态严格对应的单一视图。
 */
function ActivityDetailContent({
  activityId,
  now,
  runtime,
  onBack
}: ActivityDetailContentProps): JSX.Element {
  if (
    runtime.detailState.status === "loading" ||
    runtime.detailState.status === "idle" ||
    (runtime.detailState.status === "ready" &&
      runtime.detailState.activity.activity_id !== activityId)
  ) {
    return <EmptyState icon={LoaderCircle}>正在加载任务详情。</EmptyState>;
  }
  if (runtime.detailState.status === "stale") {
    return (
      <EmptyState icon={AlertCircle}>
        <p>这项任务已不在本次运行记录中。</p>
        <Button className="mt-3" onClick={onBack} variant="outline">返回任务列表</Button>
      </EmptyState>
    );
  }
  if (runtime.detailState.status === "failed") {
    return (
      <EmptyState icon={AlertCircle}>
        <p>{runtime.detailState.errorMessage}</p>
        <Button className="mt-3" onClick={() => void runtime.reloadDetail?.()} variant="outline">
          重新加载
        </Button>
        <Button className="ml-2 mt-3" onClick={onBack} variant="ghost">返回任务列表</Button>
      </EmptyState>
    );
  }
  return (
    <ActivityDetailView
      activity={runtime.detailState.activity}
      cancelling={runtime.cancellingIds.has(activityId)}
      now={now}
      onBack={onBack}
      onCancel={activityId => void runtime.requestCancel(activityId)}
    />
  );
}
