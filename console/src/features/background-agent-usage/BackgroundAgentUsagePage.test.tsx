// @vitest-environment jsdom

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { BackgroundAgentUsagePage } from "./BackgroundAgentUsagePage";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("background agent usage page", () => {
  it("默认查询今天隐藏单日趋势图，切至多日范围展示趋势并保留旧报表不闪烁", async () => {
    const pendingRange = new Promise<Response>(() => undefined);
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(createUsagePayload()))
      .mockResolvedValueOnce(jsonResponse(createMultiDayUsagePayload()))
      .mockImplementationOnce(() => pendingRange);
    vi.stubGlobal("fetch", fetchMock);

    const view = render(
      <BackgroundAgentUsagePage baseUrl="http://127.0.0.1:8765" />
    );

    expect(await screen.findByText("$0.1250")).toBeTruthy();
    expect(screen.getByText("deepseek-v4-pro")).toBeTruthy();
    expect(screen.getByText(/SDK 参考成本仅覆盖 1 \/ 2 项任务/)).toBeTruthy();
    // 单日区间不画孤点折线图。
    expect(screen.queryByRole("img", { name: "每日后台工作输入和输出 Token 趋势" })).toBeNull();

    const requestUrl = new URL(fetchMock.mock.calls[0][0].toString());
    const today = new Date();
    const expectedDate = [
      today.getFullYear(),
      String(today.getMonth() + 1).padStart(2, "0"),
      String(today.getDate()).padStart(2, "0")
    ].join("-");
    expect(requestUrl.searchParams.get("from_date")).toBe(expectedDate);
    expect(requestUrl.searchParams.get("to_date")).toBe(expectedDate);

    // 切换到近 7 天多日范围，展示折线图与本机日期说明。
    fireEvent.click(screen.getByRole("button", { name: "近 7 天" }));
    expect(await screen.findByRole("img", { name: "每日后台工作输入和输出 Token 趋势" })).toBeTruthy();
    expect(view.container.querySelectorAll("svg circle")).toHaveLength(4);
    expect(screen.getByText("所有用量归入任务终态发生的本机日期。")).toBeTruthy();

    // 切到近 30 天等待加载时保留上一份报表不回退空态。
    fireEvent.click(screen.getByRole("button", { name: "近 30 天" }));
    expect(screen.getByText("deepseek-v4-pro")).toBeTruthy();
    expect(screen.queryByText("正在读取后台工作用量，请稍候。")).toBeNull();
  });

  it("0 任务隐藏全零汇总卡片，自定义区间倒挂自动顺延且支持手动刷新", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(createEmptyUsagePayload()))
      .mockResolvedValueOnce(jsonResponse(createUsagePayload()))
      .mockResolvedValueOnce(jsonResponse(createUsagePayload()));
    vi.stubGlobal("fetch", fetchMock);

    render(<BackgroundAgentUsagePage baseUrl="http://127.0.0.1:8765" />);
    expect(await screen.findByText("所选时间范围内还没有后台工作用量。")).toBeTruthy();
    expect(screen.queryByText("SDK 参考成本")).toBeNull();

    // 手动刷新重新拉取当前日期。
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    expect(await screen.findByText("$0.1250")).toBeTruthy();

    // 结束日期早于开始日期时自动顺延开始日期对齐，不清空报表也不弹无用重试框。
    fireEvent.change(screen.getByLabelText("结束日期"), { target: { value: "2026-07-01" } });
    expect((screen.getByLabelText("开始日期") as HTMLInputElement).value).toBe("2026-07-01");
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
  });

  it("切换时间范围时取消过期请求", async () => {
    const pendingResponse = new Promise<Response>(() => undefined);
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(() => pendingResponse)
      .mockImplementationOnce(async () => jsonResponse(createEmptyUsagePayload()));
    vi.stubGlobal("fetch", fetchMock);

    render(<BackgroundAgentUsagePage baseUrl="http://127.0.0.1:8765" />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const firstSignal = (fetchMock.mock.calls[0][1] as RequestInit).signal;

    fireEvent.click(screen.getByRole("button", { name: "近 7 天" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(firstSignal?.aborted).toBe(true);
    expect(await screen.findByText("所选时间范围内还没有后台工作用量。")).toBeTruthy();
  });

  it("展示查询错误并允许重试", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response("", { status: 503 }))
      .mockResolvedValueOnce(jsonResponse(createEmptyUsagePayload()));
    vi.stubGlobal("fetch", fetchMock);

    render(<BackgroundAgentUsagePage baseUrl="http://127.0.0.1:8765" />);

    expect(await screen.findByText("读取后台工作用量失败：HTTP 503")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    expect(await screen.findByText("所选时间范围内还没有后台工作用量。")).toBeTruthy();
  });

  it("跨午夜后自动滚动今天并重新查询", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(2026, 7, 2, 23, 59, 59, 500));
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) =>
        jsonResponse(createEmptyUsagePayload())
    );
    vi.stubGlobal("fetch", fetchMock);

    render(<BackgroundAgentUsagePage baseUrl="http://127.0.0.1:8765" />);
    await act(async () => Promise.resolve());

    expect(new URL(fetchMock.mock.calls[0][0].toString()).searchParams.get("from_date")).toBe(
      "2026-08-02"
    );

    await act(async () => {
      vi.advanceTimersByTime(500);
      await Promise.resolve();
    });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(new URL(fetchMock.mock.calls[1][0].toString()).searchParams.get("from_date")).toBe(
      "2026-08-03"
    );
  });

  it("跨午夜后保持自定义日期不变", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(2026, 7, 2, 23, 59, 59, 500));
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) =>
        jsonResponse(createEmptyUsagePayload())
    );
    vi.stubGlobal("fetch", fetchMock);
    render(<BackgroundAgentUsagePage baseUrl="http://127.0.0.1:8765" />);
    await act(async () => Promise.resolve());

    fireEvent.change(screen.getByLabelText("开始日期"), {
      target: { value: "2026-07-01" }
    });
    await act(async () => Promise.resolve());
    const callsBeforeMidnight = fetchMock.mock.calls.length;

    await act(async () => {
      vi.advanceTimersByTime(500);
      await Promise.resolve();
    });

    expect(fetchMock).toHaveBeenCalledTimes(callsBeforeMidnight);
    expect((screen.getByLabelText("开始日期") as HTMLInputElement).value).toBe("2026-07-01");
  });

  it("系统休眠跨日后在窗口恢复焦点时重新校准", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(2026, 7, 2, 12));
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) =>
        jsonResponse(createEmptyUsagePayload())
    );
    vi.stubGlobal("fetch", fetchMock);
    render(<BackgroundAgentUsagePage baseUrl="http://127.0.0.1:8765" />);
    await act(async () => Promise.resolve());

    vi.setSystemTime(new Date(2026, 7, 3, 12));
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
      await Promise.resolve();
    });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(new URL(fetchMock.mock.calls[1][0].toString()).searchParams.get("from_date")).toBe(
      "2026-08-03"
    );
  });

  it("键盘逐位输入结束日期年份时不会把开始日期篡改为 0002-MM-DD，且禁止顺延跨过今天上界", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(2026, 7, 15, 12));
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) =>
        jsonResponse(createEmptyUsagePayload())
    );
    vi.stubGlobal("fetch", fetchMock);
    render(<BackgroundAgentUsagePage baseUrl="http://127.0.0.1:8765" />);
    await act(async () => Promise.resolve());

    const startInput = screen.getByLabelText("开始日期") as HTMLInputElement;
    const endInput = screen.getByLabelText("结束日期") as HTMLInputElement;

    fireEvent.change(startInput, { target: { value: "2026-08-10" } });
    await act(async () => Promise.resolve());
    const callsBeforeTypingYear = fetchMock.mock.calls.length;

    // 模拟原生 date 输入年份首键产生 0002-08-15 中间值，开始日期严禁被改写且不得发无效请求。
    fireEvent.change(endInput, { target: { value: "0002-08-15" } });
    expect(startInput.value).toBe("2026-08-10");
    expect(fetchMock).toHaveBeenCalledTimes(callsBeforeTypingYear);

    // 输完完整年份 2026-08-12 后正常保留原开始日期并发起一次合法查询。
    fireEvent.change(endInput, { target: { value: "2026-08-12" } });
    await act(async () => Promise.resolve());
    expect(startInput.value).toBe("2026-08-10");
    expect(fetchMock).toHaveBeenCalledTimes(callsBeforeTypingYear + 1);

    // 键盘强行在开始日期填入未来日期时，不得把结束日期顺延推过今天，且阻断请求并报错。
    fireEvent.change(startInput, { target: { value: "2027-01-01" } });
    await act(async () => Promise.resolve());
    expect(endInput.value).toBe("2026-08-12");
    expect(screen.getByRole("alert").textContent).toContain("查询日期不能晚于今天");
    expect(fetchMock).toHaveBeenCalledTimes(callsBeforeTypingYear + 1);
  });
});

function createUsagePayload() {
  const tokenMetrics = {
    non_cached_input_tokens: 100,
    cache_creation_input_tokens: 20,
    cache_read_input_tokens: 80,
    total_input_tokens: 200,
    output_tokens: 50,
    cache_hit_tokens: 80,
    cache_hit_rate: 0.4
  };
  return {
    from_date: "2026-08-02",
    to_date: "2026-08-02",
    summary: {
      ...tokenMetrics,
      task_count: 2,
      complete_task_count: 1,
      incomplete_task_count: 1,
      reference_cost_usd: 0.125,
      reference_cost_task_count: 1
    },
    by_model: [
      {
        model: "deepseek-v4-pro",
        ...tokenMetrics,
        task_count: 2,
        complete_task_count: 1,
        incomplete_task_count: 1
      }
    ],
    by_day: [
      {
        date: "2026-08-02",
        ...tokenMetrics,
        task_count: 2,
        complete_task_count: 1,
        incomplete_task_count: 1,
        reference_cost_usd: 0.125,
        reference_cost_task_count: 1
      }
    ]
  };
}

function createMultiDayUsagePayload() {
  const base = createUsagePayload();
  const dayOne = {
    date: "2026-08-01",
    non_cached_input_tokens: 50,
    cache_creation_input_tokens: 10,
    cache_read_input_tokens: 40,
    total_input_tokens: 100,
    output_tokens: 25,
    cache_hit_tokens: 40,
    cache_hit_rate: 0.4,
    task_count: 1,
    complete_task_count: 1,
    incomplete_task_count: 0,
    reference_cost_usd: 0.125,
    reference_cost_task_count: 1
  };
  const dayTwo = {
    ...dayOne,
    date: "2026-08-02",
    complete_task_count: 0,
    incomplete_task_count: 1,
    reference_cost_usd: null,
    reference_cost_task_count: 0
  };
  return {
    ...base,
    from_date: "2026-08-01",
    to_date: "2026-08-02",
    by_day: [dayOne, dayTwo]
  };
}

function createEmptyUsagePayload() {
  const tokenMetrics = {
    non_cached_input_tokens: 0,
    cache_creation_input_tokens: 0,
    cache_read_input_tokens: 0,
    total_input_tokens: 0,
    output_tokens: 0,
    cache_hit_tokens: 0,
    cache_hit_rate: null
  };
  return {
    from_date: "2026-08-02",
    to_date: "2026-08-02",
    summary: {
      ...tokenMetrics,
      task_count: 0,
      complete_task_count: 0,
      incomplete_task_count: 0,
      reference_cost_usd: null,
      reference_cost_task_count: 0
    },
    by_model: [],
    by_day: []
  };
}

function jsonResponse(payload: object): Response {
  return new Response(JSON.stringify(payload), {
    headers: { "Content-Type": "application/json" }
  });
}
