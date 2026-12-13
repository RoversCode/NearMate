import { useEffect, useState } from "react";

import type { ActivityCompact, ActivitySnapshot } from "../../api/contracts/activities";
import { EmptyState } from "../../components/layout/EmptyState";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "../../components/ui/card";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow
} from "../../components/ui/table";
import {
  activityStatusVariant,
  formatActivityElapsed,
  formatActivityStage,
  formatActivityStatus
} from "./activityPresentation";

type ActivityListProps = {
  snapshot: ActivitySnapshot;
  cancellingIds: ReadonlySet<string>;
  now: Date;
  onCancel(activityId: string): void;
  onOpenDetail(activityId: string): void;
};

/**
 * 按活动优先、终态倒序展示本次运行任务。
 *
 * Args:
 *   props: Activity 快照、取消请求集合、页面共享时钟与用户动作。
 *
 * Returns:
 *   目标、阶段、耗时与状态清晰的任务分区；无进行中任务时不冗余占顶。
 */
export function ActivityList({
  snapshot,
  cancellingIds,
  now,
  onCancel,
  onOpenDetail
}: ActivityListProps): JSX.Element {
  const [pendingCancel, setPendingCancel] = useState<ActivityCompact | null>(null);

  useEffect(() => {
    // 确认弹窗打开期间，如果目标任务已自然结束、进入收口阶段或已在取消中，立即自动收起弹窗，防止误发 409。
    if (pendingCancel === null) {
      return;
    }
    const liveTarget = snapshot.active.find(item => item.activity_id === pendingCancel.activity_id);
    if (liveTarget === undefined || !liveTarget.can_cancel || liveTarget.status === "cancelling") {
      setPendingCancel(null);
    }
  }, [pendingCancel, snapshot.active]);

  if (snapshot.active.length === 0 && snapshot.recent.length === 0) {
    return <EmptyState>本次运行还没有任务记录。</EmptyState>;
  }

  return (
    <div className="space-y-5">
      {snapshot.active.length > 0 ? (
        <ActivityTable
          activities={snapshot.active}
          cancellingIds={cancellingIds}
          emptyCopy="当前没有活动任务。"
          now={now}
          onRequestCancel={setPendingCancel}
          onOpenDetail={onOpenDetail}
          title="进行中"
        />
      ) : null}
      <ActivityTable
        activities={snapshot.recent}
        cancellingIds={cancellingIds}
        emptyCopy="本次运行还没有终态任务。"
        now={now}
        onRequestCancel={setPendingCancel}
        onOpenDetail={onOpenDetail}
        title="最近任务"
      />
      <ConfirmDialog
        cancelLabel="继续运行"
        confirmLabel="确认取消任务"
        description={
          pendingCancel !== null
            ? `确定要停止「${pendingCancel.goal_summary || pendingCancel.type_label}」吗？停止后该任务无法自动恢复或续跑，但已经创建或修改的文件不会自动回滚。`
            : ""
        }
        onConfirm={() => {
          if (pendingCancel !== null) {
            onCancel(pendingCancel.activity_id);
          }
          setPendingCancel(null);
        }}
        onOpenChange={(open) => {
          if (!open) {
            setPendingCancel(null);
          }
        }}
        open={pendingCancel !== null}
        pending={pendingCancel !== null && cancellingIds.has(pendingCancel.activity_id)}
        title="停止正在运行的任务"
        variant="destructive"
      />
    </div>
  );
}

type ActivityTableProps = {
  activities: ActivityCompact[];
  cancellingIds: ReadonlySet<string>;
  emptyCopy: string;
  now: Date;
  onRequestCancel(activity: ActivityCompact): void;
  onOpenDetail(activityId: string): void;
  title: string;
};

/**
 * 渲染同一状态分区的任务表格。
 *
 * Args:
 *   props: 当前分区标题、活动数据、页面共享时钟和用户动作。
 *
 * Returns:
 *   目标为主、类型/阶段/耗时/状态为辅与操作列组成的表格卡片。
 */
function ActivityTable({
  activities,
  cancellingIds,
  emptyCopy,
  now,
  onRequestCancel,
  onOpenDetail,
  title
}: ActivityTableProps): JSX.Element {
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">{title}</CardTitle>
      </CardHeader>
      <CardContent>
        {activities.length === 0 ? (
          <p className="text-sm text-muted-foreground">{emptyCopy}</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>目标</TableHead>
                <TableHead>类型</TableHead>
                <TableHead>阶段</TableHead>
                <TableHead>耗时</TableHead>
                <TableHead>状态</TableHead>
                <TableHead className="text-right">操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {activities.map(activity => {
                const requesting = cancellingIds.has(activity.activity_id);
                const cancelling = requesting || activity.status === "cancelling";
                return (
                  <TableRow key={activity.activity_id}>
                    <TableCell className="max-w-md">
                      <span className="block truncate font-medium" title={activity.goal_summary}>
                        {activity.goal_summary || "（无目标摘要）"}
                      </span>
                      {activity.failure_summary ? (
                        <span
                          className="mt-1 block truncate text-xs text-destructive"
                          title={activity.failure_summary}
                        >
                          {activity.failure_summary}
                        </span>
                      ) : null}
                    </TableCell>
                    <TableCell className="text-muted-foreground">
                      {activity.type_label || activity.kind}
                    </TableCell>
                    <TableCell className="whitespace-nowrap text-muted-foreground">
                      {formatActivityStage(activity.stage_label, activity.stage_code)}
                    </TableCell>
                    <TableCell className="whitespace-nowrap text-muted-foreground">
                      {formatActivityElapsed(activity.started_at, activity.finished_at, now)}
                    </TableCell>
                    <TableCell>
                      <Badge variant={activityStatusVariant(activity.status)}>
                        {formatActivityStatus(activity.status)}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <div className="flex justify-end gap-3">
                        <Button
                          onClick={() => onOpenDetail(activity.activity_id)}
                          size="sm"
                          type="button"
                          variant="outline"
                        >
                          详情
                        </Button>
                        {activity.finished_at === null ? (
                          <Button
                            className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                            disabled={!activity.can_cancel || cancelling}
                            onClick={() => onRequestCancel(activity)}
                            size="sm"
                            title={!activity.can_cancel ? "当前阶段正在收口，暂不支持取消" : undefined}
                            type="button"
                            variant="ghost"
                          >
                            {cancelling ? "取消中" : "取消"}
                          </Button>
                        ) : null}
                      </div>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}
