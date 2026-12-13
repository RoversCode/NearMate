import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Check, Copy, RefreshCw, Search } from "lucide-react";

import { EmptyState } from "@/components/layout/EmptyState";
import { PageHeader } from "@/components/layout/PageHeader";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { parseLogRows, type LogRow } from "../../api/contracts/records";
import { readHttpErrorDetail } from "../../api/httpClient";

const AUTO_REFRESH_INTERVAL_MS = 3000;
const LOG_LIMIT_OPTIONS = [100, 500] as const;
type LogLimit = (typeof LOG_LIMIT_OPTIONS)[number];

const EVENT_LABEL_BY_EXACT: Record<string, string> = {
  "activities.snapshot_changed": "任务状态更新",
  "reminders.snapshot_changed": "定时提醒更新",
  "settings.changed": "设置已保存",
  "settings.shortcut_status_changed": "快捷键状态更新",
  "bootstrap.status_changed": "初始化状态变化",
  "audio.devices_apply_result": "音频设备应用结果",
  "audio.started": "音频开始",
  "audio.stopped": "音频结束"
};

const EVENT_LABEL_BY_PREFIX: Array<[string, string]> = [
  ["activities.", "任务事件"],
  ["reminders.", "定时提醒"],
  ["settings.", "设置"],
  ["bootstrap.", "初始化"],
  ["runtime.", "运行时"],
  ["audio.", "音频"],
  ["assistant.", "助手输出"],
  ["user.", "用户输入"],
  ["streamvox.", "语音与音色"],
  ["tts.", "语音合成"],
  ["background_agent.", "后台工作"],
  ["materials.", "材料"]
];

type LogRecordsPageProps = {
  rows: LogRow[];
  baseUrl?: string;
};

/**
 * 渲染本次运行日志页，支持进入时按需拉取、手动/自动刷新、事件筛选与一键复制。
 *
 * Args:
 *   rows: 控制台首屏携带的初始日志快照，用于首帧即时展示并兼容纯展示单测。
 *   baseUrl: 可选控制面根地址，缺省取当前同源地址。
 *
 * Returns:
 *   可刷新、可搜索、本地化时间与带中文事件标注的本次运行日志视图。
 */
export function LogRecordsPage({ rows, baseUrl }: LogRecordsPageProps): JSX.Element {
  const [liveRows, setLiveRows] = useState<LogRow[]>(rows);
  const hasFetchedRef = useRef(false);
  const [limit, setLimit] = useState<LogLimit>(100);
  const [query, setQuery] = useState("");
  const [selectedEventType, setSelectedEventType] = useState("all");
  const [autoRefresh, setAutoRefresh] = useState(false);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [batchCopyState, setBatchCopyState] = useState<"idle" | "copied" | "failed">("idle");
  const [rowCopyFeedback, setRowCopyFeedback] = useState<{ sequence: number; status: "copied" | "failed" } | null>(null);
  const requestRef = useRef<{ sequence: number; controller: AbortController; inFlight: boolean } | null>(null);
  const isInitialMountFetchRef = useRef(true);
  const batchCopyTimerRef = useRef<number | null>(null);
  const rowCopyTimerRef = useRef<number | null>(null);

  const resolvedBaseUrl = baseUrl ?? (typeof window !== "undefined" ? window.location.origin : "");

  useEffect(() => {
    // 尚未由本页接管拉取前，跟随父级首屏快照更新；本页拉取成功后以本页实时结果为准。
    if (!hasFetchedRef.current) {
      setLiveRows(rows);
    }
  }, [rows]);

  const fetchLatestLogs = useCallback(
    async (
      targetLimit: LogLimit,
      options?: { silentOnError?: boolean; skipIfInFlight?: boolean }
    ): Promise<void> => {
      if (!resolvedBaseUrl || typeof fetch !== "function") {
        return;
      }
      if (options?.skipIfInFlight && requestRef.current?.inFlight) {
        return;
      }
      requestRef.current?.controller.abort();
      const sequence = (requestRef.current?.sequence ?? 0) + 1;
      const controller = new AbortController();
      requestRef.current = { sequence, controller, inFlight: true };
      setIsRefreshing(true);

      try {
        const nextRows = await fetchRuntimeLogs(resolvedBaseUrl, targetLimit, controller.signal);
        if (controller.signal.aborted || requestRef.current?.sequence !== sequence) {
          return;
        }
        hasFetchedRef.current = true;
        setLiveRows(nextRows);
        setRefreshError(null);
      } catch (error) {
        if (
          controller.signal.aborted ||
          requestRef.current?.sequence !== sequence ||
          (error instanceof DOMException && error.name === "AbortError")
        ) {
          return;
        }
        if (!options?.silentOnError) {
          setRefreshError(error instanceof Error ? error.message : "读取运行日志失败");
        }
      } finally {
        if (requestRef.current?.sequence === sequence) {
          requestRef.current.inFlight = false;
          if (!controller.signal.aborted) {
            setIsRefreshing(false);
          }
        }
      }
    },
    [resolvedBaseUrl]
  );

  const shouldAutoFetchOnMount = baseUrl !== undefined;

  useEffect(() => {
    return () => {
      requestRef.current?.controller.abort();
      if (batchCopyTimerRef.current !== null) {
        window.clearTimeout(batchCopyTimerRef.current);
      }
      if (rowCopyTimerRef.current !== null) {
        window.clearTimeout(rowCopyTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    // 只有传入控制面地址时在挂载/切上限自动拉取；仅首次挂载且已有首屏快照时才静默降级，用户显式切换 500 条必须暴露错误。
    if (!shouldAutoFetchOnMount) {
      return;
    }
    const isFirstMount = isInitialMountFetchRef.current;
    isInitialMountFetchRef.current = false;
    void fetchLatestLogs(limit, { silentOnError: isFirstMount && rows.length > 0 });
  }, [fetchLatestLogs, limit, shouldAutoFetchOnMount]);

  useEffect(() => {
    if (!autoRefresh) {
      return;
    }
    let cancelled = false;
    let timerId: number | null = null;

    // 链式调度：必须等上一轮请求结算后再计 3 秒，防止慢网下固定 setInterval 每 3 秒自杀上一次请求造成活锁。
    const scheduleNextRefresh = (): void => {
      if (cancelled) {
        return;
      }
      timerId = window.setTimeout(async () => {
        if (cancelled) {
          return;
        }
        if (typeof document === "undefined" || document.visibilityState === "visible") {
          await fetchLatestLogs(limit, { skipIfInFlight: true });
        }
        scheduleNextRefresh();
      }, AUTO_REFRESH_INTERVAL_MS);
    };

    scheduleNextRefresh();
    return () => {
      cancelled = true;
      if (timerId !== null) {
        window.clearTimeout(timerId);
      }
    };
  }, [autoRefresh, fetchLatestLogs, limit]);

  const eventTypes = useMemo(() => {
    const types = new Set(liveRows.map((row) => row.event_type));
    // 自动刷新滑动窗口把当前筛选类型挤出时保留该选项，让页面稳定展示无匹配空态而不是突然倾泻全部日志。
    if (selectedEventType !== "all") {
      types.add(selectedEventType);
    }
    return Array.from(types).sort();
  }, [liveRows, selectedEventType]);

  const visibleRows = useMemo(() => {
    const normalizedQuery = query.trim().toLocaleLowerCase();
    return liveRows.filter((row) => {
      if (selectedEventType !== "all" && row.event_type !== selectedEventType) {
        return false;
      }
      if (!normalizedQuery) {
        return true;
      }
      const label = describeLogEventType(row.event_type) ?? "";
      return `${row.event_type} ${label} ${row.recorded_at} ${formatLogTimestamp(row.recorded_at)} ${JSON.stringify(row.payload)}`
        .toLocaleLowerCase()
        .includes(normalizedQuery);
    });
  }, [liveRows, query, selectedEventType]);

  async function handleCopyVisibleLogs(): Promise<void> {
    if (batchCopyTimerRef.current !== null) {
      window.clearTimeout(batchCopyTimerRef.current);
      batchCopyTimerRef.current = null;
    }
    try {
      const content = visibleRows
        .map((row) => `#${row.sequence} [${formatLogTimestamp(row.recorded_at)}] ${row.event_type}\n${JSON.stringify(row.payload, null, 2)}`)
        .join("\n\n");
      await navigator.clipboard.writeText(content);
      setBatchCopyState("copied");
      batchCopyTimerRef.current = window.setTimeout(() => {
        batchCopyTimerRef.current = null;
        setBatchCopyState("idle");
      }, 2000);
    } catch {
      setBatchCopyState("failed");
    }
  }

  async function handleCopyRowPayload(row: LogRow): Promise<void> {
    if (rowCopyTimerRef.current !== null) {
      window.clearTimeout(rowCopyTimerRef.current);
      rowCopyTimerRef.current = null;
    }
    try {
      await navigator.clipboard.writeText(JSON.stringify(row.payload, null, 2));
      setRowCopyFeedback({ sequence: row.sequence, status: "copied" });
      rowCopyTimerRef.current = window.setTimeout(() => {
        rowCopyTimerRef.current = null;
        setRowCopyFeedback((current) => (current?.sequence === row.sequence ? null : current));
      }, 2000);
    } catch {
      setRowCopyFeedback({ sequence: row.sequence, status: "failed" });
    }
  }

  const hasActiveFilters = query.trim().length > 0 || selectedEventType !== "all";

  return (
    <section className="space-y-6">
      <PageHeader
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-2 text-xs text-muted-foreground">
              <span>自动刷新</span>
              <Switch
                aria-label="自动刷新运行日志"
                checked={autoRefresh}
                onCheckedChange={setAutoRefresh}
              />
            </label>
            <Select
              aria-label="日志条数上限"
              className="w-32"
              onChange={(event) => {
                const nextLimit = Number(event.target.value);
                if (nextLimit === 100 || nextLimit === 500) {
                  setLimit(nextLimit);
                }
              }}
              value={String(limit)}
            >
              {LOG_LIMIT_OPTIONS.map((option) => (
                <option key={option} value={String(option)}>
                  最近 {option} 条
                </option>
              ))}
            </Select>
            <Button
              disabled={isRefreshing}
              onClick={() => void fetchLatestLogs(limit)}
              size="sm"
              type="button"
              variant="outline"
            >
              <RefreshCw aria-hidden="true" className={isRefreshing ? "animate-spin" : undefined} />
              {isRefreshing ? "刷新中…" : "刷新"}
            </Button>
            {visibleRows.length > 0 ? (
              <Button
                onClick={() => void handleCopyVisibleLogs()}
                size="sm"
                type="button"
                variant="outline"
              >
                {batchCopyState === "copied" ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
                {batchCopyState === "copied" ? "已复制日志" : "复制当前日志"}
              </Button>
            ) : null}
          </div>
        }
        description="仅保留当前应用进程中的结构化事件；应用重启后自动清空。"
        title="本次运行日志"
      />

      {refreshError !== null ? (
        <InlineBanner
          message={refreshError}
          onDismiss={() => setRefreshError(null)}
          onRetry={() => void fetchLatestLogs(limit)}
          tone="error"
        />
      ) : null}

      {batchCopyState === "failed" ? (
        <InlineBanner
          message="复制失败，请检查剪贴板权限或手动选择文本。"
          onDismiss={() => setBatchCopyState("idle")}
          tone="warning"
        />
      ) : null}

      {liveRows.length >= limit ? (
        <InlineBanner
          message={
            limit < 500
              ? `当前最多展示最近 ${limit} 条日志；如需排查更早记录，可切换至「最近 500 条」。`
              : "当前已达单页 500 条展示上限；如需排查更早记录，请查看本地日志文件。"
          }
          tone="info"
        />
      ) : null}

      {liveRows.length > 0 ? (
        <div className="flex flex-wrap items-center gap-3">
          <label className="relative min-w-0 flex-1">
            <Search aria-hidden="true" className="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              aria-label="搜索运行日志"
              className="pl-9"
              onChange={(event) => setQuery(event.target.value)}
              placeholder="搜索事件、中文标签、时间或内容"
              type="search"
              value={query}
            />
          </label>
          {eventTypes.length > 1 ? (
            <Select
              aria-label="按事件类型筛选"
              className="w-56"
              onChange={(event) => setSelectedEventType(event.target.value)}
              value={selectedEventType}
            >
              <option value="all">全部事件类型</option>
              {eventTypes.map((eventType) => {
                const label = describeLogEventType(eventType);
                return (
                  <option key={eventType} value={eventType}>
                    {label ? `${label} (${eventType})` : eventType}
                  </option>
                );
              })}
            </Select>
          ) : null}
          <span className="text-xs tabular-nums text-muted-foreground">
            {visibleRows.length} / {liveRows.length} 条
          </span>
        </div>
      ) : null}

      {liveRows.length === 0 ? (
        <EmptyState>本次运行暂无日志。</EmptyState>
      ) : visibleRows.length === 0 ? (
        <EmptyState>
          <p>没有匹配的日志。</p>
          {hasActiveFilters ? (
            <Button
              className="mt-3"
              onClick={() => {
                setQuery("");
                setSelectedEventType("all");
              }}
              type="button"
              variant="outline"
            >
              清空搜索
            </Button>
          ) : null}
        </EmptyState>
      ) : (
        <Card>
          <CardContent className="p-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>序号</TableHead>
                  <TableHead>时间</TableHead>
                  <TableHead>事件</TableHead>
                  <TableHead>载荷</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {visibleRows.map((row) => {
                  const humanLabel = describeLogEventType(row.event_type);
                  return (
                    <TableRow key={row.sequence}>
                      <TableCell className="font-mono text-xs text-muted-foreground">{row.sequence}</TableCell>
                      <TableCell
                        className="whitespace-nowrap font-mono text-xs text-muted-foreground"
                        title={row.recorded_at}
                      >
                        {formatLogTimestamp(row.recorded_at)}
                      </TableCell>
                      <TableCell>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {humanLabel !== null ? (
                            <span className="text-xs font-medium text-foreground">{humanLabel}</span>
                          ) : null}
                          <Badge className="font-mono font-normal" variant="secondary">
                            {row.event_type}
                          </Badge>
                        </div>
                      </TableCell>
                      <TableCell className="min-w-32 max-w-xl text-xs">
                        <details>
                          <summary className="cursor-pointer whitespace-nowrap py-1 text-muted-foreground hover:text-foreground">
                            查看载荷
                          </summary>
                          <div className="mt-2 space-y-2">
                            <div className="flex flex-wrap items-center justify-end gap-2">
                              {rowCopyFeedback?.sequence === row.sequence && rowCopyFeedback.status === "failed" ? (
                                <span className="text-xs text-destructive" role="alert">
                                  复制失败，请手动选择文本
                                </span>
                              ) : null}
                              <Button
                                onClick={() => void handleCopyRowPayload(row)}
                                size="sm"
                                type="button"
                                variant="ghost"
                              >
                                {rowCopyFeedback?.sequence === row.sequence && rowCopyFeedback.status === "copied" ? (
                                  <Check aria-hidden="true" />
                                ) : (
                                  <Copy aria-hidden="true" />
                                )}
                                {rowCopyFeedback?.sequence === row.sequence && rowCopyFeedback.status === "copied"
                                  ? "已复制"
                                  : "复制载荷"}
                              </Button>
                            </div>
                            <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-all rounded-md bg-muted/50 p-3 font-mono leading-relaxed">
                              {JSON.stringify(row.payload, null, 2)}
                            </pre>
                          </div>
                        </details>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}
    </section>
  );
}

/**
 * 向本地服务按需拉取指定上限的本次运行日志。
 *
 * Args:
 *   baseUrl: 控制面根地址。
 *   limit: 最多返回的最新日志条数（1..500）。
 *   signal: 取消过期请求的中止信号。
 *
 * Returns:
 *   通过契约校验的最新优先日志数组。
 */
async function fetchRuntimeLogs(baseUrl: string, limit: LogLimit, signal: AbortSignal): Promise<LogRow[]> {
  const normalizedBaseUrl = baseUrl.replace(/\/$/, "");
  const response = await fetch(`${normalizedBaseUrl}/api/console/logs?limit=${limit}`, { signal });
  if (!response.ok) {
    throw new Error(`读取运行日志失败：${await readHttpErrorDetail(response)}`);
  }
  return parseLogRows(await response.json());
}

/**
 * 将日志记录时间格式化为本地可读时间，非零毫秒保留三位小数便于排查顺序。
 *
 * Args:
 *   rawTimestamp: 后端返回的 ISO 时间戳。
 *
 * Returns:
 *   本地化时间文本；无法解析或仅含日期时原样保留。
 */
function formatLogTimestamp(rawTimestamp: string): string {
  if (!rawTimestamp.includes("T") && !rawTimestamp.includes(":")) {
    return rawTimestamp;
  }
  const timestampMs = Date.parse(rawTimestamp);
  if (!Number.isFinite(timestampMs)) {
    return rawTimestamp;
  }
  const date = new Date(timestampMs);
  const formatted = new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false
  }).format(date);
  const milliseconds = date.getMilliseconds();
  return milliseconds > 0 ? `${formatted}.${String(milliseconds).padStart(3, "0")}` : formatted;
}

/**
 * 为常见内部事件代码补充中文说明标签，未知事件返回 null 只展示原始代码。
 *
 * Args:
 *   eventType: 点分格式的内部事件类型名。
 *
 * Returns:
 *   用户可读的简短中文标注或 null。
 */
function describeLogEventType(eventType: string): string | null {
  if (eventType in EVENT_LABEL_BY_EXACT) {
    return EVENT_LABEL_BY_EXACT[eventType];
  }
  for (const [prefix, label] of EVENT_LABEL_BY_PREFIX) {
    if (eventType.startsWith(prefix)) {
      return label;
    }
  }
  return null;
}
