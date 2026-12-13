import {
  describeMaterialFailure,
  type MaterialFailureReport,
  type MaterialFailureReportItem,
  type MaterialFailureReportSnapshot
} from "../../shared/materialFeedback";
import type { MaterialAdmission } from "./materialsClient";

const MATERIAL_DELIVERY_FEEDBACK_CHANNEL = "avatar:material-delivery-feedback";
const MATERIAL_FAILURE_REPORT_CHANNEL = "chat:material-failure-report-changed";

export type MaterialDeliveryFeedback =
  | {
      operation: "add";
      kind: "progress" | "success" | "warning";
      addedCount: number;
      submittedCount: number;
      text: string;
      sound?: "upload";
    }
  | {
      operation: "remove";
      kind: "success";
      text: string;
      sound: "delete";
    }
  | {
      operation: "preflight";
      kind: "warning";
      text: string;
    };

type FeedbackWindow = {
  isDestroyed(): boolean;
  isVisible?(): boolean;
  webContents: {
    send(channel: string, payload: unknown): void;
  };
};

type MaterialDeliveryFeedbackServiceOptions = {
  getAvatarWindow(): FeedbackWindow | null;
  getChatWindow(): FeedbackWindow | null;
  /** 窗口均不可见或被遮挡时，用于选区快捷键的静默系统通知兜底。 */
  onBackgroundNotification?(feedback: MaterialDeliveryFeedback): void;
};

export type MaterialPreflightFailure = {
  materialId: string;
  displayName: string;
  reason: string;
};

type MaterialFeedbackDeliveryOptions = {
  pushToChat?: boolean;
};

export type MaterialDeliveryFeedbackService = {
  notifyMaterialAdmission(
    admission: MaterialAdmission,
    returnTarget?: "avatar" | "chat"
  ): MaterialDeliveryFeedback | null;
  notifyMaterialProgress(
    text: string,
    submittedCount?: number,
    options?: MaterialFeedbackDeliveryOptions
  ): MaterialDeliveryFeedback;
  notifyMaterialWarning(
    text: string,
    options?: MaterialFeedbackDeliveryOptions
  ): MaterialDeliveryFeedback;
  notifyMaterialRemoved(displayName: string): MaterialDeliveryFeedback;
  notifyMaterialPreflightFailures(items: MaterialPreflightFailure[]): MaterialDeliveryFeedback | null;
  /** 窗口不可见时通过系统通知补发一条不抢焦反馈（用于全局选区采集）。 */
  notifySelectionFallbackIfHidden(feedback: MaterialDeliveryFeedback | null): void;
  currentFailureReport(): MaterialFailureReportSnapshot;
  clearFailureReport(): void;
};

/**
 * 创建材料瞬时反馈和聊天失败报告的唯一运行期状态服务。
 *
 * @param options 当前头像与聊天窗口读取函数。
 * @returns 材料反馈发布、报告读取和生命周期清理能力。
 */
export function createMaterialDeliveryFeedbackService(
  options: MaterialDeliveryFeedbackServiceOptions
): MaterialDeliveryFeedbackService {
  let failureReport: MaterialFailureReport | null = null;
  let failureReportRevision = 0;

  function notify(
    avatarFeedback: MaterialDeliveryFeedback,
    chatFeedback: MaterialDeliveryFeedback = avatarFeedback,
    deliveryOptions: { returnTarget?: "avatar" | "chat"; pushToChat?: boolean } = {}
  ): MaterialDeliveryFeedback {
    const returnTarget = deliveryOptions.returnTarget ?? "avatar";
    const pushToChat = deliveryOptions.pushToChat ?? true;
    const avatarWindow = options.getAvatarWindow();
    if (avatarWindow && !avatarWindow.isDestroyed()) {
      avatarWindow.webContents.send(MATERIAL_DELIVERY_FEEDBACK_CHANNEL, avatarFeedback);
    }
    const chatWindow = options.getChatWindow();
    if (pushToChat && chatWindow && !chatWindow.isDestroyed()) {
      chatWindow.webContents.send(MATERIAL_DELIVERY_FEEDBACK_CHANNEL, chatFeedback);
    }
    return returnTarget === "chat" ? chatFeedback : avatarFeedback;
  }

  function setFailureReport(nextReport: MaterialFailureReport | null): void {
    failureReport = nextReport;
    failureReportRevision += 1;
    const snapshot = { revision: failureReportRevision, report: failureReport };
    const chatWindow = options.getChatWindow();
    if (chatWindow && !chatWindow.isDestroyed()) {
      chatWindow.webContents.send(MATERIAL_FAILURE_REPORT_CHANNEL, snapshot);
    }
  }

  return {
    notifyMaterialAdmission(admission, returnTarget = "avatar") {
      const reportItems = admission.issues.flatMap(issue => (
        issue.category === "duplicate" ? [] : [{
          displayName: issue.displayName,
          category: issue.category,
          reason: issue.reason,
          message: describeMaterialFailure(issue.reason)
        } satisfies MaterialFailureReportItem]
      ));
      setFailureReport(reportItems.length > 0 ? { phase: "admission", items: reportItems } : null);
      const avatarFeedback = buildMaterialDeliveryFeedback(admission, "avatar");
      if (!avatarFeedback) {
        return null;
      }
      const chatFeedback = buildMaterialDeliveryFeedback(admission, "chat") ?? avatarFeedback;
      // Chat 自身通过 materials:add-staged invoke 同步消费返回 feedback（并可能替换为长粘贴专属提示），
      // 不再向 chatWindow 重复异步 webContents.send，避免异步广播晚到覆盖刚展示的专属提示。
      return notify(avatarFeedback, chatFeedback, {
        returnTarget,
        pushToChat: returnTarget !== "chat"
      });
    },

    notifyMaterialProgress(text, submittedCount = 0, deliveryOptions) {
      setFailureReport(null);
      const progressFeedback: MaterialDeliveryFeedback = {
        operation: "add",
        kind: "progress",
        addedCount: 0,
        submittedCount,
        text
      };
      return notify(progressFeedback, progressFeedback, {
        pushToChat: deliveryOptions?.pushToChat ?? true
      });
    },

    notifyMaterialWarning(text, deliveryOptions) {
      const warningFeedback: MaterialDeliveryFeedback = {
        operation: "add",
        kind: "warning",
        addedCount: 0,
        submittedCount: 0,
        text
      };
      return notify(warningFeedback, warningFeedback, {
        pushToChat: deliveryOptions?.pushToChat ?? true
      });
    },

    notifyMaterialRemoved(displayName) {
      return notify({
        operation: "remove",
        kind: "success",
        text: `“${displayName}”已删除`,
        sound: "delete"
      });
    },

    notifyMaterialPreflightFailures(items) {
      if (items.length === 0) {
        return null;
      }
      const reportItems = items.map(item => ({
        materialId: item.materialId,
        displayName: item.displayName,
        category: "unreadable" as const,
        reason: item.reason,
        message: describeMaterialFailure(item.reason)
      }));
      setFailureReport({ phase: "preflight", items: reportItems });
      const avatarText = reportItems.length === 1
        ? `“${reportItems[0].displayName}”${reportItems[0].message}，已从本轮材料移除`
        : `${reportItems.length} 项材料检查失败，已移除，打开聊天查看原因`;
      // 用户已在聊天窗口内时，不应提示“打开聊天查看原因”，直接指引看上方失败详情。
      const chatText = reportItems.length === 1
        ? avatarText
        : `${reportItems.length} 项材料检查失败，已移除，请查看上方详情`;
      return notify(
        { operation: "preflight", kind: "warning", text: avatarText },
        { operation: "preflight", kind: "warning", text: chatText }
      );
    },

    notifySelectionFallbackIfHidden(feedback) {
      if (!feedback || feedback.kind === "progress" || !options.onBackgroundNotification) {
        return;
      }
      const avatarWindow = options.getAvatarWindow();
      const chatWindow = options.getChatWindow();
      const avatarVisible = Boolean(avatarWindow && !avatarWindow.isDestroyed() && (avatarWindow.isVisible?.() ?? true));
      const chatVisible = Boolean(chatWindow && !chatWindow.isDestroyed() && (chatWindow.isVisible?.() ?? false));
      if (!avatarVisible && !chatVisible) {
        options.onBackgroundNotification(feedback);
      }
    },

    currentFailureReport() {
      return { revision: failureReportRevision, report: failureReport };
    },

    clearFailureReport() {
      setFailureReport(null);
    }
  };
}

/**
 * 根据真实批次结果生成头像或聊天窗口使用的瞬时反馈。
 *
 * Args:
 *   admission: Backend 返回并由 Desktop 严格校验的接纳结果。
 *   target: 目标展示窗口，聊天窗内不再提示“打开聊天查看原因”。
 * Returns:
 *   空提交返回 null，其余返回带确定音效策略的添加反馈。
 */
export function buildMaterialDeliveryFeedback(
  admission: MaterialAdmission,
  target: "avatar" | "chat" = "avatar"
): MaterialDeliveryFeedback | null {
  if (admission.submittedCount === 0) {
    return null;
  }

  const failedIssues = admission.issues.filter(item => item.category !== "duplicate");
  const rejectedCount = admission.unsupportedCount + admission.unreadableCount + admission.duplicateCount;
  const detailSuffix = target === "chat" ? "请查看上方详情" : "打开聊天查看原因";
  let text: string;
  if (failedIssues.length === 1 && admission.addedCount === 0 && admission.duplicateCount === 0) {
    const issue = failedIssues[0];
    text = `“${issue.displayName}”${describeMaterialFailure(issue.reason)}，未添加`;
  } else if (failedIssues.length > 0) {
    text = admission.addedCount > 0
      ? `已添加 ${admission.addedCount} 项，${failedIssues.length} 项未添加，${detailSuffix}`
      : `${failedIssues.length} 项材料未添加，${detailSuffix}`;
  } else if (admission.duplicateCount === admission.submittedCount) {
    text = "所选内容已在本轮材料中";
  } else {
    const segments = admission.addedCount > 0 ? [`已添加 ${admission.addedCount} 项`] : [];
    if (admission.duplicateCount > 0) {
      segments.push(`${admission.duplicateCount} 项已在本轮材料中`);
    }
    text = segments.join("，");
  }

  return {
    operation: "add",
    kind: rejectedCount > 0 ? "warning" : "success",
    addedCount: admission.addedCount,
    submittedCount: admission.submittedCount,
    text,
    ...(admission.addedCount > 0 ? { sound: "upload" as const } : {})
  };
}
