const MIN_COMPLETE_USAGE_YEAR = 2000;

export type UsageRangePreset = "today" | "last7Days" | "last30Days" | "custom";

export type UsageDateRange = {
  fromDate: string;
  toDate: string;
};

/**
 * 按 Backend 同机本地日期生成预设范围。
 *
 * Args:
 *   preset: 今天、近 7 天或近 30 天。
 *   now: 当前本地时间；测试可注入固定时间。
 *
 * Returns:
 *   包含首尾两天的日期输入值。
 */
export function presetUsageDateRange(
  preset: Exclude<UsageRangePreset, "custom">,
  now: Date = new Date()
): UsageDateRange {
  const dayCount = preset === "today" ? 1 : preset === "last7Days" ? 7 : 30;
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  start.setDate(start.getDate() - dayCount + 1);
  return {
    fromDate: formatLocalDate(start),
    toDate: formatLocalDate(now)
  };
}

/**
 * 校验日期输入并生成 API 直接使用的固化日期范围。
 *
 * Args:
 *   range: 用户选择的首日和末日。
 *   maxLocalDate: 可选的本机最大允许日期（YYYY-MM-DD），防止查询未来日期。
 *
 * Returns:
 *   已校验且包含首尾两天的日期字符串。
 *
 * Throws:
 *   日期格式非法、年份尚未输入完整、晚于今天或结束日早于开始日时抛出错误。
 */
export function validateUsageDateRange(
  range: UsageDateRange,
  maxLocalDate?: string
): UsageDateRange {
  parseLocalDate(range.fromDate);
  parseLocalDate(range.toDate);
  if (
    maxLocalDate !== undefined &&
    (range.fromDate > maxLocalDate || range.toDate > maxLocalDate)
  ) {
    throw new Error("查询日期不能晚于今天");
  }
  if (range.toDate < range.fromDate) {
    throw new Error("结束日期不能早于开始日期");
  }
  return { ...range };
}

/**
 * 判断单个日期字符串是否已经是年份完整且不超过上界的合法本地日期。
 *
 * Args:
 *   value: 待检查的 YYYY-MM-DD 字符串。
 *   maxLocalDate: 本机当前日期上界。
 *
 * Returns:
 *   年份 >= 2000、日历合法且不晚于上界时返回 true。
 */
export function isCompleteBoundedUsageDate(value: string, maxLocalDate: string): boolean {
  try {
    parseLocalDate(value);
    return value <= maxLocalDate;
  } catch {
    return false;
  }
}

/** 将 Date 格式化为本地日期输入使用的 YYYY-MM-DD。 */
export function formatLocalDate(value: Date): string {
  const year = String(value.getFullYear()).padStart(4, "0");
  const month = String(value.getMonth() + 1).padStart(2, "0");
  const day = String(value.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

/** 返回当前时刻到下一个本地自然日的毫秒数。 */
export function millisecondsUntilNextLocalDate(now: Date = new Date()): number {
  const nextDate = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  return Math.max(1, nextDate.getTime() - now.getTime());
}

/** 把日期转换成不受浏览器当前时区影响的日历序号。 */
export function usageDateOrdinal(value: string): number {
  const parsed = parseLocalDate(value);
  return Math.floor(
    Date.UTC(parsed.getFullYear(), parsed.getMonth(), parsed.getDate()) /
      (24 * 60 * 60 * 1000)
  );
}

/** 按本地时区严格解析 YYYY-MM-DD，避免浏览器把日期当成 UTC 或把两位数年份映射到 19xx。 */
function parseLocalDate(value: string): Date {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (match === null) {
    throw new Error("日期格式必须是 YYYY-MM-DD");
  }
  const year = Number(match[1]);
  if (year < MIN_COMPLETE_USAGE_YEAR) {
    throw new Error(`请输入完整的四位年份（${MIN_COMPLETE_USAGE_YEAR} 年及以后）`);
  }
  const parsed = new Date(year, Number(match[2]) - 1, Number(match[3]));
  parsed.setFullYear(year);
  if (formatLocalDate(parsed) !== value) {
    throw new Error("日期不存在");
  }
  return parsed;
}
