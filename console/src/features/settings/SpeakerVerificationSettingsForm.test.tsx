import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { SpeakerVerificationProfile } from "../../api/contracts/speakerVerification";
import { createSpeakerVerificationSample, deleteSpeakerVerificationSample, fetchSpeakerVerificationProfile, updateSpeakerVerificationProfile } from "../../api/services/speakerVerification";
import { SpeakerVerificationSettingsForm } from "./SpeakerVerificationSettingsForm";

vi.mock("../../api/services/speakerVerification", () => ({
  createSpeakerVerificationSample: vi.fn(),
  deleteSpeakerVerificationSample: vi.fn(),
  fetchSpeakerVerificationProfile: vi.fn(),
  updateSpeakerVerificationProfile: vi.fn()
}));

const profile: SpeakerVerificationProfile = {
  enabled: false,
  samples: [{ id: "sample-1", audio_url: "/sample.wav", created_at: 100 }],
  max_sample_count: 3,
  required_speech_seconds: 3,
  can_enable: true
};

const originalMediaDevices = navigator.mediaDevices;

function renderPanel(onSettingsSnapshotRefresh?: () => Promise<unknown>): void {
  render(
    <SpeakerVerificationSettingsForm
      baseUrl="http://localhost"
      isSavingSettings={false}
      onSettingsSnapshotRefresh={onSettingsSnapshotRefresh}
    />
  );
}

function installRecordingDevices() {
  const stop = vi.fn();
  const closeAudioContext = vi.fn(async () => undefined);
  const track = { label: "测试话筒", readyState: "live", stop, onended: null as (() => void) | null };
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia: vi.fn(async () => ({ getTracks: () => [track] })) }
  });
  const processor = {
    connect: vi.fn(),
    disconnect: vi.fn(),
    onaudioprocess: null as ((event: { inputBuffer: { getChannelData: () => Float32Array } }) => void) | null
  };
  const context = {
    state: "running",
    resume: vi.fn(async (): Promise<void> => { context.state = "running"; }),
    sampleRate: 16000,
    destination: {},
    createMediaStreamSource: () => ({ connect: vi.fn(), disconnect: vi.fn() }),
    createScriptProcessor: () => processor,
    close: closeAudioContext
  };
  vi.stubGlobal("AudioContext", vi.fn(() => context));
  const sockets: RecordingSocket[] = [];
  class RecordingSocket {
    static OPEN = 1;
    readyState = 1;
    binaryType = "blob";
    onopen: (() => void) | null = null;
    onmessage: ((event: { data: string }) => void) | null = null;
    onerror: (() => void) | null = null;
    onclose: (() => void) | null = null;
    send = vi.fn();
    close = vi.fn(() => { this.onclose?.(); });
    constructor() { sockets.push(this); }
  }
  vi.stubGlobal("WebSocket", RecordingSocket);
  const sendFrame = () => processor.onaudioprocess?.({ inputBuffer: { getChannelData: () => new Float32Array(4096) } });
  return { sockets, stop, closeAudioContext, context, track, sendFrame };
}

describe("SpeakerVerificationSettingsForm", () => {
  beforeEach(() => vi.mocked(fetchSpeakerVerificationProfile).mockResolvedValue(profile));
  afterEach(() => {
    vi.useRealTimers();
    vi.resetAllMocks();
    vi.unstubAllGlobals();
    Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: originalMediaDevices });
  });

  it("开启请求未返回时禁用重复写入和录音", async () => {
    let finishSave!: (value: SpeakerVerificationProfile) => void;
    vi.mocked(updateSpeakerVerificationProfile).mockReturnValueOnce(new Promise((resolve) => { finishSave = resolve; }));
    renderPanel();
    const toggle = await screen.findByRole("switch", { name: "开启说话人确认" });
    fireEvent.click(toggle);
    fireEvent.click(toggle);

    expect(vi.mocked(updateSpeakerVerificationProfile)).toHaveBeenCalledTimes(1);
    expect((screen.getByRole("button", { name: "开始录制" }) as HTMLButtonElement).disabled).toBe(true);
    await act(async () => finishSave({ ...profile, enabled: true }));
    expect(screen.getByRole("switch", { name: "关闭说话人确认" }).getAttribute("aria-checked")).toBe("true");
  });

  it("说话人开关保存成功后请求同步普通设置版本", async () => {
    const refreshSettingsSnapshot = vi.fn(async () => undefined);
    vi.mocked(updateSpeakerVerificationProfile).mockResolvedValueOnce({ ...profile, enabled: true });
    renderPanel(refreshSettingsSnapshot);

    fireEvent.click(await screen.findByRole("switch", { name: "开启说话人确认" }));

    await waitFor(() => expect(refreshSettingsSnapshot).toHaveBeenCalledOnce());
  });

  it("删除未完成时禁止再次删除同一录音，且需先通过确认弹窗", async () => {
    let finishDelete!: (value: SpeakerVerificationProfile) => void;
    vi.mocked(deleteSpeakerVerificationSample).mockReturnValueOnce(new Promise((resolve) => { finishDelete = resolve; }));
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "管理说话人样本" }));
    fireEvent.click(screen.getByRole("button", { name: "删除 sample-1" }));
    expect(vi.mocked(deleteSpeakerVerificationSample)).not.toHaveBeenCalled();

    const confirmButton = screen.getByRole("button", { name: "确认删除" });
    fireEvent.click(confirmButton);
    fireEvent.click(confirmButton);
    expect(vi.mocked(deleteSpeakerVerificationSample)).toHaveBeenCalledTimes(1);
    await act(async () => finishDelete({ ...profile, samples: [], can_enable: false }));
    expect(screen.queryByRole("button", { name: "删除 sample-1" })).toBeNull();
    // 删除完最后一条后，0 样本不显示无效的“管理说话人样本”按钮。
    expect(screen.queryByRole("button", { name: "管理说话人样本" })).toBeNull();
  });

  it("等待麦克风许可与连接期间提示准备中，发出首帧后才提示请自然说话", async () => {
    const { sockets, sendFrame } = installRecordingDevices();
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "开始录制" }));
    expect(screen.getByText(/正在请求麦克风权限并连接录音服务/)).toBeTruthy();
    expect(screen.queryByText(/请自然说话/)).toBeNull();

    await waitFor(() => expect(sockets).toHaveLength(1));
    act(() => sockets[0].onopen?.());
    expect(screen.queryByText(/请自然说话/)).toBeNull();
    act(sendFrame);
    expect(sockets[0].send).toHaveBeenCalledOnce();
    expect(screen.getByText(/请自然说话/)).toBeTruthy();
  });

  it("恢复浏览器挂起的音频上下文后发送首帧", async () => {
    const { context, sockets, sendFrame } = installRecordingDevices();
    context.state = "suspended";
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "开始录制" }));
    await waitFor(() => expect(sockets).toHaveLength(1));
    expect(context.state).toBe("running");
    act(() => sockets[0].onopen?.());
    act(sendFrame);
    expect(sockets[0].send).toHaveBeenCalledOnce();
  });

  it("恢复音频期间取消，迟到的恢复不能启动录音或干扰重试", async () => {
    const { context, sockets, track } = installRecordingDevices();
    let finishResume!: () => void;
    context.state = "suspended";
    context.resume.mockImplementationOnce(() => new Promise((resolve) => { finishResume = resolve; }));
    renderPanel();
    const start = await screen.findByRole("button", { name: "开始录制" });
    await act(async () => { fireEvent.click(start); });
    expect(sockets).toHaveLength(0);
    const lateEnd = track.onended;
    fireEvent.click(screen.getByRole("button", { name: "取消录音" }));
    context.state = "running";
    await act(async () => { fireEvent.click(start); });
    await act(async () => { finishResume(); lateEnd?.(); });
    expect(sockets).toHaveLength(1);
    expect(screen.getByRole("button", { name: "取消录音" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("麦克风断开时释放资源并允许重试", async () => {
    const { sockets, track, closeAudioContext } = installRecordingDevices();
    renderPanel();
    const start = await screen.findByRole("button", { name: "开始录制" });
    fireEvent.click(start);
    await waitFor(() => expect(sockets).toHaveLength(1));
    act(() => track.onended?.());
    expect(screen.getByRole("alert").textContent).toMatch(/测试话筒.*断开/);
    expect(closeAudioContext).toHaveBeenCalledOnce();
    expect(sockets[0].close).toHaveBeenCalledOnce();
    expect((start as HTMLButtonElement).disabled).toBe(false);
  });

  it.each([false, true])("浏览器持续不发音频帧时提示重试，是否已收到首帧 %s", async (started) => {
    const { sockets, sendFrame, stop } = installRecordingDevices();
    renderPanel();
    const start = await screen.findByRole("button", { name: "开始录制" });
    vi.useFakeTimers();
    await act(async () => { fireEvent.click(start); });
    act(() => sockets[0].onopen?.());
    if (started) act(sendFrame);
    act(() => { vi.advanceTimersByTime(6000); });
    expect(screen.getByRole("alert").textContent).toMatch(/未收到.*测试话筒.*重新录制/);
    expect(stop).toHaveBeenCalledOnce();
    expect((start as HTMLButtonElement).disabled).toBe(false);
  });

  it("持续静音时提示检查浏览器麦克风，不中止录音，有效人声到达后清除提示", async () => {
    const { sockets, sendFrame, stop } = installRecordingDevices();
    renderPanel();
    const start = await screen.findByRole("button", { name: "开始录制" });
    vi.useFakeTimers();
    await act(async () => { fireEvent.click(start); });
    act(() => sockets[0].onopen?.());
    act(() => {
      for (let i = 0; i < 7; ++i) {
        sendFrame();
        sockets[0].onmessage?.({ data: '{"type":"speech_progress","speech_seconds":0}' });
        vi.advanceTimersByTime(1000);
      }
    });
    expect(screen.getByText(/未检测到人声.*测试话筒/)).toBeTruthy();
    expect(stop).not.toHaveBeenCalled();
    act(() => sockets[0].onmessage?.({ data: '{"type":"speech_progress","speech_seconds":0.64}' }));
    expect(screen.queryByText(/未检测到人声/)).toBeNull();
    expect(screen.getByText(/有效人声 0.6/)).toBeTruthy();
  });

  it("等待麦克风许可期间可取消，迟到的媒体流会立即停止", async () => {
    let finishPermission!: (value: MediaStream) => void;
    const stop = vi.fn();
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: vi.fn(() => new Promise((resolve) => { finishPermission = resolve; })) }
    });
    const audioContext = vi.fn();
    vi.stubGlobal("AudioContext", audioContext);
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "开始录制" }));
    fireEvent.click(screen.getByRole("button", { name: "取消录音" }));
    await act(async () => finishPermission({ getTracks: () => [{ stop }] } as unknown as MediaStream));

    expect(stop).toHaveBeenCalledOnce();
    expect(audioContext).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "取消录音" })).toBeNull();
    expect((screen.getByRole("button", { name: "开始录制" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("取消进行中的录音会释放设备和连接，迟到完成事件不会保存样本", async () => {
    const { sockets, stop, closeAudioContext } = installRecordingDevices();
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "开始录制" }));
    await waitFor(() => expect(sockets).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: "取消录音" }));
    await act(async () => sockets[0].onmessage?.({ data: JSON.stringify({ type: "completed", recording_id: "late-recording" }) }));

    expect(stop).toHaveBeenCalledOnce();
    expect(closeAudioContext).toHaveBeenCalledOnce();
    expect(sockets[0].close).toHaveBeenCalledOnce();
    expect(vi.mocked(createSpeakerVerificationSample)).not.toHaveBeenCalled();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("录音连接断开后释放设备并允许重新录制", async () => {
    const { sockets, stop } = installRecordingDevices();
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "开始录制" }));
    await waitFor(() => expect(sockets).toHaveLength(1));
    act(() => sockets[0].onclose?.());

    expect(screen.getByText(/录音连接已断开/)).toBeTruthy();
    expect(stop).toHaveBeenCalledOnce();
    expect(screen.queryByRole("button", { name: "取消录音" })).toBeNull();
    expect((screen.getByRole("button", { name: "开始录制" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("状态加载失败提供重试而不继续显示读取中", async () => {
    vi.mocked(fetchSpeakerVerificationProfile).mockRejectedValueOnce(new Error("说话人服务暂不可用"));
    renderPanel();
    await screen.findByText(/说话人服务暂不可用/);
    expect(screen.queryByText("正在读取说话人确认状态。")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "开始录制" })).toBeTruthy());
  });

  it("删除说话人样本失败时保持确认弹窗打开并在弹窗内显示错误且不叠加双前缀", async () => {
    vi.mocked(deleteSpeakerVerificationSample).mockRejectedValueOnce(new Error("说话人确认异常：样本文件被锁定"));
    renderPanel();

    fireEvent.click(await screen.findByRole("button", { name: "管理说话人样本" }));
    fireEvent.click(screen.getByRole("button", { name: "删除 sample-1" }));
    const dialog = screen.getByRole("dialog", { name: "删除声纹样本？" });
    fireEvent.click(within(dialog).getByRole("button", { name: "确认删除" }));

    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toBe("说话人确认异常：样本文件被锁定");
    expect(screen.getByRole("dialog", { name: "删除声纹样本？" })).toBeTruthy();
  });
});
