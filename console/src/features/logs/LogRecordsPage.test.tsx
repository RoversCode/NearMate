// @vitest-environment jsdom

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LogRecordsPage } from "./LogRecordsPage";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("LogRecordsPage", () => {
  it("明确标注本次运行并格式化结构化 payload 与中文事件标注", () => {
    render(<LogRecordsPage rows={[{
      sequence: 9,
      event_type: "activities.snapshot_changed",
      payload: { revision: 4, active: [] },
      recorded_at: "2026-07-18T10:00:00+08:00"
    }]} />);

    expect(screen.getByRole("heading", { name: "本次运行日志" })).toBeTruthy();
    expect(screen.getByText("9")).toBeTruthy();
    expect(screen.getByText("任务状态更新")).toBeTruthy();
    expect(screen.getByText(/"revision": 4/)).toBeTruthy();
    expect(screen.queryByText("[object Object]")).toBeNull();
  });

  it("空日志隐藏搜索栏并说明会随应用重启清空", () => {
    render(<LogRecordsPage rows={[]} />);
    expect(screen.getByText("本次运行暂无日志。")).toBeTruthy();
    expect(screen.getByText(/应用重启后自动清空/)).toBeTruthy();
    expect(screen.queryByLabelText("搜索运行日志")).toBeNull();
  });

  it("搜索载荷、按事件类型筛选并可清空，日志详情默认收起", () => {
    render(<LogRecordsPage rows={[
      { sequence: 1, event_type: "audio.started", recorded_at: "2026-09-29", payload: { request: "voice-123" } },
      { sequence: 2, event_type: "settings.changed", recorded_at: "2026-09-29", payload: { revision: 2 } }
    ]} />);
    expect(document.querySelector("details")?.open).toBe(false);
    fireEvent.change(screen.getByLabelText("搜索运行日志"), { target: { value: "voice-123" } });
    expect(screen.getByText("audio.started")).toBeTruthy();
    expect(screen.queryByText("settings.changed")).toBeNull();
    fireEvent.change(screen.getByLabelText("搜索运行日志"), { target: { value: "missing" } });
    fireEvent.click(screen.getByRole("button", { name: "清空搜索" }));
    expect(screen.getByText("settings.changed")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("按事件类型筛选"), { target: { value: "settings.changed" } });
    expect(screen.queryByText("audio.started")).toBeNull();
    expect(screen.getByText("settings.changed")).toBeTruthy();
  });

  it("传入 baseUrl 后进入即按需拉取最新日志，支持手动刷新与 500 条上限切换", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify([
            { sequence: 10, event_type: "settings.changed", recorded_at: "2026-07-18T10:05:00+08:00", payload: { revision: 5 } }
          ]),
          { headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify([
            { sequence: 11, event_type: "activities.snapshot_changed", recorded_at: "2026-07-18T10:06:00+08:00", payload: { revision: 6 } }
          ]),
          { headers: { "Content-Type": "application/json" } }
        )
      );
    vi.stubGlobal("fetch", fetchMock);

    render(<LogRecordsPage baseUrl="http://127.0.0.1:8765" rows={[]} />);

    expect(await screen.findByText("10")).toBeTruthy();
    expect(String(fetchMock.mock.calls[0][0])).toContain("/api/console/logs?limit=100");

    fireEvent.change(screen.getByLabelText("日志条数上限"), { target: { value: "500" } });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(String(fetchMock.mock.calls[1][0])).toContain("/api/console/logs?limit=500");
    expect(await screen.findByText("11")).toBeTruthy();
  });

  it("首次静默拉取失败后手动切换到 500 条必须显式展示错误，且单行复制失败仅在行内提示不误挂重试拉取按钮", async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new Error("服务暂不可达"))
      .mockRejectedValueOnce(new Error("读取 500 条日志超时"));
    vi.stubGlobal("fetch", fetchMock);
    Object.assign(navigator, {
      clipboard: {
        writeText: vi.fn().mockRejectedValueOnce(new Error("Clipboard denied"))
      }
    });

    render(
      <LogRecordsPage
        baseUrl="http://127.0.0.1:8765"
        rows={[
          { sequence: 1, event_type: "settings.changed", recorded_at: "2026-07-18T10:00:00+08:00", payload: { revision: 1 } }
        ]}
      />
    );

    // 首次挂载有首屏 rows 时静默降级不报错。
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(screen.queryByText("服务暂不可达")).toBeNull();

    // 单行复制失败在当前行内就近提示，不借用顶部带「重试」拉取按钮的 refreshError。
    fireEvent.click(screen.getByRole("button", { name: "复制载荷" }));
    expect(await screen.findByText("复制失败，请手动选择文本")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "重试" })).toBeNull();

    // 用户显式切换上限到 500 条失败时，不得继续静默吞掉报错。
    fireEvent.change(screen.getByLabelText("日志条数上限"), { target: { value: "500" } });
    expect(await screen.findByText("读取 500 条日志超时")).toBeTruthy();
  });
});
