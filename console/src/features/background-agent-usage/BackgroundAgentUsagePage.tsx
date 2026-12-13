import { useEffect, useMemo, useState } from "react";
import { RefreshCw } from "lucide-react";

import type { BackgroundAgentUsageResponse } from "@/api/contracts/backgroundAgentUsage";
import { fetchBackgroundAgentUsage } from "@/api/services/backgroundAgentUsage";
import { EmptyState } from "@/components/layout/EmptyState";
import { PageHeader } from "@/components/layout/PageHeader";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Input } from "@/components/ui/input";
import { UsageByModelTable } from "./UsageByModelTable";
import { UsageDailyTrend } from "./UsageDailyTrend";
import { UsageSummaryCards } from "./UsageSummaryCards";
import {
  isCompleteBoundedUsageDate,
  presetUsageDateRange,
  validateUsageDateRange,
  type UsageDateRange,
  type UsageRangePreset
} from "./usageDateRange";
import { useCurrentLocalDate } from "./useCurrentLocalDate";

type RequestState = "loading" | "ready" | "failed";

/**
 * 按需加载并展示后台工作长期用量。
 *
 * Args:
 *   baseUrl: Backend 同源根地址。
 *
 * Returns:
 *   日期筛选、总览、模型表和每日趋势组成的独立页面；切范围保留旧报表不闪烁。
 */
export function BackgroundAgentUsagePage({ baseUrl }: { baseUrl: string }): JSX.Element {
  const [preset, setPreset] = useState<UsageRangePreset>("today");
  const [dateRange, setDateRange] = useState<UsageDateRange>(() =>
    presetUsageDateRange("today")
  );
  const [requestState, setRequestState] = useState<RequestState>("loading");
  const [report, setReport] = useState<BackgroundAgentUsageResponse | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [retrySequence, setRetrySequence] = useState(0);
  const currentLocalDate = useCurrentLocalDate();
  const validatedRange = useMemo(() => {
    try {
      return { value: validateUsageDateRange(dateRange, currentLocalDate), error: null };
    } catch (error) {
      return {
        value: null,
        error: error instanceof Error ? error.message : "日期范围不合法"
      };
    }
  }, [currentLocalDate, dateRange]);

  useEffect(() => {
    if (preset === "custom") {
      return;
    }
    setDateRange(presetUsageDateRange(preset));
  }, [currentLocalDate, preset]);

  useEffect(() => {
    // 仅在日期本身非法时给出行内校验提示，保留已有报表并不触发无意义请求。
    if (validatedRange.value === null) {
      return;
    }
    const controller = new AbortController();
    let isCurrentRequest = true;
    setRequestState("loading");
    setErrorMessage(null);

    void fetchBackgroundAgentUsage(
      baseUrl,
      validatedRange.value,
      controller.signal
    ).then(
      payload => {
        if (!isCurrentRequest) {
          return;
        }
        setReport(payload);
        setRequestState("ready");
      },
      error => {
        if (!isCurrentRequest || (error instanceof DOMException && error.name === "AbortError")) {
          return;
        }
        setRequestState("failed");
        setErrorMessage(error instanceof Error ? error.message : "读取后台工作用量失败");
      }
    );

    // 日期变化或离开页面时立即取消旧请求，旧响应没有机会覆盖新筛选结果。
    return () => {
      isCurrentRequest = false;
      controller.abort();
    };
  }, [baseUrl, retrySequence, validatedRange.value?.fromDate, validatedRange.value?.toDate]);

  const applyPreset = (nextPreset: Exclude<UsageRangePreset, "custom">): void => {
    const nextRange = presetUsageDateRange(nextPreset);
    setPreset(nextPreset);
    setDateRange(nextRange);
    if (nextRange.fromDate === dateRange.fromDate && nextRange.toDate === dateRange.toDate) {
      setRetrySequence(value => value + 1);
    }
  };

  /**
   * 更新自定义起止日期；仅在双端均为完整合法年份且不晚于今天时才自动顺延对齐，
   * 避免键盘输入年份首键（如 0002-MM-DD）把开始日期误改写，或把结束日期推过今天上界。
   */
  const updateDate = (field: keyof UsageDateRange, value: string): void => {
    setPreset("custom");
    setDateRange(current => {
      const next = { ...current, [field]: value };
      if (
        isCompleteBoundedUsageDate(next.fromDate, currentLocalDate) &&
        isCompleteBoundedUsageDate(next.toDate, currentLocalDate) &&
        next.toDate < next.fromDate
      ) {
        return field === "fromDate"
          ? { fromDate: next.fromDate, toDate: next.fromDate }
          : { fromDate: next.toDate, toDate: next.toDate };
      }
      return next;
    });
  };

  const isLoading = requestState === "loading" && validatedRange.value !== null;
  const isMultiDayReport = report !== null && report.from_date !== report.to_date;

  return (
    <section className="space-y-6">
      <PageHeader
        actions={
          <Button
            disabled={isLoading || validatedRange.value === null}
            onClick={() => setRetrySequence(value => value + 1)}
            size="sm"
            type="button"
            variant="outline"
          >
            <RefreshCw aria-hidden="true" className={isLoading ? "animate-spin" : undefined} />
            {isLoading ? "刷新中…" : "刷新"}
          </Button>
        }
        title="后台工作用量统计"
        description="Token 是权威口径；SDK 参考成本只用于观察，不代表真实账单或限额。"
      />

      <Card>
        <CardContent className="space-y-3 pt-6">
          <div className="flex flex-wrap items-end gap-3">
            <div aria-label="快捷时间范围" className="flex flex-wrap gap-2">
              <PresetButton active={preset === "today"} onClick={() => applyPreset("today")}>今天</PresetButton>
              <PresetButton active={preset === "last7Days"} onClick={() => applyPreset("last7Days")}>近 7 天</PresetButton>
              <PresetButton active={preset === "last30Days"} onClick={() => applyPreset("last30Days")}>近 30 天</PresetButton>
            </div>
            <label className="grid gap-1 text-xs font-medium text-muted-foreground">
              开始日期
              <Input
                aria-label="开始日期"
                className="w-40"
                max={currentLocalDate}
                onChange={event => updateDate("fromDate", event.target.value)}
                type="date"
                value={dateRange.fromDate}
              />
            </label>
            <label className="grid gap-1 text-xs font-medium text-muted-foreground">
              结束日期
              <Input
                aria-label="结束日期"
                className="w-40"
                max={currentLocalDate}
                onChange={event => updateDate("toDate", event.target.value)}
                type="date"
                value={dateRange.toDate}
              />
            </label>
          </div>
          {validatedRange.error !== null ? (
            <p className="text-xs font-medium text-destructive" role="alert">
              {validatedRange.error}
            </p>
          ) : null}
        </CardContent>
      </Card>

      {report === null && isLoading ? (
        <EmptyState>正在读取后台工作用量，请稍候。</EmptyState>
      ) : null}

      {requestState === "failed" && errorMessage !== null ? (
        <InlineBanner
          message={errorMessage}
          onRetry={() => setRetrySequence(value => value + 1)}
          tone="error"
        />
      ) : null}

      {report !== null ? (
        <div className={isLoading ? "space-y-6 opacity-70 transition-opacity" : "space-y-6"}>
          {report.summary.task_count === 0 ? (
            <EmptyState>所选时间范围内还没有后台工作用量。</EmptyState>
          ) : (
            <>
              <UsageSummaryCards summary={report.summary} />
              <UsageByModelTable rows={report.by_model} />
              {isMultiDayReport ? (
                <UsageDailyTrend
                  fromDate={report.from_date}
                  rows={report.by_day}
                  toDate={report.to_date}
                />
              ) : null}
            </>
          )}
        </div>
      ) : null}
    </section>
  );
}

type PresetButtonProps = {
  active: boolean;
  onClick(): void;
  children: string;
};

/** 渲染一个具有明确选中态的时间预设按钮。 */
function PresetButton({ active, onClick, children }: PresetButtonProps): JSX.Element {
  return (
    <Button
      aria-pressed={active}
      onClick={onClick}
      size="sm"
      type="button"
      variant={active ? "secondary" : "outline"}
    >
      {children}
    </Button>
  );
}
