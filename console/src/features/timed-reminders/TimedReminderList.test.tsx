// @vitest-environment jsdom

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { TimedReminderSnapshot } from "../../api/contracts/timedReminders";
import { TimedReminderList } from "./TimedReminderList";

const REMINDER_ID = "123e4567-e89b-42d3-a456-426614174010";

describe("TimedReminderList", () => {
  it("显示共享时钟倒计时，并把行内修改和取消路由到提醒编号", async () => {
    const onUpdate = vi.fn(async () => true);
    const onCancel = vi.fn();
    const onDismiss = vi.fn();
    render(
      <TimedReminderList
        now={new Date("2026-09-04T14:30:00+08:00")}
        onCancel={onCancel}
        onDismiss={onDismiss}
        onUpdate={onUpdate}
        requestingIds={new Set()}
        snapshot={scheduledSnapshot()}
      />
    );

    expect(screen.getByText("00:30:00")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "修改" }));
    const contentInput = screen.getByLabelText("提醒内容");
    expect(contentInput.hasAttribute("maxlength")).toBe(false);
    fireEvent.change(contentInput, {
      target: { value: "😀".repeat(501) }
    });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    expect(screen.getByText("提醒内容不能超过五百个字符。")).toBeTruthy();
    expect(onUpdate).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("提醒内容"), {
      target: { value: "检查摄像头" }
    });
    fireEvent.change(screen.getByLabelText("提醒时间"), {
      target: { value: "2026-09-04T15:30:45" }
    });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));

    await waitFor(() => expect(onUpdate).toHaveBeenCalledWith(REMINDER_ID, {
      content: "检查摄像头",
      triggerAt: expect.stringMatching(/^2026-09-04T/)
    }));
    const row = (await screen.findByText("准备面试")).closest("tr") as HTMLTableRowElement;
    fireEvent.click(within(row).getByRole("button", { name: "取消" }));
    expect(onCancel).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认取消提醒" }));
    expect(onCancel).toHaveBeenCalledWith(REMINDER_ID);
  });

  it("把当前运行期全部响铃项作为一个批次关闭，并展示重响次数与倒计时", () => {
    const onDismiss = vi.fn();
    const snapshot = ringingSnapshot();
    const { rerender } = render(
      <TimedReminderList
        now={new Date("2026-09-04T15:00:05+08:00")}
        onCancel={vi.fn()}
        onDismiss={onDismiss}
        onUpdate={vi.fn(async () => true)}
        requestingIds={new Set([snapshot.active[0].reminder_id])}
        snapshot={snapshot}
      />
    );

    const ringingHeader = screen.getByRole("heading", { name: "正在提醒" }).parentElement;
    expect(ringingHeader).not.toBeNull();
    const dismissButton = within(ringingHeader as HTMLElement).getByRole(
      "button",
      { name: "处理中" }
    );
    expect(dismissButton.hasAttribute("disabled")).toBe(true);
    expect(screen.getAllByText("正在提醒")).toHaveLength(3);
    expect(screen.getAllByText(/第 1 \/ 3 次 · 00:00:55 后重响/)).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "取消" })).toBeNull();
    // 无等待中/历史项时不展示空卡片与无用操作列。
    expect(screen.queryByRole("heading", { name: "即将提醒" })).toBeNull();
    expect(screen.queryByRole("columnheader", { name: "操作" })).toBeNull();

    fireEvent.click(dismissButton);
    expect(onDismiss).not.toHaveBeenCalled();

    rerender(
      <TimedReminderList
        now={new Date("2026-09-04T15:00:05+08:00")}
        onCancel={vi.fn()}
        onDismiss={onDismiss}
        onUpdate={vi.fn(async () => true)}
        requestingIds={new Set()}
        snapshot={snapshot}
      />
    );
    fireEvent.click(within(ringingHeader as HTMLElement).getByRole(
      "button",
      { name: "全部知道了" }
    ));
    expect(onDismiss).toHaveBeenCalledWith(
      snapshot.runtime_id,
      snapshot.active.map(reminder => reminder.reminder_id)
    );
  });

  it("行内编辑拦截过去时间、支持 Esc 取消，并在编辑项到点进入响铃时给出提示", () => {
    const onUpdate = vi.fn(async () => true);
    const { rerender } = render(
      <TimedReminderList
        now={new Date("2026-09-04T14:30:00+08:00")}
        onCancel={vi.fn()}
        onDismiss={vi.fn()}
        onUpdate={onUpdate}
        requestingIds={new Set()}
        snapshot={scheduledSnapshot()}
      />
    );

    expect(screen.queryByRole("heading", { name: "正在提醒" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "修改" }));
    fireEvent.change(screen.getByLabelText("提醒时间"), { target: { value: "2026-09-04T14:00:00" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    expect(screen.getByText("提醒时间必须晚于当前时间。")).toBeTruthy();
    expect(onUpdate).not.toHaveBeenCalled();

    fireEvent.keyDown(screen.getByLabelText("提醒内容"), { key: "Escape" });
    expect(screen.queryByLabelText("提醒内容")).toBeNull();

    // 重新进入编辑后该提醒突然到点进入 ringing，应自动退出编辑并给轻提示。
    fireEvent.click(screen.getByRole("button", { name: "修改" }));
    rerender(
      <TimedReminderList
        now={new Date("2026-09-04T15:00:05+08:00")}
        onCancel={vi.fn()}
        onDismiss={vi.fn()}
        onUpdate={onUpdate}
        requestingIds={new Set()}
        snapshot={ringingSnapshot()}
      />
    );
    expect(screen.getByText("你正在编辑的提醒已到点开始提醒，已自动退出编辑。")).toBeTruthy();
  });

  it("浏览器省略整分 :00 秒只改文案时不误提交 trigger_at，且取消确认弹窗打开期间提醒到点响铃会自动收起弹窗", async () => {
    const onUpdate = vi.fn(async () => true);
    const onCancel = vi.fn();
    const { rerender } = render(
      <TimedReminderList
        now={new Date("2026-09-04T14:30:00+08:00")}
        onCancel={onCancel}
        onDismiss={vi.fn()}
        onUpdate={onUpdate}
        requestingIds={new Set()}
        snapshot={scheduledSnapshot()}
      />
    );

    // 模拟浏览器 datetime-local 将 15:00:00 规范化为无秒 16 位字符串 2026-09-04T15:00，仅改文案只发送 content。
    fireEvent.click(screen.getByRole("button", { name: "修改" }));
    fireEvent.change(screen.getByLabelText("提醒内容"), { target: { value: "只改提醒文案" } });
    fireEvent.change(screen.getByLabelText("提醒时间"), { target: { value: "2026-09-04T15:00" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() => expect(onUpdate).toHaveBeenCalledWith(REMINDER_ID, { content: "只改提醒文案" }));

    // 打开取消确认弹窗期间，提醒刚好到点进入 ringing，必须自动收起取消弹窗让用户可点击「全部知道了」。
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(screen.getByRole("dialog", { name: "取消这条定时提醒" })).toBeTruthy();
    rerender(
      <TimedReminderList
        now={new Date("2026-09-04T15:00:01+08:00")}
        onCancel={onCancel}
        onDismiss={vi.fn()}
        onUpdate={onUpdate}
        requestingIds={new Set()}
        snapshot={ringingSnapshot()}
      />
    );
    expect(screen.queryByRole("dialog", { name: "取消这条定时提醒" })).toBeNull();
    expect(screen.getByText(/你准备取消的提醒已到点开始提醒/)).toBeTruthy();
    expect(onCancel).not.toHaveBeenCalled();
  });
});

function scheduledSnapshot(): TimedReminderSnapshot {
  return {
    runtime_id: "00000000-0000-4000-8000-0000000000aa",
    revision: 1,
    active: [{
      reminder_id: REMINDER_ID,
      content: "准备面试",
      state: "scheduled",
      trigger_at: "2026-09-04T15:00:00+08:00",
      created_at: "2026-09-04T10:00:00+08:00",
      updated_at: "2026-09-04T10:00:00+08:00",
      finished_at: null,
      ring_count: 0,
      next_ring_at: null,
      finish_reason: null,
      can_modify: true,
      can_cancel: true,
      can_dismiss: false
    }],
    recent: []
  };
}

function ringingSnapshot(): TimedReminderSnapshot {
  const first = {
    ...scheduledSnapshot().active[0],
    state: "ringing" as const,
    updated_at: "2026-09-04T15:00:00+08:00",
    ring_count: 1,
    next_ring_at: "2026-09-04T15:01:00+08:00",
    can_modify: false,
    can_cancel: false,
    can_dismiss: true
  };
  return {
    runtime_id: scheduledSnapshot().runtime_id,
    revision: 2,
    active: [
      first,
      {
        ...first,
        reminder_id: "123e4567-e89b-42d3-a456-426614174011",
        content: "结束专注计时"
      }
    ],
    recent: []
  };
}
