import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AudioDevicesPayload } from "../../api/contracts/audioDevices";
import type { ConsoleSettings } from "../../api/contracts/settings";
import { fetchAudioDevices, updateAudioDeviceSettings } from "../../api/services/audioDevices";
import { fetchSettings } from "../../api/services/settings";
import { createConsoleSettingsPayload } from "../../test/consoleAppTestHarness";
import { AudioDeviceSettingsPanel } from "./AudioDeviceSettingsPanel";

vi.mock("../../api/services/audioDevices", () => ({
  fetchAudioDevices: vi.fn(),
  testAudioDevice: vi.fn(),
  updateAudioDeviceSettings: vi.fn()
}));

vi.mock("../../api/services/settings", () => ({
  fetchSettings: vi.fn()
}));

const devices: AudioDevicesPayload = {
  microphones: [{ id: "mic-1", name: "USB 麦克风", is_default: true, status: "available", error_type: null, error_message: null }],
  speaker_loopbacks: [],
  selected: { mode: "system_default", microphone_id: null, microphone_name: null, speaker_loopback_id: null, speaker_loopback_name: null }
};

function renderPanel(): void {
  render(<AudioDeviceSettingsPanel applyResult={null} baseUrl="http://localhost" onSaved={vi.fn()} settings={createConsoleSettingsPayload() as ConsoleSettings} />);
}

describe("AudioDeviceSettingsPanel", () => {
  beforeEach(() => {
    vi.mocked(fetchAudioDevices).mockResolvedValue(devices);
  });
  afterEach(() => vi.resetAllMocks());

  it("系统默认模式只展示简洁设备摘要且使用中文状态；读取失败可重试恢复", async () => {
    vi.mocked(fetchAudioDevices).mockRejectedValueOnce(new Error("设备服务未就绪"));
    renderPanel();

    expect(await screen.findByText("设备服务未就绪")).toBeTruthy();
    expect((screen.getByRole("button", { name: "开始 3 秒测试" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getAllByRole("button", { name: "重新读取设备" })[0]);
    expect(await screen.findByText(/USB 麦克风（可用）/)).toBeTruthy();
    expect(screen.queryByLabelText("麦克风")).toBeNull();
    expect(screen.queryByText(/available/)).toBeNull();
    expect(screen.queryByText("设备服务未就绪")).toBeNull();
    expect(vi.mocked(fetchAudioDevices)).toHaveBeenCalledTimes(2);
  });

  it("macOS 区分麦克风与系统音频录制权限，承认输出参考尚未实测", async () => {
    const coreAudio = {
      ...devices,
      capture_backend: "core_audio" as const,
      microphones: [{ ...devices.microphones[0], status: "permission_or_busy" as const }],
      speaker_loopbacks: [{ ...devices.microphones[0], name: "内建扬声器", status: "unknown" as const }]
    };
    vi.mocked(fetchAudioDevices).mockResolvedValueOnce(coreAudio);
    renderPanel();

    expect(await screen.findByText(/系统设置.*隐私与安全性.*麦克风/)).toBeTruthy();
    expect(screen.getByText(/系统音频录制.*助手音轨/)).toBeTruthy();
    expect(screen.getByText(/内建扬声器（已检测到）/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("音频设备选择模式"), { target: { value: "manual" } });
    expect(screen.getByRole("option", { name: /内建扬声器 · 已检测到/ })).toBeTruthy();
  });

  it("切到手动模式自动预选默认麦克风，刷新设备保留尚未保存的手动选择并显示新增设备", async () => {
    renderPanel();
    await screen.findByText(/USB 麦克风（可用）/);
    fireEvent.change(screen.getByLabelText("音频设备选择模式"), { target: { value: "manual" } });
    // 自动预选当前系统默认设备，不触发“请选择麦克风”报错。
    expect((screen.getByLabelText("麦克风") as HTMLSelectElement).value).toBe("mic-1");
    expect(screen.queryByText(/请选择麦克风/)).toBeNull();

    vi.mocked(fetchAudioDevices).mockResolvedValueOnce({
      ...devices,
      microphones: [...devices.microphones, { ...devices.microphones[0], id: "mic-2", name: "新麦克风", is_default: false }]
    });

    fireEvent.click(screen.getByRole("button", { name: "刷新设备" }));
    await screen.findByRole("option", { name: /新麦克风 · 可用/ });
    expect((screen.getByLabelText("音频设备选择模式") as HTMLSelectElement).value).toBe("manual");
    expect((screen.getByLabelText("麦克风") as HTMLSelectElement).value).toBe("mic-1");
  });

  it("采用音频提交返回的权威设置版本，避免后续快捷键携带旧 revision", async () => {
    const onSaved = vi.fn();
    const committedSettings = {
      ...createConsoleSettingsPayload(),
      settings_revision: 1,
      audio_device_mode: "manual" as const,
      audio_input_device_id: "mic-1",
      audio_input_device_name: "USB 麦克风"
    } as ConsoleSettings;
    vi.mocked(updateAudioDeviceSettings).mockResolvedValue({
      accepted: true,
      request_id: "audio-change-1",
      settings: committedSettings
    });
    render(
      <AudioDeviceSettingsPanel
        applyResult={null}
        baseUrl="http://localhost"
        onSaved={onSaved}
        settings={createConsoleSettingsPayload() as ConsoleSettings}
      />
    );

    await screen.findByText(/USB 麦克风（可用）/);
    fireEvent.change(screen.getByLabelText("音频设备选择模式"), { target: { value: "manual" } });
    fireEvent.click(screen.getByRole("button", { name: "更改音频设备" }));

    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(committedSettings));
    expect(fetchSettings).not.toHaveBeenCalled();
  });

  it("旧 Backend 未返回快照时主动读取最新 revision", async () => {
    const onSaved = vi.fn();
    const committedSettings = {
      ...createConsoleSettingsPayload(),
      settings_revision: 1,
      audio_device_mode: "manual" as const,
      audio_input_device_id: "mic-1",
      audio_input_device_name: "USB 麦克风"
    } as ConsoleSettings;
    vi.mocked(updateAudioDeviceSettings).mockResolvedValue({ accepted: true, request_id: "audio-change-2" });
    vi.mocked(fetchSettings).mockResolvedValue(committedSettings);
    render(
      <AudioDeviceSettingsPanel
        applyResult={null}
        baseUrl="http://localhost"
        onSaved={onSaved}
        settings={createConsoleSettingsPayload() as ConsoleSettings}
      />
    );

    await screen.findByText(/USB 麦克风（可用）/);
    fireEvent.change(screen.getByLabelText("音频设备选择模式"), { target: { value: "manual" } });
    fireEvent.click(screen.getByRole("button", { name: "更改音频设备" }));

    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(committedSettings));
    expect(fetchSettings).toHaveBeenCalledWith("http://localhost");
  });

  it("保存已成功但旧 Backend 的快照回读失败时不误报设备写入失败", async () => {
    const onSaved = vi.fn();
    vi.mocked(updateAudioDeviceSettings).mockResolvedValue({ accepted: true, request_id: "audio-change-3" });
    vi.mocked(fetchSettings).mockRejectedValue(new Error("设置接口暂时不可用"));
    render(
      <AudioDeviceSettingsPanel
        applyResult={null}
        baseUrl="http://localhost"
        onSaved={onSaved}
        settings={createConsoleSettingsPayload() as ConsoleSettings}
      />
    );

    await screen.findByText(/USB 麦克风（可用）/);
    fireEvent.change(screen.getByLabelText("音频设备选择模式"), { target: { value: "manual" } });
    fireEvent.click(screen.getByRole("button", { name: "更改音频设备" }));

    expect(await screen.findByText(/已保存，但页面状态刷新失败：设置接口暂时不可用/)).toBeTruthy();
    expect(onSaved).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "应用中…" })).toBeTruthy();
  });

  it("服务断连导致设备列表读取失败后，重连恢复时自动补拉并清除旧错误", async () => {
    vi.mocked(fetchAudioDevices)
      .mockRejectedValueOnce(new Error("读取音频设备失败：无法连接到 NearMate 本地服务，请确认服务正在运行后重试"))
      .mockResolvedValueOnce(devices);

    const { rerender } = render(
      <AudioDeviceSettingsPanel
        applyResult={null}
        baseUrl="http://localhost"
        connectionState="reconnecting"
        onSaved={vi.fn()}
        settings={createConsoleSettingsPayload() as ConsoleSettings}
      />
    );

    expect(await screen.findByText(/无法连接到 NearMate 本地服务/)).toBeTruthy();

    rerender(
      <AudioDeviceSettingsPanel
        applyResult={null}
        baseUrl="http://localhost"
        connectionState="connected"
        onSaved={vi.fn()}
        settings={createConsoleSettingsPayload() as ConsoleSettings}
      />
    );

    expect(await screen.findByText(/USB 麦克风（可用）/)).toBeTruthy();
    expect(screen.queryByText(/无法连接到 NearMate 本地服务/)).toBeNull();
    expect(vi.mocked(fetchAudioDevices)).toHaveBeenCalledTimes(2);
  });

  it("手动模式下已保存设备离线时不误报脏状态，展示未连接提示并支持修改后一键放弃", async () => {
    const onDirtyChange = vi.fn();
    const offlineManualSettings = {
      ...createConsoleSettingsPayload(),
      audio_device_mode: "manual" as const,
      audio_input_device_id: "rdp-offline-mic",
      audio_input_device_name: "远程音频",
      audio_output_reference_device_id: null,
      audio_output_reference_device_name: null
    } as ConsoleSettings;

    render(
      <AudioDeviceSettingsPanel
        applyResult={null}
        baseUrl="http://localhost"
        onDirtyChange={onDirtyChange}
        onSaved={vi.fn()}
        settings={offlineManualSettings}
      />
    );

    expect(await screen.findByRole("option", { name: "远程音频 · 当前未连接" })).toBeTruthy();
    expect(screen.getByText(/上次保存的麦克风「远程音频」当前未连接/)).toBeTruthy();
    expect(onDirtyChange).not.toHaveBeenCalledWith(true);

    fireEvent.change(screen.getByLabelText("麦克风"), { target: { value: "mic-1" } });
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);
    expect(screen.getByText("有未保存的修改")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "放弃修改" }));
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);
    expect((screen.getByLabelText("麦克风") as HTMLSelectElement).value).toBe("rdp-offline-mic");
  });

  it("设备 id 为 null 且枚举名称含尾随空格时按裁剪后名称回显且不标脏；系统默认残留历史字段也不标脏", async () => {
    const onDirtyChange = vi.fn();
    vi.mocked(fetchAudioDevices).mockResolvedValueOnce({
      microphones: [
        {
          id: null,
          name: "USB 麦克风  ",
          is_default: true,
          status: "available",
          error_type: null,
          error_message: null
        }
      ],
      speaker_loopbacks: [],
      selected: {
        mode: "manual",
        microphone_id: null,
        microphone_name: "USB 麦克风",
        speaker_loopback_id: null,
        speaker_loopback_name: null
      }
    });

    const { rerender } = render(
      <AudioDeviceSettingsPanel
        applyResult={null}
        baseUrl="http://localhost"
        onDirtyChange={onDirtyChange}
        onSaved={vi.fn()}
        settings={{
          ...createConsoleSettingsPayload(),
          audio_device_mode: "manual",
          audio_input_device_id: null,
          audio_input_device_name: "USB 麦克风"
        } as ConsoleSettings}
      />
    );

    await screen.findByRole("option", { name: /USB 麦克风\s*· 可用/ });
    expect((screen.getByLabelText("麦克风") as HTMLSelectElement).value).toBe("USB 麦克风");
    expect(onDirtyChange).not.toHaveBeenCalledWith(true);

    rerender(
      <AudioDeviceSettingsPanel
        applyResult={null}
        baseUrl="http://localhost"
        onDirtyChange={onDirtyChange}
        onSaved={vi.fn()}
        settings={{
          ...createConsoleSettingsPayload(),
          settings_revision: 2,
          audio_device_mode: "system_default",
          audio_input_device_id: "legacy-residual-id",
          audio_input_device_name: "旧设备"
        } as ConsoleSettings}
      />
    );

    expect(onDirtyChange).not.toHaveBeenCalledWith(true);
  });

  it("迟到的首次设备枚举响应不会覆盖期间已推进的新设置版本", async () => {
    const onDirtyChange = vi.fn();
    let resolveDevices!: (payload: AudioDevicesPayload) => void;
    vi.mocked(fetchAudioDevices).mockReturnValueOnce(
      new Promise<AudioDevicesPayload>((resolve) => {
        resolveDevices = resolve;
      })
    );

    const { rerender } = render(
      <AudioDeviceSettingsPanel
        applyResult={null}
        baseUrl="http://localhost"
        onDirtyChange={onDirtyChange}
        onSaved={vi.fn()}
        settings={{
          ...createConsoleSettingsPayload(),
          settings_revision: 1,
          audio_device_mode: "system_default"
        } as ConsoleSettings}
      />
    );

    rerender(
      <AudioDeviceSettingsPanel
        applyResult={null}
        baseUrl="http://localhost"
        onDirtyChange={onDirtyChange}
        onSaved={vi.fn()}
        settings={{
          ...createConsoleSettingsPayload(),
          settings_revision: 2,
          audio_device_mode: "manual",
          audio_input_device_id: "mic-1",
          audio_input_device_name: "USB 麦克风"
        } as ConsoleSettings}
      />
    );

    resolveDevices(devices);

    expect(await screen.findByLabelText("麦克风")).toBeTruthy();
    expect((screen.getByLabelText("音频设备选择模式") as HTMLSelectElement).value).toBe("manual");
    expect((screen.getByLabelText("麦克风") as HTMLSelectElement).value).toBe("mic-1");
    expect(onDirtyChange).not.toHaveBeenCalledWith(true);
  });

  it("单独修改扬声器回采时不会导致未触碰的 ID 漂移麦克风或离线麦克风丢失回退匹配与离线标签", async () => {
    const onDirtyChange = vi.fn();
    vi.mocked(fetchAudioDevices).mockResolvedValueOnce({
      microphones: [
        {
          id: "mic-new-guid",
          name: "USB 麦克风",
          is_default: true,
          status: "available",
          error_type: null,
          error_message: null
        }
      ],
      speaker_loopbacks: [
        {
          id: "loopback-1",
          name: "扬声器回环",
          is_default: true,
          status: "available",
          error_type: null,
          error_message: null
        }
      ],
      selected: {
        mode: "manual",
        microphone_id: "mic-old-drifted-guid",
        microphone_name: "USB 麦克风",
        speaker_loopback_id: null,
        speaker_loopback_name: null
      }
    });

    const { unmount } = render(
      <AudioDeviceSettingsPanel
        applyResult={null}
        baseUrl="http://localhost"
        onDirtyChange={onDirtyChange}
        onSaved={vi.fn()}
        settings={{
          ...createConsoleSettingsPayload(),
          audio_device_mode: "manual",
          audio_input_device_id: "mic-old-drifted-guid",
          audio_input_device_name: "USB 麦克风",
          audio_output_reference_device_id: null,
          audio_output_reference_device_name: null
        } as ConsoleSettings}
      />
    );

    await screen.findByRole("option", { name: /USB 麦克风 · 可用/ });
    expect((screen.getByLabelText("麦克风") as HTMLSelectElement).value).toBe("mic-new-guid");

    // 单独修改扬声器参考时，未触碰的麦克风仍须保持按名称回退命中且允许提交保存。
    fireEvent.change(screen.getByLabelText("扬声器参考（回声消除）"), { target: { value: "loopback-1" } });
    expect((screen.getByLabelText("麦克风") as HTMLSelectElement).value).toBe("mic-new-guid");
    expect((screen.getByRole("button", { name: "更改音频设备" }) as HTMLButtonElement).disabled).toBe(false);
    unmount();

    // 离线麦克风场景下单独修改扬声器参考，麦克风仍保留「远程音频 · 当前未连接」占位与引导文案。
    vi.mocked(fetchAudioDevices).mockResolvedValueOnce({
      ...devices,
      speaker_loopbacks: [
        {
          id: "loopback-1",
          name: "扬声器回环",
          is_default: true,
          status: "available",
          error_type: null,
          error_message: null
        }
      ]
    });
    render(
      <AudioDeviceSettingsPanel
        applyResult={null}
        baseUrl="http://localhost"
        onSaved={vi.fn()}
        settings={{
          ...createConsoleSettingsPayload(),
          audio_device_mode: "manual",
          audio_input_device_id: "rdp-offline-mic",
          audio_input_device_name: "远程音频",
          audio_output_reference_device_id: null,
          audio_output_reference_device_name: null
        } as ConsoleSettings}
      />
    );

    await screen.findByRole("option", { name: "远程音频 · 当前未连接" });
    fireEvent.change(screen.getByLabelText("扬声器参考（回声消除）"), { target: { value: "loopback-1" } });
    expect(screen.getByRole("option", { name: "远程音频 · 当前未连接" })).toBeTruthy();
    expect((screen.getByLabelText("麦克风") as HTMLSelectElement).value).toBe("rdp-offline-mic");
    expect(screen.getByText(/上次保存的麦克风「远程音频」当前未连接/)).toBeTruthy();
  });
});
