// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { it, expect, afterEach, vi } from "vitest";
import { parseBackendEvent } from "../types/backendEvents";
import { ReminderAdjustmentCard } from "./ReminderAdjustment";

const baseUrl = "http://localhost:8111/";
import { adjustment, reminder, id, stamp, snapshot } from "./adjustmentFixture";
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("accepts only a coherent reschedule in a control snapshot", () => {
  const event = (adjustment: unknown) =>
    parseBackendEvent({ type: "reminders.snapshot_changed", payload: { ...snapshot, adjustment } }).ok;
  expect(event(adjustment)).toBe(true);
  expect(event({ ...adjustment, reminder_id: id })).toBe(false);
  expect(event({ ...adjustment, new_trigger_at: stamp(18) })).toBe(false);
  expect(event({ ...adjustment, secret: "not allowed" })).toBe(false);
  expect(event({ ...adjustment, id: "" })).toBe(false);
  expect(event(null)).toBe(false);
});
it.each([
  ["同步调整", true],
  ["保留原提醒", false]
] as const)("shows both clocks, keeps offset and sends one decision via %s", async (label, accept) => {
  const api = vi
    .fn()
    .mockResolvedValue(
      Response.json({ reminder: accept ? { ...reminder, trigger_at: adjustment.new_trigger_at } : null })
    );
  vi.stubGlobal("fetch", api);
  render(<ReminderAdjustmentCard snapshot={snapshot} baseUrl={baseUrl} />);
  const card = screen.getByRole("region", { name: "同步提醒" });
  for (const word of ["项目会", "17:00", "18:00", "16:50", "17:50", "提前 10 分钟", "确认同步提醒"])
    expect(card.textContent).toContain(word);
  const button = screen.getByRole("button", { name: label });
  expect(api).not.toHaveBeenCalled();
  fireEvent.click(button);
  fireEvent.click(button);
  await waitFor(() => expect(button.isConnected).toBe(false));
  expect(api).toHaveBeenCalledTimes(1);
  expect(api.mock.calls[0][0]).toBe(baseUrl + "api/timed-reminders/adjustment");
  expect(api.mock.calls[0][1].method).toBe("POST");
  expect(JSON.parse(api.mock.calls[0][1].body)).toEqual({ id, accept });
});
it("never hides a date change and marks the runtime lifetime", () => {
  const moved = { ...adjustment, new_event_at: stamp(0, 5, 2), new_trigger_at: stamp(23, 55) };
  render(<ReminderAdjustmentCard snapshot={{ ...snapshot, adjustment: moved }} baseUrl={baseUrl} />);
  const body = document.body.textContent;
  expect(body).toContain("00:05");
  expect(body).toContain("23:55");
  expect(body).toContain("3月2日");
  expect(body).toContain("重启");
});
it("honors the interactive avatar hit test and stale identity", async () => {
  const api = vi.fn().mockResolvedValue(new Response("", { status: 409 }));
  vi.stubGlobal("fetch", api);
  const avatar = { petBounds: { x: 45, y: 180, width: 156, height: 195 }, anchor: { x: 0.5, y: 0.2 } };
  render(<ReminderAdjustmentCard avatar={avatar} snapshot={snapshot} baseUrl={baseUrl} />);
  expect(screen.getByRole("region", { name: "同步提醒" }).dataset.avatarInteractive).toBe("true");
  fireEvent.click(screen.getByText("同步调整"));
  expect((await screen.findByRole("alert")).textContent).toContain("失效");
  expect(screen.queryByText("同步调整")).toBeNull();
});
it("never confirms the next offer with a late response", async () => {
  let finish!: (value: Response) => void;
  vi.stubGlobal(
    "fetch",
    vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          finish = resolve;
        })
    )
  );
  const view = render(<ReminderAdjustmentCard snapshot={snapshot} baseUrl={baseUrl} />);
  fireEvent.click(screen.getByText("同步调整"));
  view.rerender(
    <ReminderAdjustmentCard
      snapshot={{ ...snapshot, adjustment: { ...adjustment, id: "11111111-1111-4111-8111-111111111111" } }}
      baseUrl={baseUrl}
    />
  );
  finish(new Response("", { status: 409 }));
  await waitFor(() => expect((screen.getByText("同步调整") as HTMLButtonElement).disabled).toBe(false));
  expect(screen.queryByRole("alert")).toBeNull();
});

it("labels today explicitly when the new meeting crosses midnight but the alert remains today", () => {
  vi.useFakeTimers();
  try {
    vi.setSystemTime(new Date(2035, 2, 1, 13, 0));
    const moved = { ...adjustment, new_event_at: stamp(0, 5, 2), new_trigger_at: stamp(23, 55) };
    render(<ReminderAdjustmentCard snapshot={{ ...snapshot, adjustment: moved }} baseUrl={baseUrl} />);
    const times = Array.from(document.querySelectorAll("time")).map((t) => t.textContent);
    expect(times).toEqual(["今天 17:00", "3月2日 00:05", "今天 16:50", "今天 23:55"]);
  } finally {
    vi.useRealTimers();
  }
});
