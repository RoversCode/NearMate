import { describe, expect, it, vi } from "vitest";

import { HttpApiError, fetchJson } from "./httpClient";

describe("httpClient", () => {
  it("保留设置版本冲突的结构化 detail，供页面刷新权威快照", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            detail: {
              code: "settings_revision_conflict",
              expected_revision: 8,
              actual_revision: 9
            }
          }),
          {
            status: 409,
            headers: { "Content-Type": "application/json" }
          }
        )
      )
    );

    const request = fetchJson("http://localhost", "/api/settings", "保存设置失败");

    await expect(request).rejects.toMatchObject({
      name: "HttpApiError",
      status: 409,
      detail: "设置已被其他操作更新（当前版本 9，提交版本 8），请刷新后重试"
    });
    await expect(request).rejects.toThrow("保存设置失败：设置已被其他操作更新");
    vi.unstubAllGlobals();
  });

  it("把 FastAPI 校验错误数组转换成字段和原因", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            detail: [
              { loc: ["body", "settings", "max_turns"], msg: "Input should be a valid integer" },
              { loc: ["body", "settings", "model"], msg: "String should have at least 1 character" }
            ]
          }),
          {
            status: 422,
            headers: { "Content-Type": "application/json" }
          }
        )
      )
    );

    try {
      await fetchJson("http://localhost", "/api/background-agent/config", "保存后台助手配置失败");
      throw new Error("expected fetchJson to reject");
    } catch (error) {
      expect(error).toBeInstanceOf(HttpApiError);
      expect((error as HttpApiError).message).toContain("body.settings.max_turns: Input should be a valid integer");
      expect((error as HttpApiError).message).toContain("body.settings.model: String should have at least 1 character");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("保留外部天气服务 503 的可重试提示，不把它折叠成 HTTP 状态码", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            detail: {
              code: "qweather_tls_connection_failed",
              message: "和风天气验证暂时失败，密钥尚未保存：天气服务 TLS 连接失败，请检查 API Host、系统代理和网络后重试。",
              retryable: true
            }
          }),
          {
            status: 503,
            headers: { "Content-Type": "application/json" }
          }
        )
      )
    );

    try {
      await fetchJson("http://localhost", "/api/service-keys/qweather", "保存和风天气密钥失败");
      throw new Error("expected fetchJson to reject");
    } catch (error) {
      expect(error).toBeInstanceOf(HttpApiError);
      expect(error).toMatchObject({
        status: 503,
        detail: "和风天气验证暂时失败，密钥尚未保存：天气服务 TLS 连接失败，请检查 API Host、系统代理和网络后重试。"
      });
      expect((error as HttpApiError).message).toContain("请检查 API Host、系统代理和网络后重试");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("网络层断连时把浏览器英文 Failed to fetch 转成中文服务连接提示", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));

    try {
      await expect(fetchJson("http://localhost", "/api/audio/devices", "读取音频设备失败")).rejects.toThrow(
        "读取音频设备失败：无法连接到 NearMate 本地服务，请确认服务正在运行后重试"
      );
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("主动取消的 AbortError 原样透传，不误报为服务断连", async () => {
    const abortError = new DOMException("The user aborted a request.", "AbortError");
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(abortError));

    try {
      await expect(fetchJson("http://localhost", "/api/console/activities", "读取任务列表失败")).rejects.toBe(
        abortError
      );
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("detail.errors 为无顶层 message 的结构化校验对象数组时提取可读字段错误，而非回退英文错误码", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            detail: {
              code: "validation_failed",
              errors: [{ loc: ["body", "audio_input_device_id"], msg: "String should not be empty" }]
            }
          }),
          {
            status: 422,
            headers: { "Content-Type": "application/json" }
          }
        )
      )
    );

    try {
      await expect(fetchJson("http://localhost", "/api/audio/devices", "保存音频设备失败")).rejects.toThrow(
        "保存音频设备失败：body.audio_input_device_id: String should not be empty"
      );
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("本地 URL 构造非法 TypeError 保留原始异常，不误报为本地服务未启动", async () => {
    const invalidUrlError = new TypeError("Failed to construct 'URL': Invalid URL");
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(invalidUrlError));

    try {
      await expect(fetchJson("http://localhost", "/api/settings", "读取设置失败")).rejects.toBe(invalidUrlError);
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
