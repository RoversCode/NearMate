// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MemorySuggestion } from "./MemorySuggestion";
const baseUrl = "http://127.0.0.1:8765";
const profile = {
  card_id: "a",
  card_name: "火花",
  revision: "r1",
  capacity: 100,
  suggestions_enabled: true,
  recall_enabled: true,
  suggestions: [{ id: "s1", text: "我喜欢喝茶", created_at: "2026-12-21T17:51:00Z", replaces: null }]
};
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it.each([
  ["确认保存", "confirm"],
  ["忽略", "dismiss"]
])("显示建议，%s 时只提交对应操作", async (label, action) => {
  const api = vi
    .fn()
    .mockResolvedValueOnce(Response.json(profile))
    .mockResolvedValueOnce(Response.json({ ...profile, revision: "r2", suggestions: [] }));
  vi.stubGlobal("fetch", api);
  render(<MemorySuggestion baseUrl={baseUrl} refreshKey="turn1" />);
  expect(await screen.findByText("我喜欢喝茶")).toBeTruthy();
  expect(api.mock.calls[0][0]).toBe(baseUrl + "/api/personal-memory?pending_only=true");
  expect(api).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: label }));
  await waitFor(() => expect(screen.queryByText("我喜欢喝茶")).toBeNull());
  expect(JSON.parse(api.mock.calls[1][1].body)).toEqual({ card_id: "a", revision: "r1", id: "s1", action });
});

it("支持改字再存，提交失败时保留草稿", async () => {
  const api = vi
    .fn()
    .mockResolvedValueOnce(Response.json(profile))
    .mockResolvedValueOnce(Response.json({ detail: "请检查内容" }, { status: 400 }))
    .mockResolvedValueOnce(Response.json({ ...profile, suggestions: [] }));
  vi.stubGlobal("fetch", api);
  render(<MemorySuggestion baseUrl={baseUrl} refreshKey="new" />);
  fireEvent.click(await screen.findByRole("button", { name: "修改建议" }));
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "我喜欢红茶" } });
  fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
  expect(await screen.findByText("请检查内容")).toBeTruthy();
  expect((screen.getByRole("textbox") as HTMLInputElement).value).toBe("我喜欢红茶");
  fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
  await waitFor(() => expect(screen.queryByRole("textbox")).toBeNull());
  expect(JSON.parse(api.mock.calls[2][1].body).text).toBe("我喜欢红茶");
});

it("另一条建议到来时保留正在编辑的建议，确认不会写错条目", async () => {
  const item2 = { ...profile.suggestions[0], id: "s2", text: "我喜欢橘猫" };
  const api = vi
    .fn()
    .mockResolvedValueOnce(Response.json(profile))
    .mockResolvedValueOnce(
      Response.json({ ...profile, revision: "r2", suggestions: [item2, ...profile.suggestions] })
    )
    .mockResolvedValueOnce(Response.json({ ...profile, revision: "r3", suggestions: [item2] }));
  vi.stubGlobal("fetch", api);
  const ui = render(<MemorySuggestion baseUrl={baseUrl} refreshKey="first" />);
  fireEvent.click(await screen.findByRole("button", { name: "修改建议" }));
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "我喜欢红茶" } });
  ui.rerender(<MemorySuggestion baseUrl={baseUrl} refreshKey="next" />);
  await screen.findByText("2 条待确认");
  expect((screen.getByRole("textbox") as HTMLInputElement).value).toBe("我喜欢红茶");
  fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
  await screen.findByText("我喜欢橘猫");
  expect(JSON.parse(api.mock.calls[2][1].body)).toMatchObject({ revision: "r2", id: "s1", text: "我喜欢红茶" });
});
