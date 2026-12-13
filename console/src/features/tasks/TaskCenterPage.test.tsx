// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TaskCenterPage } from "./TaskCenterPage";

class FakeWebSocket {
  addEventListener(): void {}
  close(): void {}
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("TaskCenterPage", () => {
  it("在执行任务页签同时实时展示定时提醒页签的响铃计数徽标，并支持键盘切换页签", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/timed-reminders")) {
        return new Response(
          JSON.stringify({
            runtime_id: "00000000-0000-4000-8000-0000000000aa",
            revision: 2,
            active: [
              {
                reminder_id: "123e4567-e89b-42d3-a456-426614174010",
                content: "该开站会了",
                state: "ringing",
                trigger_at: "2026-09-04T15:00:00+08:00",
                created_at: "2026-09-04T10:00:00+08:00",
                updated_at: "2026-09-04T15:00:00+08:00",
                finished_at: null,
                ring_count: 1,
                next_ring_at: "2026-09-04T15:01:00+08:00",
                finish_reason: null,
                can_modify: false,
                can_cancel: false,
                can_dismiss: true
              }
            ],
            recent: []
          }),
          { headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(
        JSON.stringify({
          revision: 1,
          runtime_id: "00000000-0000-4000-8000-0000000000aa",
          active: [
            {
              activity_id: "123e4567-e89b-42d3-a456-426614174000",
              kind: "background_agent",
              type_label: "后台工作",
              status: "running",
              goal_summary: "整理会议纪要",
              failure_summary: null,
              stage_code: "processing",
              stage_label: "分析与处理",
              started_at: "2026-09-04T10:00:00+08:00",
              updated_at: "2026-09-04T10:00:05+08:00",
              finished_at: null,
              can_cancel: true
            }
          ],
          recent: []
        }),
        { headers: { "Content-Type": "application/json" } }
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("WebSocket", FakeWebSocket);
    const onNavigateTaskView = vi.fn();

    render(
      <TaskCenterPage
        activityId={null}
        baseUrl="http://127.0.0.1:8765"
        onNavigateActivity={vi.fn()}
        onNavigateTaskView={onNavigateTaskView}
        taskView="activities"
      />
    );

    expect(await screen.findByText("整理会议纪要")).toBeTruthy();
    const activityTab = screen.getByRole("tab", { name: "执行任务" });
    const reminderTab = screen.getByRole("tab", { name: "定时提醒" });
    // 停留在执行任务页签时，不仅能看到本页签活跃数，还能跨页签实时看到定时提醒的响铃告警徽标。
    await waitFor(() => {
      expect(activityTab.textContent).toContain("1");
      expect(reminderTab.textContent).toContain("响铃 1");
    });
    expect(reminderTab.getAttribute("aria-describedby")).toBe("task-tab-badge-reminders");

    fireEvent.keyDown(activityTab, { key: "ArrowRight" });
    expect(onNavigateTaskView).toHaveBeenCalledWith("reminders");
  });

  it("在定时提醒页签有响铃提醒时优先展示响铃计数徽标", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/console/activities")) {
        return new Response(
          JSON.stringify({
            revision: 1,
            runtime_id: "00000000-0000-4000-8000-0000000000aa",
            active: [],
            recent: []
          }),
          { headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(
        JSON.stringify({
          runtime_id: "00000000-0000-4000-8000-0000000000aa",
          revision: 2,
          active: [
            {
              reminder_id: "123e4567-e89b-42d3-a456-426614174010",
              content: "该开站会了",
              state: "ringing",
              trigger_at: "2026-09-04T15:00:00+08:00",
              created_at: "2026-09-04T10:00:00+08:00",
              updated_at: "2026-09-04T15:00:00+08:00",
              finished_at: null,
              ring_count: 1,
              next_ring_at: "2026-09-04T15:01:00+08:00",
              finish_reason: null,
              can_modify: false,
              can_cancel: false,
              can_dismiss: true
            }
          ],
          recent: []
        }),
        { headers: { "Content-Type": "application/json" } }
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("WebSocket", FakeWebSocket);

    render(
      <TaskCenterPage
        activityId={null}
        baseUrl="http://127.0.0.1:8765"
        onNavigateActivity={vi.fn()}
        onNavigateTaskView={vi.fn()}
        taskView="reminders"
      />
    );

    expect(await screen.findByText("该开站会了")).toBeTruthy();
    const reminderTab = screen.getByRole("tab", { name: "定时提醒" });
    // 等待提醒子视图同步响铃数量到父级页签徽标后再断言。
    await waitFor(() => {
      expect(reminderTab.textContent).toContain("响铃 1");
    });
  });
});
