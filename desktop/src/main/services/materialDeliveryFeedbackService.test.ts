import { describe, expect, it, vi } from "vitest";
import type { MaterialAdmission } from "./materialsClient";
import {
  buildMaterialDeliveryFeedback,
  createMaterialDeliveryFeedbackService
} from "./materialDeliveryFeedbackService";

describe("materialDeliveryFeedbackService", () => {
  it("全部成功时播放上传音效并显示真实添加数", () => {
    expect(buildMaterialDeliveryFeedback(admission({ addedCount: 3, submittedCount: 3 }))).toEqual({
      operation: "add",
      kind: "success",
      addedCount: 3,
      submittedCount: 3,
      text: "已添加 3 项",
      sound: "upload"
    });
  });

  it("混合接纳生成可行动摘要并保存不含重复项的失败报告", () => {
    const avatarSend = vi.fn();
    const chatSend = vi.fn();
    const service = createMaterialDeliveryFeedbackService({
      getAvatarWindow: () => windowPort(avatarSend),
      getChatWindow: () => windowPort(chatSend)
    });
    const result = admission({
      submittedCount: 4,
      addedCount: 1,
      unsupportedCount: 1,
      unreadableCount: 1,
      duplicateCount: 1,
      issues: [
        issue(1, "bad.exe", "unsupported", "unsupported_extension"),
        issue(2, "empty.txt", "unreadable", "empty_file"),
        issue(3, "a.md", "duplicate", "duplicate")
      ]
    });

    expect(service.notifyMaterialAdmission(result)).toMatchObject({
      operation: "add",
      kind: "warning",
      text: "已添加 1 项，2 项未添加，打开聊天查看原因",
      sound: "upload"
    });
    expect(service.currentFailureReport()).toEqual({
      revision: 1,
      report: {
        phase: "admission",
        items: [
          expect.objectContaining({ displayName: "bad.exe", message: "暂不支持此类文件格式" }),
          expect.objectContaining({ displayName: "empty.txt", message: "文件内容为空" })
        ]
      }
    });
    expect(chatSend).toHaveBeenCalledWith(
      "chat:material-failure-report-changed",
      service.currentFailureReport()
    );
  });

  it("单项失败点名材料和原因且不携带音效", () => {
    expect(buildMaterialDeliveryFeedback(admission({
      submittedCount: 1,
      unreadableCount: 1,
      issues: [issue(0, "报告.pdf", "unreadable", "invalid_or_encrypted_pdf")]
    }))).toEqual({
      operation: "add",
      kind: "warning",
      addedCount: 0,
      submittedCount: 1,
      text: "“报告.pdf”文件已损坏或加密，未添加"
    });
  });

  it("删除成功清理旧报告并发布一次删除音效", () => {
    const send = vi.fn();
    const service = createMaterialDeliveryFeedbackService({
      getAvatarWindow: () => windowPort(send),
      getChatWindow: () => null
    });

    expect(service.notifyMaterialRemoved("报告.pdf")).toEqual({
      operation: "remove",
      kind: "success",
      text: "“报告.pdf”已删除",
      sound: "delete"
    });
    expect(send).toHaveBeenLastCalledWith("avatar:material-delivery-feedback", {
      operation: "remove",
      kind: "success",
      text: "“报告.pdf”已删除",
      sound: "delete"
    });
  });

  it("异步预检失败使用相同原因目录且不携带音效", () => {
    const service = createMaterialDeliveryFeedbackService({
      getAvatarWindow: () => null,
      getChatWindow: () => null
    });

    expect(service.notifyMaterialPreflightFailures([{
      materialId: "material-1",
      displayName: "图片.png",
      reason: "invalid_image"
    }])).toEqual({
      operation: "preflight",
      kind: "warning",
      text: "“图片.png”图片已损坏或格式与扩展名不一致，已从本轮材料移除"
    });
  });

  it("下一次材料操作开始时清除旧失败报告", () => {
    const service = createMaterialDeliveryFeedbackService({
      getAvatarWindow: () => null,
      getChatWindow: () => null
    });
    service.notifyMaterialPreflightFailures([{
      materialId: "material-1",
      displayName: "图片.png",
      reason: "invalid_image"
    }]);

    service.notifyMaterialProgress("正在检查 1 项…", 1);

    expect(service.currentFailureReport()).toEqual({ revision: 2, report: null });
  });

  it("混合接纳和预检失败在虚拟形象与聊天窗发送差异化引导文案，且 Chat 主动提交不再重复异步推送覆盖长粘贴提示", () => {
    const avatarSend = vi.fn();
    const chatSend = vi.fn();
    const service = createMaterialDeliveryFeedbackService({
      getAvatarWindow: () => windowPort(avatarSend),
      getChatWindow: () => windowPort(chatSend)
    });

    // Avatar 拖拽 / 选区快捷键触发（默认 target="avatar"）：双窗各自收到差异化提示。
    const avatarReturned = service.notifyMaterialAdmission(admission({
      submittedCount: 3,
      addedCount: 1,
      unsupportedCount: 2,
      issues: [
        issue(1, "a.exe", "unsupported", "unsupported_extension"),
        issue(2, "b.exe", "unsupported", "unsupported_extension")
      ]
    }));

    expect(avatarReturned).toMatchObject({
      text: "已添加 1 项，2 项未添加，打开聊天查看原因"
    });
    expect(avatarSend).toHaveBeenCalledWith(
      "avatar:material-delivery-feedback",
      expect.objectContaining({ text: "已添加 1 项，2 项未添加，打开聊天查看原因" })
    );
    expect(chatSend).toHaveBeenCalledWith(
      "avatar:material-delivery-feedback",
      expect.objectContaining({ text: "已添加 1 项，2 项未添加，请查看上方详情" })
    );

    // Chat 主动通过 materials:add-staged 提交（target="chat"）：同步返回 Chat 文案，
    // 仍推送失败报告和 Avatar 反馈，但不再向 Chat 重复推送瞬时 feedback 避免覆盖长粘贴提示。
    avatarSend.mockClear();
    chatSend.mockClear();
    const chatReturned = service.notifyMaterialAdmission(admission({
      submittedCount: 3,
      addedCount: 1,
      unsupportedCount: 2,
      issues: [
        issue(1, "a.exe", "unsupported", "unsupported_extension"),
        issue(2, "b.exe", "unsupported", "unsupported_extension")
      ]
    }), "chat");

    expect(chatReturned).toMatchObject({
      text: "已添加 1 项，2 项未添加，请查看上方详情"
    });
    expect(avatarSend).toHaveBeenCalledWith(
      "avatar:material-delivery-feedback",
      expect.objectContaining({ text: "已添加 1 项，2 项未添加，打开聊天查看原因" })
    );
    expect(chatSend).toHaveBeenCalledWith(
      "chat:material-failure-report-changed",
      expect.objectContaining({ report: expect.objectContaining({ phase: "admission" }) })
    );
    expect(chatSend).not.toHaveBeenCalledWith(
      "avatar:material-delivery-feedback",
      expect.anything()
    );

    avatarSend.mockClear();
    chatSend.mockClear();
    service.notifyMaterialPreflightFailures([
      { materialId: "m-1", displayName: "a.png", reason: "invalid_image" },
      { materialId: "m-2", displayName: "b.pdf", reason: "invalid_or_encrypted_pdf" }
    ]);
    expect(avatarSend).toHaveBeenCalledWith(
      "avatar:material-delivery-feedback",
      expect.objectContaining({ text: "2 项材料检查失败，已移除，打开聊天查看原因" })
    );
    expect(chatSend).toHaveBeenCalledWith(
      "avatar:material-delivery-feedback",
      expect.objectContaining({ text: "2 项材料检查失败，已移除，请查看上方详情" })
    );
  });

  it("仅当虚拟形象和聊天窗均不可见时，选区快捷键才走系统通知兜底反馈", () => {
    const onBackgroundNotification = vi.fn();
    let visible = false;
    const windowStub = {
      isDestroyed: () => false,
      isVisible: () => visible,
      webContents: { isDestroyed: () => false, send: vi.fn() }
    };
    const service = createMaterialDeliveryFeedbackService({
      getAvatarWindow: () => windowStub,
      getChatWindow: () => windowStub,
      onBackgroundNotification
    });
    const feedback = {
      operation: "add" as const,
      kind: "success" as const,
      addedCount: 1,
      submittedCount: 1,
      text: "已添加 1 项"
    };

    service.notifySelectionFallbackIfHidden(feedback);
    expect(onBackgroundNotification).toHaveBeenCalledWith(feedback);

    onBackgroundNotification.mockClear();
    visible = true;
    service.notifySelectionFallbackIfHidden(feedback);
    expect(onBackgroundNotification).not.toHaveBeenCalled();
  });
});

function admission(overrides: Partial<MaterialAdmission> = {}): MaterialAdmission {
  return {
    submittedCount: 0,
    addedCount: 0,
    unsupportedCount: 0,
    unreadableCount: 0,
    duplicateCount: 0,
    issues: [],
    ...overrides
  };
}

function issue(
  submittedIndex: number,
  displayName: string,
  category: "unsupported" | "unreadable" | "duplicate",
  reason: string
) {
  return { submittedIndex, displayName, category, reason };
}

function windowPort(send: ReturnType<typeof vi.fn>) {
  return {
    isDestroyed: () => false,
    webContents: { send }
  };
}
