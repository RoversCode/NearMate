// @vitest-environment jsdom

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { BackgroundAgentUsageByDay } from "@/api/contracts/backgroundAgentUsage";
import { UsageDailyTrend } from "./UsageDailyTrend";


describe("usage daily trend", () => {
  it("按真实日期定位、不跨缺失日期连线，并支持聚焦查看单日精确数值", () => {
    const view = render(
      <UsageDailyTrend
        fromDate="2026-08-01"
        rows={[
          usageRow("2026-08-01", 100),
          usageRow("2026-08-02", 80),
          usageRow("2026-08-04", 60)
        ]}
        toDate="2026-08-04"
      />
    );

    const polylines = view.container.querySelectorAll("polyline");
    const circles = view.container.querySelectorAll("circle.fill-primary");

    expect(polylines).toHaveLength(2);
    expect(polylines[0].getAttribute("points")?.split(" ")).toHaveLength(2);
    expect(Number(circles[2].getAttribute("cx"))).toBeGreaterThan(
      Number(circles[1].getAttribute("cx"))
    );

    fireEvent.focus(screen.getByRole("button", { name: /2026-08-02/ }));
    expect(screen.getByText(/2026-08-02 · 总输入 80 · 输出 10/)).toBeTruthy();
  });

  it("单日统计继续显示输入和输出数据点", () => {
    const view = render(
      <UsageDailyTrend
        fromDate="2026-08-02"
        rows={[usageRow("2026-08-02", 100)]}
        toDate="2026-08-02"
      />
    );

    expect(view.container.querySelectorAll("polyline")).toHaveLength(0);
    expect(view.container.querySelectorAll("circle")).toHaveLength(2);
  });

  it("超 38 天长区间命中框不越过单日槽宽互相遮挡，且密集末端 X 轴日期标签不互相叠字", () => {
    const denseRows = Array.from({ length: 27 }, (_, index) =>
      usageRow(`2026-08-${String(index + 1).padStart(2, "0")}`, 100 + index)
    );
    const thirtyDayView = render(
      <UsageDailyTrend fromDate="2026-08-01" rows={denseRows} toDate="2026-08-30" />
    );
    const labelXs = Array.from(thirtyDayView.container.querySelectorAll("svg > text"))
      .map(node => Number(node.getAttribute("x")));
    for (let index = 1; index < labelXs.length; index += 1) {
      expect(labelXs[index] - labelXs[index - 1]).toBeGreaterThanOrEqual(44);
    }
    thirtyDayView.unmount();

    const ninetyDayView = render(
      <UsageDailyTrend
        fromDate="2026-06-01"
        rows={[usageRow("2026-08-01", 100), usageRow("2026-08-02", 120)]}
        toDate="2026-08-29"
      />
    );
    const rects = Array.from(ninetyDayView.container.querySelectorAll("svg rect"));
    const firstRight = Number(rects[0].getAttribute("x")) + Number(rects[0].getAttribute("width"));
    const secondLeft = Number(rects[1].getAttribute("x"));
    expect(secondLeft).toBeCloseTo(firstRight, 5);
  });
});


function usageRow(date: string, totalInputTokens: number): BackgroundAgentUsageByDay {
  // 固定其它统计字段，让测试只关注日期间距和连线行为。

  return {
    date,
    task_count: 1,
    complete_task_count: 1,
    incomplete_task_count: 0,
    non_cached_input_tokens: totalInputTokens,
    cache_creation_input_tokens: 0,
    cache_read_input_tokens: 0,
    total_input_tokens: totalInputTokens,
    output_tokens: 10,
    cache_hit_tokens: 0,
    cache_hit_rate: 0,
    reference_cost_usd: null,
    reference_cost_task_count: 0
  };
}
