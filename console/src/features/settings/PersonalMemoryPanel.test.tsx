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

const semantic = { backend: "mlx", phase: "off", size_mb: 252, progress: "" };

it("开启前展示下载量，单独启用本机语义检索并更新设备状态", async () => {
  const api = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ ...profile, semantic }))
    .mockResolvedValueOnce(
      Response.json({
        ...profile,
        revision: "r2",
        semantic: { ...semantic, phase: "preparing", progress: "正在校验本机模型" }
      })
    )
    .mockResolvedValueOnce(
      Response.json({ ...profile, revision: "r2", semantic: { ...semantic, phase: "ready" } })
    );
  vi.stubGlobal("fetch", api);
  render(<PersonalMemoryPanel active baseUrl={baseUrl} />);
  const toggle = await screen.findByRole("switch", { name: "本机语义检索" });
  expect(screen.getByText(/252 MB/)).toBeTruthy();
  expect(api).toHaveBeenCalledTimes(1);
  fireEvent.click(toggle);
  expect(await screen.findByText(/正在校验本机模型/)).toBeTruthy();
  expect(JSON.parse(api.mock.calls[1][1].body)).toEqual({
    card_id: "cat",
    revision: "r1",
    action: "semantic",
    enabled: true
  });
  expect(await screen.findByText(/Metal 已就绪/, undefined, { timeout: 3000 })).toBeTruthy();
  expect(toggle.getAttribute("aria-checked")).toBe("true");
});

it("模型失败时可直接重试，仍可管理现有记忆", async () => {
  const api = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ ...profile, semantic: { ...semantic, phase: "error" } }))
    .mockResolvedValueOnce(
      Response.json({ ...profile, semantic: { ...semantic, phase: "ready", backend: "cuda" } })
    );
  vi.stubGlobal("fetch", api);
  render(<PersonalMemoryPanel active baseUrl={baseUrl} />);
  const retry = await screen.findByRole("button", { name: "重试加载" });
  expect(screen.getByText(/关键词/)).toBeTruthy();
  expect(screen.getByText("我喜欢小猫")).toBeTruthy();
  fireEvent.click(retry);
  expect(await screen.findByText(/CUDA 已就绪/)).toBeTruthy();
  expect(JSON.parse(api.mock.calls[1][1].body)).toMatchObject({ action: "semantic", enabled: true });
});

it("下载状态更新时进入编辑会终止轮询，保留未保存的内容", async () => {
  const api = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ ...profile, semantic: { ...semantic, phase: "preparing" } }))
    .mockImplementationOnce(() => new Promise(() => undefined));
  vi.stubGlobal("fetch", api);
  render(<PersonalMemoryPanel active baseUrl={baseUrl} />);
  const add = await screen.findByRole("button", { name: "添加记忆" });
  await waitFor(() => expect(api).toHaveBeenCalledTimes(2), { timeout: 2500 });
  const request = api.mock.calls[1][1] as RequestInit;
  expect(request.signal?.aborted).toBe(false);
  fireEvent.click(add);
  const textbox = screen.getByRole("textbox", { name: "记忆内容" }) as HTMLInputElement;
  fireEvent.change(textbox, { target: { value: "我喜欢抹茶" } });
  expect(request.signal?.aborted).toBe(true);
  expect(textbox.value).toBe("我喜欢抹茶");
});

const detail = {
  kind: "event",
  topic: "夏天的画展",
  scope: "",
  important: true,
  global_scope: false,
  status: "ongoing",
  event_date: null,
  follow_up: false
};
const layered = {
  ...profile,
  capacity: 500,
  online_enabled: true,
  consolidation_enabled: true,
  proactive_enabled: false,
  model: "flash",
  learning: { phase: "idle", queued: 0, requests: 2, last: "extract", skipped: 0 },
  entries: [
    ...profile.entries,
    {
      ...profile.entries[0],
      ...detail,
      id: "e",
      updated_at: new Date().toISOString(),
      text: "五月办画展",
      pinned: false,
      previous: [],
      source_ids: []
    }
  ],
  suggestions: [
    {
      ...profile.suggestions[0],
      text: "在家练吉他",
      details: detail,
      origin: "online",
      evidence: ["最近在学吉他"]
    }
  ]
};

it("所有在线提炼与跨会话归纳固定使用 Flash，可单独关闭在线", async () => {
  const api = vi
    .fn()
    .mockResolvedValueOnce(Response.json(layered))
    .mockResolvedValueOnce(Response.json({ ...layered, revision: "r2", online_enabled: false }));
  vi.stubGlobal("fetch", api);
  render(<PersonalMemoryPanel active baseUrl={baseUrl} />);
  expect(await screen.findByText(/发送给.*DeepSeek Flash/)).toBeTruthy();
  expect(screen.queryByText(/Pro/i)).toBeNull();
  expect(screen.queryByRole("combobox", { name: "提炼模型" })).toBeNull();
  expect(screen.getByRole("switch", { name: "跨会话归纳" }).getAttribute("aria-checked")).toBe("true");
  expect(screen.getByRole("switch", { name: "主动关心" }).getAttribute("aria-checked")).toBe("false");
  fireEvent.click(screen.getByRole("switch", { name: "在线提炼" }));
  await waitFor(() => expect(screen.queryByRole("switch", { name: "跨会话归纳" })).toBeNull());
  expect(JSON.parse(api.mock.calls[1][1].body)).toMatchObject({
    action: "online",
    enabled: false,
    revision: "r1"
  });
});

it("一件事可以在近况与重要经历里找到，能看原话并编辑状态", async () => {
  const api = vi
    .fn()
    .mockResolvedValueOnce(Response.json(layered))
    .mockResolvedValueOnce(Response.json(layered));
  vi.stubGlobal("fetch", api);
  render(<PersonalMemoryPanel active baseUrl={baseUrl} />);
  fireEvent.click(await screen.findByText("查看原话"));
  expect(screen.getByText("最近在学吉他")).toBeTruthy();
  for (const label of ["近况", "重要经历"]) {
    fireEvent.click(screen.getByRole("button", { name: new RegExp("^" + label) }));
    expect(screen.getByText("五月办画展")).toBeTruthy();
    expect(screen.queryByText("我喜欢小猫")).toBeNull();
  }
  fireEvent.click(screen.getByRole("button", { name: "编辑记忆 五月办画展" }));
  fireEvent.change(screen.getByRole("combobox", { name: "进展" }), { target: { value: "completed" } });
  fireEvent.change(screen.getByLabelText("发生日期"), { target: { value: "2026-05-04" } });
  fireEvent.click(screen.getByRole("button", { name: "保存记忆" }));
  await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
  expect(JSON.parse(api.mock.calls[1][1].body)).toMatchObject({
    action: "edit",
    id: "e",
    details: {
      kind: "event",
      status: "completed",
      event_date: "2026-05-04",
      important: true,
      follow_up: false
    }
  });
});

it("提炼中自动刷新，结果到达不自动保存", async () => {
  const api = vi
    .fn()
    .mockResolvedValueOnce(
      Response.json({ ...layered, suggestions: [], learning: { ...layered.learning, phase: "working" } })
    )
    .mockResolvedValueOnce(Response.json(layered));
  vi.stubGlobal("fetch", api);
  render(<PersonalMemoryPanel active baseUrl={baseUrl} />);
  expect(await screen.findByText(/正在提炼/)).toBeTruthy();
  expect(await screen.findByText("在家练吉他", undefined, { timeout: 4000 })).toBeTruthy();
  expect(api.mock.calls.every((call) => !call[1].method)).toBe(true);
});

it("拒绝格式错误的证据和跟进授权", async () => {
  const api = vi.fn().mockResolvedValueOnce(
    Response.json({
      ...layered,
      suggestions: [{ ...layered.suggestions[0], evidence: [{ body: "invalid" }] }]
    })
  );
  vi.stubGlobal("fetch", api);
  render(<PersonalMemoryPanel active baseUrl={baseUrl} />);
  expect(await screen.findByText(/记忆列表不完整/)).toBeTruthy();
  expect(screen.queryByText("在家练吉他")).toBeNull();
});

it("只导出确认内容，不含待确认的证据或会话令牌", async () => {
  const api = vi
    .fn()
    .mockResolvedValueOnce(
      Response.json({ ...layered, entries: [{ ...layered.entries[1], session: "session-token" }] })
    );
  vi.stubGlobal("fetch", api);
  render(<PersonalMemoryPanel active baseUrl={baseUrl} />);
  const anchor = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  const previousURL = globalThis.URL;
  const create = vi.fn(() => "blob:exported");
  class TestURL extends previousURL {
    static createObjectURL = create;
    static revokeObjectURL = vi.fn();
  }
  vi.stubGlobal("URL", TestURL);
  try {
    fireEvent.click(await screen.findByRole("button", { name: "导出已保存记忆" }));
    expect(anchor).toHaveBeenCalledOnce();
    const content = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(reader.error);
      reader.readAsText((create.mock.calls[0] as unknown as [Blob])[0]);
    });
    expect(content).toContain("五月办画展");
    expect(content).not.toMatch(/session-token|最近在学吉他|在家练吉他/);
  } finally {
    anchor.mockRestore();
  }
});

it("后台建议到达时仅更新版本，保留未变化条目的手动草稿，再次保存使用新版本", async () => {
  const api = vi
    .fn()
    .mockResolvedValueOnce(Response.json(layered))
    .mockResolvedValueOnce(Response.json({ detail: "记忆已更新" }, { status: 409 }))
    .mockResolvedValueOnce(Response.json({ ...layered, revision: "r2", suggestions: [] }))
    .mockResolvedValueOnce(Response.json({ ...layered, revision: "r3", suggestions: [] }));
  vi.stubGlobal("fetch", api);
  render(<PersonalMemoryPanel active baseUrl={baseUrl} />);
  fireEvent.click(await screen.findByRole("button", { name: "编辑记忆 五月办画展" }));
  fireEvent.change(screen.getByLabelText("记忆内容"), { target: { value: "六月办画展" } });
  fireEvent.click(screen.getByRole("button", { name: "保存记忆" }));
  await screen.findByText(/保留了你的草稿/);
  expect((screen.getByLabelText("记忆内容") as HTMLInputElement).value).toBe("六月办画展");
  fireEvent.click(screen.getByRole("button", { name: "保存记忆" }));
  await waitFor(() => expect(api).toHaveBeenCalledTimes(4));
  expect(JSON.parse(api.mock.calls[3][1].body)).toMatchObject({
    action: "edit",
    id: "e",
    text: "六月办画展",
    revision: "r2"
  });
});

it("顶部可直达待确认的改期建议，显示新旧时间", async () => {
  const row = {
    ...layered.suggestions[0],
    replaces: "展览",
    details: { ...detail, event_date: "2026-01-30" },
    replaces_details: { ...detail, event_date: "2026-01-23" }
  };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json({ ...layered, suggestions: [row] })));
  render(<PersonalMemoryPanel active baseUrl={baseUrl} />);
  expect(await screen.findByRole("button", { name: "查看待确认建议" })).toBeTruthy();
  expect(screen.getByText(/2026-01-30/)).toBeTruthy();
  expect(screen.getByText(/2026-01-23/)).toBeTruthy();
});

it("能单独关闭改期提醒，不修改主动关心和在线提炼", async () => {
  const enabled = { ...profile, online_enabled: true, reminder_sync_enabled: true, proactive_enabled: false };
  const api = vi
    .fn()
    .mockResolvedValueOnce(Response.json(enabled))
    .mockResolvedValueOnce(Response.json({ ...enabled, revision: "r2", reminder_sync_enabled: false }));
  vi.stubGlobal("fetch", api);
  render(<PersonalMemoryPanel active baseUrl={baseUrl} onDirtyChange={vi.fn()} />);
  const control = await screen.findByRole("switch", { name: "改期时询问同步提醒" });
  fireEvent.click(control);
  await waitFor(() => expect(control.getAttribute("aria-checked")).toBe("false"));
  expect(JSON.parse(api.mock.calls[1][1].body)).toEqual({
    card_id: "cat",
    revision: "r1",
    action: "reminder_sync",
    enabled: false
  });
  expect(screen.getByRole("switch", { name: "在线提炼" }).getAttribute("aria-checked")).toBe("true");
});

it("没有可检索的记忆时显示待用，保留开关且不轮询准备进度", async () => {
  const api = vi.fn().mockResolvedValueOnce(
    Response.json({ ...profile, entries: [], semantic: { ...semantic, phase: "standby" } })
  );
  vi.stubGlobal("fetch", api);
  render(<PersonalMemoryPanel active baseUrl={baseUrl} />);
  expect(await screen.findByText(/有可检索的记忆时自动加载/)).toBeTruthy();
  expect(screen.getByRole("switch", { name: "本机语义检索" }).getAttribute("aria-checked")).toBe("true");
  expect(api).toHaveBeenCalledTimes(1);
});
