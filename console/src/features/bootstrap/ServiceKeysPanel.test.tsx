import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { BootstrapStatus, QWeatherApiKeyPayload } from "../../api/contracts/bootstrap";
import { ServiceKeysPanel } from "./ServiceKeysPanel";

function createStatus(hasQWeather = false): BootstrapStatus {
  return {
    llm: { is_ready: true, missing: [], errors: [] },
    voice: {
      provider: "local_streamvox",
      is_ready: true,
      phase: "ready",
      model_id: "qwen3-tts-clone-0.6b-gguf",
      role_name: "huohua",
      has_confirmed_voice: true
    },
    has_qweather_api_key: hasQWeather,
    is_initialized: true
  };
}

type PanelOverrides = {
  status?: BootstrapStatus;
  errorMessage?: string | null;
  successMessage?: string | null;
  onQWeatherSubmit?: (payload: QWeatherApiKeyPayload) => Promise<boolean>;
  onQWeatherDelete?: () => Promise<boolean>;
  onDirtyChange?: (dirty: boolean) => void;
};

function renderPanel(overrides: PanelOverrides = {}) {
  return render(
    <ServiceKeysPanel
      description="配置可选的天气查询服务。"
      errorMessage={overrides.errorMessage ?? null}
      isSaving={false}
      onDirtyChange={overrides.onDirtyChange}
      onQWeatherDelete={overrides.onQWeatherDelete}
      onQWeatherSubmit={overrides.onQWeatherSubmit ?? vi.fn(async () => true)}
      status={overrides.status ?? createStatus(false)}
      successMessage={overrides.successMessage ?? null}
      title="扩展服务"
    />
  );
}

describe("ServiceKeysPanel", () => {
  it("和风天气单独保存失败时保留输入，成功后清空", async () => {
    const onQWeatherSubmit = vi.fn()
      .mockResolvedValueOnce(false)
      .mockResolvedValueOnce(true);
    renderPanel({ onQWeatherSubmit });

    fireEvent.change(screen.getByLabelText("和风天气 API Host"), { target: { value: " abc1234xyz.def.qweatherapi.com " } });
    fireEvent.change(screen.getByLabelText("和风天气 API Key"), { target: { value: " qweather-key " } });
    fireEvent.click(screen.getByRole("button", { name: "验证并保存" }));

    await waitFor(() => expect(onQWeatherSubmit).toHaveBeenCalledWith({
      qweather_api_host: "abc1234xyz.def.qweatherapi.com",
      qweather_api_key: "qweather-key"
    }));
    // 第一次保存失败，输入内容必须保留，避免用户重新填写。
    expect((screen.getByLabelText("和风天气 API Key") as HTMLInputElement).value).toBe(" qweather-key ");

    fireEvent.click(screen.getByRole("button", { name: "验证并保存" }));
    await waitFor(() => expect(onQWeatherSubmit).toHaveBeenCalledTimes(2));
    await waitFor(() => {
      expect((screen.getByLabelText("和风天气 API Host") as HTMLInputElement).value).toBe("");
      expect((screen.getByLabelText("和风天气 API Key") as HTMLInputElement).value).toBe("");
    });
  });

  it("支持切换 API Key 明文可见性，且已配置时通过二次确认清除密钥", async () => {
    const onQWeatherDelete = vi.fn(async () => true);
    renderPanel({ status: createStatus(true), onQWeatherDelete });

    const keyInput = screen.getByLabelText("和风天气 API Key") as HTMLInputElement;
    expect(keyInput.type).toBe("password");
    fireEvent.click(screen.getByRole("button", { name: "显示和风天气 API Key" }));
    expect(keyInput.type).toBe("text");

    fireEvent.click(screen.getByRole("button", { name: "清除已保存配置" }));
    expect(screen.getByRole("dialog", { name: "清除和风天气配置？" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "确认清除" }));

    await waitFor(() => expect(onQWeatherDelete).toHaveBeenCalledOnce());
  });

  it("服务层已带操作失败前缀时不再叠加和风天气配置失败双前缀", () => {
    renderPanel({ errorMessage: "清除和风天气密钥失败：服务暂时不可用" });

    expect(screen.getByRole("alert").textContent).toBe("清除和风天气密钥失败：服务暂时不可用");
  });

  it("清除和风天气密钥失败时保持确认弹窗打开并在弹窗内显示错误；输入草稿支持放弃修改", async () => {
    const onDirtyChange = vi.fn();
    const onQWeatherDelete = vi.fn(async () => false);
    renderPanel({
      status: createStatus(true),
      errorMessage: "清除和风天气密钥失败：密钥存储不可写",
      onQWeatherDelete,
      onDirtyChange
    });

    expect(onDirtyChange).toHaveBeenLastCalledWith(false);
    fireEvent.change(screen.getByLabelText("和风天气 API Host"), { target: { value: "draft.qweatherapi.com" } });
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);
    fireEvent.click(screen.getByRole("button", { name: "放弃修改" }));
    expect((screen.getByLabelText("和风天气 API Host") as HTMLInputElement).value).toBe("");
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);

    fireEvent.click(screen.getByRole("button", { name: "清除已保存配置" }));
    const dialog = screen.getByRole("dialog", { name: "清除和风天气配置？" });
    fireEvent.click(within(dialog).getByRole("button", { name: "确认清除" }));

    await waitFor(() => expect(onQWeatherDelete).toHaveBeenCalledOnce());
    expect(screen.getByRole("dialog", { name: "清除和风天气配置？" })).toBeTruthy();
    expect(within(dialog).getByRole("alert").textContent).toContain("密钥存储不可写");
  });
});
