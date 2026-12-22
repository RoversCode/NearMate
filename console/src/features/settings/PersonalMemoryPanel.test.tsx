import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PersonalMemoryPanel } from "./PersonalMemoryPanel";

const baseUrl = "http://127.0.0.1:8787";
const date = "2026-12-21T17:50:48Z";
const profile = {
  card_id: "cat",
  card_name: "火花",
  revision: "r1",
  capacity: 100,
  recall_enabled: true,
  suggestions_enabled: true,
  entries: [{ id: "k", text: "我喜欢小猫", source: "explicit", created_at: date, updated_at: date }],
  suggestions: [{ id: "s", text: "我喜欢绿茶", created_at: date, replaces: null }]
};
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("只在打开长期记忆时读取，修改待确认内容后才提交指定角色和版本", async () => {
  const api = vi
    .fn()
    .mockResolvedValueOnce(Response.json(profile))
    .mockResolvedValueOnce(
      Response.json({
        ...profile,
        revision: "r2",
        suggestions: [],
        entries: [...profile.entries, { ...profile.entries[0], id: "k2", text: "我喜欢龙井" }]
      })
    );
  vi.stubGlobal("fetch", api);
  const onDirtyChange = vi.fn();
  const ui = render(<PersonalMemoryPanel active={false} baseUrl={baseUrl} onDirtyChange={onDirtyChange} />);
  expect(api).not.toHaveBeenCalled();
  ui.rerender(<PersonalMemoryPanel active baseUrl={baseUrl} onDirtyChange={onDirtyChange} />);
  expect(await screen.findByText("我喜欢绿茶")).toBeTruthy();
  expect(screen.getByText("我喜欢小猫")).toBeTruthy();
  expect(api.mock.calls[0][0]).toBe(baseUrl + "/api/personal-memory");
  fireEvent.click(screen.getByRole("button", { name: "修改建议" }));
  fireEvent.change(screen.getByRole("textbox", { name: "记忆内容" }), { target: { value: "我喜欢龙井" } });
  expect(onDirtyChange).toHaveBeenCalledWith(true);
  expect(api).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
  expect(await screen.findByText("我喜欢龙井")).toBeTruthy();
  expect(JSON.parse(api.mock.calls[1][1].body)).toEqual({
    card_id: "cat",
    revision: "r1",
    action: "confirm",
    id: "s",
    text: "我喜欢龙井"
  });
  expect(onDirtyChange).toHaveBeenLastCalledWith(false);
});

it("清空需要在确认窗口再次操作，服务器版本过期会刷新", async () => {
  const api = vi
    .fn()
    .mockResolvedValueOnce(Response.json(profile))
    .mockResolvedValueOnce(Response.json({ detail: "角色已变化" }, { status: 409 }))
    .mockResolvedValueOnce(
      Response.json({ ...profile, card_id: "dog", card_name: "晴天", entries: [], suggestions: [] })
    );
  vi.stubGlobal("fetch", api);
  render(<PersonalMemoryPanel active baseUrl={baseUrl} />);
  fireEvent.click(await screen.findByRole("button", { name: "清空记忆" }));
  expect(api).toHaveBeenCalledTimes(1);
  fireEvent.click(await screen.findByRole("button", { name: "确认清空" }));
  await waitFor(() => expect(api).toHaveBeenCalledTimes(3));
  expect(JSON.parse(api.mock.calls[1][1].body)).toMatchObject({ action: "clear", confirmed: true });
  expect(await screen.findByText(/晴天/)).toBeTruthy();
  expect(screen.queryByText("我喜欢小猫")).toBeNull();
});
