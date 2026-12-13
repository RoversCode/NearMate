import { useEffect, useRef, useState } from "react";
import { Check, Copy } from "lucide-react";

import type { ActivityDetail } from "../../api/contracts/activities";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "../../components/ui/card";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";
import { LinkifiedText } from "../../components/LinkifiedText";
import { ActivityFailureDetails } from "./ActivityFailureDetails";
import { ActivityStageTimeline } from "./ActivityStageTimeline";
import { ActivityWorkPlan } from "./ActivityWorkPlan";
import { formatActivityFailureClipboard } from "./activityFailureClipboard";
import {
  activityStatusVariant,
  formatActivityElapsed,
  formatActivityStage,
  formatActivityStatus,
  formatActivityTime
} from "./activityPresentation";

type ActivityDetailViewProps = {
  activity: ActivityDetail;
  cancelling: boolean;
  now: Date;
  onBack(): void;
  onCancel(activityId: string): void;
};

/**
 * 组合一项 Activity 的详情页面：头部事实、阶段时间线与终态分区。
 *
 * Args:
 *   props: Activity 详情、取消状态、页面共享时钟和返回/取消动作。
 *
 * Returns:
 *   完整目标、当前阶段、耗时、时间线与终态内容分明的详情页。
 */
export function ActivityDetailView({
  activity,
  cancelling,
  now,
  onBack,
  onCancel
}: ActivityDetailViewProps): JSX.Element {
  const [confirmCancelOpen, setConfirmCancelOpen] = useState(false);
  const [idCopyState, setIdCopyState] = useState<"idle" | "copied" | "failed">("idle");
  const [resultCopyState, setResultCopyState] = useState<"idle" | "copied" | "failed">("idle");
  const turnOutputContainerRef = useRef<HTMLDivElement | null>(null);
  const shouldStickToBottomRef = useRef(true);

  const isCancelling = cancelling || activity.status === "cancelling";
  const lastTurnOutput = activity.turn_outputs[activity.turn_outputs.length - 1];
  const lastTurnIndex = lastTurnOutput?.turn_index ?? -1;
  const lastTurnContentLength = lastTurnOutput?.content_text.length ?? 0;

  useEffect(() => {
    if (activity.finished_at !== null || !activity.can_cancel || isCancelling) {
      setConfirmCancelOpen(false);
    }
  }, [activity.can_cancel, activity.finished_at, isCancelling]);

  useEffect(() => {
    // 切换到另一项任务详情时恢复默认贴底跟随。
    shouldStickToBottomRef.current = true;
  }, [activity.activity_id]);

  useEffect(() => {
    // 只有用户停留在输出底部附近时才跟随最新轮次或同轮增量正文，避免上翻阅读历史时被强拉回底。
    const container = turnOutputContainerRef.current;
    if (container === null || !shouldStickToBottomRef.current) {
      return;
    }
    container.scrollTop = container.scrollHeight;
  }, [activity.activity_id, activity.turn_outputs.length, lastTurnIndex, lastTurnContentLength]);

  const copyFailureDetails = async (): Promise<boolean> => {
    try {
      await navigator.clipboard.writeText(formatActivityFailureClipboard(activity));
      return true;
    } catch {
      return false;
    }
  };

  async function handleCopyId(): Promise<void> {
    try {
      await navigator.clipboard.writeText(activity.activity_id);
      setIdCopyState("copied");
      window.setTimeout(() => setIdCopyState("idle"), 2000);
    } catch {
      setIdCopyState("failed");
    }
  }

  async function handleCopyResult(): Promise<void> {
    if (!activity.result_text) {
      return;
    }
    try {
      await navigator.clipboard.writeText(activity.result_text);
      setResultCopyState("copied");
      window.setTimeout(() => setResultCopyState("idle"), 2000);
    } catch {
      setResultCopyState("failed");
    }
  }

  function handleTurnOutputsScroll(): void {
    const container = turnOutputContainerRef.current;
    if (container === null) {
      return;
    }
    const distanceFromBottom = container.scrollHeight - container.scrollTop - container.clientHeight;
    shouldStickToBottomRef.current = distanceFromBottom <= 40;
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Button onClick={onBack} type="button" variant="outline">返回任务列表</Button>
        {activity.finished_at === null ? (
          <Button
            disabled={!activity.can_cancel || isCancelling}
            onClick={() => setConfirmCancelOpen(true)}
            title={!activity.can_cancel ? "当前阶段正在收口，暂不支持取消" : undefined}
            type="button"
            variant="destructive"
          >
            {isCancelling ? "取消中" : "取消任务"}
          </Button>
        ) : null}
      </div>

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <CardTitle>{activity.type_label || activity.kind}</CardTitle>
            <Badge variant={activityStatusVariant(activity.status)}>
              {formatActivityStatus(activity.status)}
            </Badge>
          </div>
        </CardHeader>
        <CardContent className="space-y-6">
          <DetailText title="目标" value={activity.goal} emptyCopy="没有公开目标。" linkify />
          <dl className="grid gap-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
            <div className="space-y-1">
              <dt className="text-muted-foreground">任务 ID</dt>
              <dd className="flex flex-wrap items-center gap-1.5 break-all font-mono text-xs">
                <span>{activity.activity_id}</span>
                <Button
                  aria-label="复制任务编号"
                  className="h-6 px-2 text-xs"
                  onClick={() => void handleCopyId()}
                  size="sm"
                  type="button"
                  variant="ghost"
                >
                  {idCopyState === "copied" ? <Check aria-hidden="true" className="size-3" /> : <Copy aria-hidden="true" className="size-3" />}
                  {idCopyState === "copied" ? "已复制" : idCopyState === "failed" ? "复制失败" : "复制"}
                </Button>
              </dd>
            </div>
            <DetailField
              label="当前阶段"
              value={formatActivityStage(activity.stage_label, activity.stage_code)}
            />
            <DetailField
              label="总耗时"
              value={formatActivityElapsed(activity.started_at, activity.finished_at, now)}
            />
            <DetailField label="开始时间" value={formatActivityTime(activity.started_at)} />
          </dl>
          <section className="space-y-2">
            <h3 className="text-sm font-semibold">执行阶段</h3>
            <ActivityStageTimeline
              stagePlan={activity.stage_plan}
              stageTimeline={activity.stage_timeline}
              terminalStatus={activity.status}
            />
          </section>
          {activity.work_plan !== null ? (
            <ActivityWorkPlan
              activityId={activity.activity_id}
              plan={activity.work_plan}
              status={activity.status}
            />
          ) : null}
          {activity.turn_outputs.length > 0 ? (
            <section className="space-y-3">
              <h3 className="text-sm font-semibold">智能体运行详情</h3>
              <div
                aria-label="智能体运行详情列表"
                className="max-h-[min(32rem,60vh)] overflow-y-auto overscroll-contain rounded-md border bg-muted/20"
                onScroll={handleTurnOutputsScroll}
                ref={turnOutputContainerRef}
                tabIndex={0}
              >
                <div className="divide-y">
                  {activity.turn_outputs.map(output => (
                    <article className="space-y-2 p-4" key={output.turn_index}>
                      <div className="flex items-center justify-between gap-3 text-xs text-muted-foreground">
                        <span>第 {output.turn_index} 轮</span>
                        <time dateTime={output.created_at}>{formatActivityTime(output.created_at)}</time>
                      </div>
                      <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">
                        {output.content_text}
                      </p>
                    </article>
                  ))}
                </div>
              </div>
            </section>
          ) : null}
          {activity.status === "completed" ? (
            <DetailText
              action={
                activity.result_text ? (
                  <Button
                    onClick={() => void handleCopyResult()}
                    size="sm"
                    type="button"
                    variant="outline"
                  >
                    {resultCopyState === "copied" ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
                    {resultCopyState === "copied" ? "已复制结果" : resultCopyState === "failed" ? "复制失败" : "复制结果"}
                  </Button>
                ) : null
              }
              title="结果"
              value={activity.result_text}
              emptyCopy="当前没有公开结果。"
              linkify
            />
          ) : null}
          {activity.status === "failed" || activity.status === "interrupted" ? (
            activity.failure !== null ? (
              <ActivityFailureDetails
                failure={activity.failure}
                failureReason={activity.failure_reason}
                onCopy={copyFailureDetails}
              />
            ) : (
              // 契约上失败与中断必然携带故障报告；此处只是契约被破坏时的兜底。
              <p className="rounded-lg bg-muted/60 p-4 text-sm text-muted-foreground">
                任务未能完成，但服务端没有返回故障报告；请把任务编号提供给开发者排查。
              </p>
            )
          ) : null}
          {activity.status === "cancelled" ? (
            <p className="rounded-lg bg-muted/60 p-4 text-sm text-muted-foreground">
              任务已按你的要求取消，未保留结果内容。
            </p>
          ) : null}
        </CardContent>
      </Card>
      <ConfirmDialog
        cancelLabel="继续运行"
        confirmLabel="确认取消任务"
        description={`确定要停止「${activity.goal_summary || activity.type_label}」吗？停止后该任务无法自动恢复或续跑，但已经创建或修改的文件不会自动回滚。`}
        onConfirm={() => {
          setConfirmCancelOpen(false);
          onCancel(activity.activity_id);
        }}
        onOpenChange={setConfirmCancelOpen}
        open={confirmCancelOpen}
        pending={isCancelling}
        title="停止正在运行的任务"
        variant="destructive"
      />
    </div>
  );
}

/**
 * 渲染一项只读详情元数据。
 *
 * Args:
 *   props: 字段名、字段值和等宽字体选项。
 *
 * Returns:
 *   可放入详情定义列表的字段块。
 */
function DetailField({
  label,
  value,
  mono = false
}: {
  label: string;
  value: string;
  mono?: boolean;
}): JSX.Element {
  return (
    <div className="space-y-1">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className={mono ? "break-all font-mono text-xs" : "font-medium"}>{value}</dd>
    </div>
  );
}

/**
 * 渲染公开目标或结果正文。
 *
 * Args:
 *   props: 分区标题、可选右侧操作、正文和空态文案。
 *
 * Returns:
 *   保留换行且不会暴露其他字段的正文分区。
 */
function DetailText({
  title,
  action,
  value,
  emptyCopy,
  linkify = false
}: {
  title: string;
  action?: JSX.Element | null;
  value: string;
  emptyCopy: string;
  linkify?: boolean;
}): JSX.Element {
  return (
    <section className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">{title}</h3>
        {action}
      </div>
      <p className="whitespace-pre-wrap break-words rounded-lg bg-muted/60 p-4 text-sm leading-relaxed text-muted-foreground">
        {value ? (linkify ? <LinkifiedText text={value} /> : value) : emptyCopy}
      </p>
    </section>
  );
}
