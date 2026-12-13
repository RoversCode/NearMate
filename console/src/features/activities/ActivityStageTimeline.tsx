import type {
  ActivityStagePeriod,
  ActivityStagePlan
} from "../../api/contracts/activities";
import { formatActivityTime } from "./activityPresentation";

type ActivityStageTimelineProps = {
  stagePlan: ActivityStagePlan;
  stageTimeline: ActivityStagePeriod[];
  terminalStatus: string;
};

type StageRenderState = "done" | "current" | "failed" | "interrupted" | "cancelled" | "skipped" | "pending";

const STATE_BADGE: Record<StageRenderState, { text: string; className: string }> = {
  done: { text: "已完成", className: "bg-success/15 text-success" },
  current: { text: "进行中", className: "bg-warning/15 text-warning" },
  failed: { text: "失败于此", className: "bg-destructive/15 text-destructive" },
  interrupted: { text: "中断于此", className: "bg-destructive/15 text-destructive" },
  cancelled: { text: "取消于此", className: "bg-muted text-muted-foreground" },
  skipped: { text: "已跳过", className: "bg-muted text-muted-foreground" },
  pending: { text: "未进入", className: "bg-muted text-muted-foreground" }
};

/**
 * 按五阶段计划与实际时间线渲染任务执行进度。
 *
 * Args:
 *   props: Backend 返回的完整阶段计划、实际阶段时间线和终态状态。
 *
 * Returns:
 *   已完成、进行中、失败/中断/取消落点、已跳过与未进入阶段一目了然的时间线。
 */
export function ActivityStageTimeline({
  stagePlan,
  stageTimeline,
  terminalStatus
}: ActivityStageTimelineProps): JSX.Element {
  const states = resolveStageStates(stagePlan, stageTimeline, terminalStatus);
  return (
    <ol className="space-y-3">
      {stagePlan.map((entry, index) => {
        const state = states[index];
        const period = findLatestStagePeriod(stageTimeline, entry.stage_code);
        return (
          <li className="flex items-start gap-3" key={entry.stage_code}>
            <span
              aria-label={STATE_BADGE[state].text}
              className={`mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] font-medium ${STATE_BADGE[state].className}`}
            >
              {index + 1}
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-medium">{entry.stage_label}</span>
                <span
                  className={
                    state === "failed" || state === "interrupted"
                      ? "text-xs font-medium text-destructive"
                      : "text-xs text-muted-foreground"
                  }
                >
                  {STATE_BADGE[state].text}
                </span>
              </div>
              {period !== undefined ? (
                <p className="mt-0.5 text-xs text-muted-foreground">
                  {formatActivityTime(period.started_at)}
                  {period.finished_at !== null ? ` → ${formatActivityTime(period.finished_at)}` : " → 进行中"}
                </p>
              ) : null}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/**
 * 推导每个计划阶段的展示状态。
 *
 * 规则：进行中活动把尚未闭合的已进入阶段标为“进行中”；失败/中断/取消终态把最后停留的
 * 阶段标为对应异常终态，避免出现“阶段标绿已完成却在下方报该阶段失败”的自相矛盾。
 */
function resolveStageStates(
  stagePlan: ActivityStagePlan,
  stageTimeline: ActivityStagePeriod[],
  terminalStatus: string
): StageRenderState[] {
  const enteredCodes = new Set(stageTimeline.map(period => period.stage_code));
  const planCodes = stagePlan.map(entry => entry.stage_code);
  const highestEnteredIndex = stageTimeline.length === 0
    ? -1
    : Math.max(...stageTimeline.map(period => planCodes.indexOf(period.stage_code)));
  const lastEnteredCode = stageTimeline.length > 0
    ? stageTimeline[stageTimeline.length - 1].stage_code
    : null;
  const terminalLandingIndex = lastEnteredCode !== null && planCodes.includes(lastEnteredCode)
    ? planCodes.indexOf(lastEnteredCode)
    : highestEnteredIndex;
  const isTerminal = terminalStatus !== "running" &&
    terminalStatus !== "waiting_user" &&
    terminalStatus !== "cancelling";
  return planCodes.map((code, index) => {
    if (enteredCodes.has(code)) {
      const period = findLatestStagePeriod(stageTimeline, code);
      if (!isTerminal && period !== undefined && period.finished_at === null) {
        return "current";
      }
      if (isTerminal && index === terminalLandingIndex) {
        if (terminalStatus === "failed") {
          return "failed";
        }
        if (terminalStatus === "interrupted") {
          return "interrupted";
        }
        if (terminalStatus === "cancelled") {
          return "cancelled";
        }
      }
      return "done";
    }
    if (index < highestEnteredIndex) {
      return "skipped";
    }
    return "pending";
  });
}

/**
 * 读取某个阶段最近一次进入的时间记录，兼容阶段回退或重入场景。
 */
function findLatestStagePeriod(
  stageTimeline: ActivityStagePeriod[],
  stageCode: ActivityStagePeriod["stage_code"]
): ActivityStagePeriod | undefined {
  for (let index = stageTimeline.length - 1; index >= 0; index -= 1) {
    if (stageTimeline[index].stage_code === stageCode) {
      return stageTimeline[index];
    }
  }
  return undefined;
}
