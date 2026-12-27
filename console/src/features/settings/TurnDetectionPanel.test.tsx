import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { TurnDetectionPanel } from "./TurnDetectionPanel";

const url = "http://127.0.0.1:18711";
const smart = {
  active: "smart_turn",
  selected: "smart_turn",
  phase: "ready",
  supported: true,
  cached: true,
  size_mb: 1624,
  message: "",
  last_decision: null
};
const preparing = { ...smart, selected: "voxturn", phase: "preparing", message: "正在预热 Metal" };
const vox = { ...smart, active: "voxturn", selected: "voxturn" };

function mount(...responses: unknown[]) {
  const api = vi.fn();
  for (const response of responses) api.mockResolvedValueOnce(Response.json(response));
  vi.stubGlobal("fetch", api);
  render(<TurnDetectionPanel baseUrl={url} />);
  return api;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("已缓存时不联网，在预热完成后才显示 VoxTurn 正在使用", async () => {
  const api = mount(smart, preparing, { ...vox, last_decision: { model: "voxturn", elapsed_ms: 41.5 } });
  const button = await screen.findByRole("button", { name: "VoxTurn" });
  expect(api.mock.calls[0][0]).toBe(url + "/api/settings/turn-detection");
  expect(screen.getByText(/CC BY-NC 4.0/)).toBeTruthy();
  fireEvent.click(button);
  expect(await screen.findByText(/正在预热 Metal/)).toBeTruthy();
  expect(screen.getByText("当前使用 Smart Turn")).toBeTruthy();
  expect(JSON.parse(api.mock.calls[1][1].body)).toEqual({ model: "voxturn", download: false });
  expect(await screen.findByText("当前使用 VoxTurn", undefined, { timeout: 3000 })).toBeTruthy();
  expect(screen.getByText(/41.5 ms/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "VoxTurn" }).getAttribute("aria-pressed")).toBe("true");
});

it("缺少权重时显示流量，用户选择后才允许下载，可以切回 Smart Turn 取消", async () => {
  const api = mount({ ...smart, cached: false }, { ...preparing, cached: false }, smart);
  expect(await screen.findByText(/1.62 GB/)).toBeTruthy();
  expect(screen.getByText(/1.25 GB.*磁盘/)).toBeTruthy();
  expect(api).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "VoxTurn" }));
  expect(await screen.findByText(/正在预热 Metal/)).toBeTruthy();
  expect(JSON.parse(api.mock.calls[1][1].body)).toEqual({ model: "voxturn", download: true });
  fireEvent.click(screen.getByRole("button", { name: "Smart Turn" }));
  await waitFor(() => expect(screen.queryByText(/正在预热 Metal/)).toBeNull());
  expect(JSON.parse(api.mock.calls[2][1].body)).toEqual({ model: "smart_turn", download: false });
});

it("VoxTurn 异常时可见回退并能重试，无法识别的响应不会显示切换成功", async () => {
  const api = mount(
    { ...preparing, phase: "error", message: "判断超时，已使用 Smart Turn" },
    { ...vox, active: "missing" }
  );
  expect(await screen.findByText(/判断超时/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "VoxTurn" }));
  await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
  expect(await screen.findByText(/未能切换/)).toBeTruthy();
  expect(screen.queryByText("当前使用 VoxTurn")).toBeNull();
});

it("不支持的设备隐藏模型切换", async () => {
  const api = mount({ ...smart, supported: false });
  await waitFor(() => expect(api).toHaveBeenCalledTimes(1));
  expect(screen.queryByText("VoxTurn")).toBeNull();
});

it("校验失败时先提示修复和流量，没有用户操作不会下载", async () => {
  const api = mount(
    { ...preparing, phase: "error", cached: false, message: "文件校验失败，正在使用 Smart Turn。" },
    preparing
  );
  expect(await screen.findByText(/下载修复.*1.62 GB/)).toBeTruthy();
  expect(api).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "VoxTurn" }));
  await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
  expect(JSON.parse(api.mock.calls[1][1].body)).toEqual({ model: "voxturn", download: true });
});

it("窗口切回时的较慢读取不会盖掉刚选定的模型，离开页面会取消读取", async () => {
  const api = mount(smart);
  const button = await screen.findByRole("button", { name: "VoxTurn" });
  let reply: (r: Response) => void = () => {};
  api.mockImplementationOnce(() => new Promise<Response>((resolve) => (reply = resolve)));
  api.mockResolvedValueOnce(Response.json(vox));
  fireEvent.focus(window);
  await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
  fireEvent.click(button);
  expect(await screen.findByText("当前使用 VoxTurn")).toBeTruthy();
  expect(api.mock.calls[1][1].signal.aborted).toBe(true);
  reply(Response.json(smart));
  await waitFor(() => expect(screen.getByText("当前使用 VoxTurn")).toBeTruthy());
  api.mockImplementationOnce(() => new Promise(() => {}));
  fireEvent.focus(window);
  await waitFor(() => expect(api).toHaveBeenCalledTimes(4));
  cleanup();
  expect(api.mock.calls[3][1].signal.aborted).toBe(true);
});

it("标签页在后台时停止读取，重新可见时刷新模型状态", async () => {
  const visibility = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  try {
    const api = mount(smart, vox);
    expect(await screen.findByText("当前使用 Smart Turn")).toBeTruthy();
    visibility.mockReturnValue(true);
    fireEvent(document, new Event("visibilitychange"));
    fireEvent.focus(window);
    expect(api).toHaveBeenCalledTimes(1);
    visibility.mockReturnValue(false);
    fireEvent(document, new Event("visibilitychange"));
    expect(await screen.findByText("当前使用 VoxTurn")).toBeTruthy();
    expect(api).toHaveBeenCalledTimes(2);
  } finally {
    visibility.mockRestore();
  }
});

it("同一句回退时说明总时长包含等待 VoxTurn 的时间", async () => {
  mount({
    ...vox,
    last_decision: { model: "smart_turn", elapsed_ms: 421.0 },
    last_vox_wait_ms: 400.4
  });
  expect(await screen.findByText(/含等待 VoxTurn 400.4 ms/)).toBeTruthy();
  expect(screen.getByText(/最近一次判断 · Smart Turn · 421 ms/)).toBeTruthy();
});

it("接话模型都没有返回分数时标明本次情况", async () => {
  mount({ ...vox, last_decision: null, last_unavailable: true, last_vox_wait_ms: 402.0 });
  expect(await screen.findByText(/本次未取得接话分数/)).toBeTruthy();
  expect(screen.getByText(/等待 VoxTurn 402 ms/)).toBeTruthy();
  expect(screen.queryByText(/最近一次判断/)).toBeNull();
});

it("两路连续失效后可以沿用轻量模型，也可在恢复期提前启用 VoxTurn", async () => {
  const api = mount(
    { ...preparing, phase: "paused", message: "已暂用 Smart Turn，稍后恢复。" },
    vox
  );
  expect(await screen.findByText(/已暂用 Smart Turn/)).toBeTruthy();
  expect(screen.getByText("提前恢复")).toBeTruthy();
  expect(screen.getByText("保持使用")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "VoxTurn" }));
  expect(await screen.findByText("当前使用 VoxTurn")).toBeTruthy();
  expect(JSON.parse(api.mock.calls[1][1].body)).toEqual({ model: "voxturn", download: false });
});
