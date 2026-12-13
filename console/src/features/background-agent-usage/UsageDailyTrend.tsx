import { useState } from "react";

import type { BackgroundAgentUsageByDay } from "@/api/contracts/backgroundAgentUsage";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { usageDateOrdinal } from "./usageDateRange";
import { formatCacheHitRate, formatUsageCount } from "./usageFormat";

const VIEW_WIDTH = 760;
const VIEW_HEIGHT = 230;
const PADDING_LEFT = 42;
const PADDING_RIGHT = 18;
const PADDING_TOP = 18;
const PADDING_BOTTOM = 38;
const MIN_X_AXIS_LABEL_GAP = 44;

/**
 * 使用原生 SVG 绘制每日输入与输出趋势，并支持悬停/聚焦读取单日精确数值。
 *
 * Args:
 *   rows: 按本地日期升序排列的每日统计。
 *   fromDate: 统计区间起始日期。
 *   toDate: 统计区间结束日期。
 *
 * Returns:
 *   无第三方图表依赖的可交互双折线趋势卡。
 */
export function UsageDailyTrend({
  rows,
  fromDate,
  toDate
}: {
  rows: BackgroundAgentUsageByDay[];
  fromDate: string;
  toDate: string;
}): JSX.Element {
  const [activeDate, setActiveDate] = useState<string | null>(null);
  const activeRow = rows.find(row => row.date === activeDate) ?? null;

  const plotWidth = VIEW_WIDTH - PADDING_LEFT - PADDING_RIGHT;
  const plotHeight = VIEW_HEIGHT - PADDING_TOP - PADDING_BOTTOM;
  const fromOrdinal = usageDateOrdinal(fromDate);
  const dayCount = Math.max(1, usageDateOrdinal(toDate) - fromOrdinal + 1);
  const dayStepWidth = plotWidth / dayCount;
  const maximum = Math.max(
    1,
    ...rows.flatMap(row => [row.total_input_tokens, row.output_tokens])
  );
  const xAt = (row: BackgroundAgentUsageByDay): number =>
    PADDING_LEFT +
    ((usageDateOrdinal(row.date) - fromOrdinal + 0.5) / dayCount) * plotWidth;
  const yAt = (value: number): number =>
    PADDING_TOP + plotHeight - (value / maximum) * plotHeight;
  const segments = consecutiveDateSegments(rows);
  const visibleLabelIndices = selectNonOverlappingLabelIndices(rows, xAt);

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle>每日输入 / 输出趋势</CardTitle>
        <CardDescription>所有用量归入任务终态发生的本机日期。</CardDescription>
      </CardHeader>
      <CardContent>
        {/* 窄屏固定两行、宽屏单行不折行，避免悬停读数变长撑高容器导致 SVG 下移引起鼠标进出闪烁。 */}
        <div className="mb-2 grid gap-1 text-xs text-muted-foreground sm:flex sm:min-h-5 sm:items-center sm:justify-between sm:gap-3">
          <div className="flex shrink-0 gap-4">
            <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-primary" />总输入</span>
            <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-warning" />输出</span>
          </div>
          <div className="min-h-4 truncate tabular-nums sm:text-right" role="status">
            {activeRow !== null ? (
              <span className="font-medium text-foreground">
                {activeRow.date} · 总输入 {formatUsageCount(activeRow.total_input_tokens)} · 输出{" "}
                {formatUsageCount(activeRow.output_tokens)} · 命中率 {formatCacheHitRate(activeRow.cache_hit_rate)} ·{" "}
                {formatUsageCount(activeRow.task_count)} 项任务
              </span>
            ) : (
              <span>悬停或聚焦圆点可查看单日精确数值</span>
            )}
          </div>
        </div>
        <svg
          aria-label="每日后台工作输入和输出 Token 趋势"
          className="h-auto w-full overflow-visible"
          role="img"
          viewBox={`0 0 ${VIEW_WIDTH} ${VIEW_HEIGHT}`}
        >
          {[0, 0.5, 1].map(ratio => {
            const y = PADDING_TOP + plotHeight * ratio;
            const label = Math.round(maximum * (1 - ratio)).toLocaleString("zh-CN");
            return (
              <g key={ratio}>
                <line className="stroke-border" x1={PADDING_LEFT} x2={VIEW_WIDTH - PADDING_RIGHT} y1={y} y2={y} />
                <text className="fill-muted-foreground text-[10px]" textAnchor="end" x={PADDING_LEFT - 7} y={y + 3}>{label}</text>
              </g>
            );
          })}
          {segments.filter(segment => segment.length > 1).flatMap((segment, segmentIndex) => [
            <polyline
              className="fill-none stroke-primary"
              key={`input-${segmentIndex}`}
              points={segment.map(row => `${xAt(row)},${yAt(row.total_input_tokens)}`).join(" ")}
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth="3"
            />,
            <polyline
              className="fill-none stroke-warning"
              key={`output-${segmentIndex}`}
              points={segment.map(row => `${xAt(row)},${yAt(row.output_tokens)}`).join(" ")}
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth="3"
            />
          ])}
          {rows.map(row => {
            const x = xAt(row);
            const isSelected = activeDate === row.date;
            const summaryLabel = `${row.date}：总输入 ${formatUsageCount(row.total_input_tokens)}，输出 ${formatUsageCount(row.output_tokens)}，任务数 ${formatUsageCount(row.task_count)}`;
            return (
              <g
                aria-label={summaryLabel}
                className="cursor-pointer outline-none"
                key={`points-${row.date}`}
                onBlur={() => setActiveDate(current => (current === row.date ? null : current))}
                onFocus={() => setActiveDate(row.date)}
                onMouseEnter={() => setActiveDate(row.date)}
                onMouseLeave={() => setActiveDate(current => (current === row.date ? null : current))}
                role="button"
                tabIndex={0}
              >
                <title>{summaryLabel}</title>
                {isSelected ? (
                  <line
                    className="stroke-primary/40"
                    strokeDasharray="3 3"
                    x1={x}
                    x2={x}
                    y1={PADDING_TOP}
                    y2={PADDING_TOP + plotHeight}
                  />
                ) : null}
                {/* 命中区严格等于单日日历槽宽，既填满相邻日间隙，又防止 >38 天长区间后绘制矩形遮挡前一天圆点。 */}
                <rect
                  fill="transparent"
                  height={plotHeight}
                  width={dayStepWidth}
                  x={x - dayStepWidth / 2}
                  y={PADDING_TOP}
                />
                <circle className="fill-primary" cx={x} cy={yAt(row.total_input_tokens)} r={isSelected ? "5.5" : "4"} />
                <circle className="fill-warning" cx={x} cy={yAt(row.output_tokens)} r={isSelected ? "5.5" : "4"} />
              </g>
            );
          })}
          {rows.map((row, index) => (
            visibleLabelIndices.has(index) ? (
              <text
                className="fill-muted-foreground text-[10px]"
                key={row.date}
                textAnchor="middle"
                x={xAt(row)}
                y={VIEW_HEIGHT - 12}
              >
                {row.date.slice(5)}
              </text>
            ) : null
          ))}
        </svg>
      </CardContent>
    </Card>
  );
}

/** 把连续日期组成折线段，避免跨过缺失日期直接连线。 */
function consecutiveDateSegments(
  rows: BackgroundAgentUsageByDay[]
): BackgroundAgentUsageByDay[][] {
  const segments: BackgroundAgentUsageByDay[][] = [];
  for (const row of rows) {
    const currentSegment = segments.at(-1);
    const previousRow = currentSegment?.at(-1);
    if (
      currentSegment === undefined ||
      previousRow === undefined ||
      usageDateOrdinal(row.date) !== usageDateOrdinal(previousRow.date) + 1
    ) {
      segments.push([row]);
      continue;
    }
    currentSegment.push(row);
  }
  return segments;
}

/**
 * 按实际横坐标间距挑选不互相叠字的 X 轴日期标签索引，优先保留末日标签。
 */
function selectNonOverlappingLabelIndices(
  rows: BackgroundAgentUsageByDay[],
  xAt: (row: BackgroundAgentUsageByDay) => number
): Set<number> {
  const selected = new Set<number>();
  if (rows.length === 0) {
    return selected;
  }
  const lastIndex = rows.length - 1;
  selected.add(lastIndex);
  if (rows.length === 1) {
    return selected;
  }

  const labelStep = Math.max(1, Math.ceil(rows.length / 6));
  const lastX = xAt(rows[lastIndex]);
  let previousPlacedX = Number.NEGATIVE_INFINITY;

  for (let index = 0; index < lastIndex; index += 1) {
    if (index !== 0 && index % labelStep !== 0) {
      continue;
    }
    const candidateX = xAt(rows[index]);
    if (
      candidateX - previousPlacedX >= MIN_X_AXIS_LABEL_GAP &&
      lastX - candidateX >= MIN_X_AXIS_LABEL_GAP
    ) {
      selected.add(index);
      previousPlacedX = candidateX;
    }
  }
  return selected;
}
