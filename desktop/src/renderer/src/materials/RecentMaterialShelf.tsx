import { useEffect, useRef, useState } from "react";
import { Check, ChevronRight, Copy, FolderOpen } from "lucide-react";
import type { RecentMaterial, RecentMaterialStatus } from "./materialTypes";
import { useInlineConfirm } from "../chat/useInlineConfirm";

export type RecentMaterialShelfProps = {
  materials: RecentMaterial[];
  refresh(): Promise<void>;
  forget(path: string): Promise<void>;
  onOpenPath?(path: string): Promise<void>;
};

type PathActionFeedback = {
  kind: "copied" | "failed";
  text: string;
};

/**
 * 展示 NearMate 当前仍能直接定位的近期本地材料。
 * 默认收起为紧凑摘要条以保留聊天阅读视野，展开时自动刷新一次状态（遵循 ADR-0065 不持续轮询）。
 *
 * Args:
 *   props: Backend 权威快照中的近期材料，以及刷新、忘记和定位命令。
 *
 * Returns:
 *   没有近期材料时不占空间；否则返回可折叠的近期路径能力列表。
 */
export function RecentMaterialShelf({
  materials,
  refresh,
  forget,
  onOpenPath
}: RecentMaterialShelfProps) {
  const [isExpanded, setIsExpanded] = useState(false);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const isRefreshingRef = useRef(false);
  const [forgettingPaths, setForgettingPaths] = useState<Set<string>>(() => new Set());
  const forgettingPathsRef = useRef<Set<string>>(new Set());
  const [pathFeedback, setPathFeedback] = useState<Record<string, PathActionFeedback>>({});
  const pathFeedbackTimersRef = useRef<Map<string, number>>(new Map());
  const forgetConfirm = useInlineConfirm();

  useEffect(() => () => {
    for (const timer of pathFeedbackTimersRef.current.values()) {
      window.clearTimeout(timer);
    }
    pathFeedbackTimersRef.current.clear();
  }, []);

  if (materials.length === 0) {
    return null;
  }

  const unavailableCount = materials.filter(item => item.status !== "available").length;

  async function runRefresh(): Promise<void> {
    if (isRefreshingRef.current) {
      return;
    }
    isRefreshingRef.current = true;
    setIsRefreshing(true);
    try {
      await refresh();
    } catch {
      // runtime 统一展示错误；列表只恢复按钮，让用户可以再次刷新。
    } finally {
      isRefreshingRef.current = false;
      setIsRefreshing(false);
    }
  }

  function toggleExpanded(): void {
    const nextExpanded = !isExpanded;
    setIsExpanded(nextExpanded);
    if (!nextExpanded) {
      forgetConfirm.reset();
      return;
    }
    // 遵循 ADR-0065：仅在打开列表时按需刷新一次，避免后台定时扫描本地文件系统。
    void runRefresh();
  }

  function showPathFeedback(path: string, feedback: PathActionFeedback): void {
    const existingTimer = pathFeedbackTimersRef.current.get(path);
    if (existingTimer !== undefined) {
      window.clearTimeout(existingTimer);
    }
    setPathFeedback(current => ({ ...current, [path]: feedback }));
    const timer = window.setTimeout(() => {
      pathFeedbackTimersRef.current.delete(path);
      setPathFeedback(current => {
        if (current[path] !== feedback) {
          return current;
        }
        const next = { ...current };
        delete next[path];
        return next;
      });
    }, 2200);
    pathFeedbackTimersRef.current.set(path, timer);
  }

  async function copyPath(path: string): Promise<void> {
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("clipboard_unavailable");
      }
      await navigator.clipboard.writeText(path);
      showPathFeedback(path, { kind: "copied", text: "路径已复制" });
    } catch {
      showPathFeedback(path, { kind: "failed", text: "复制路径失败" });
    }
  }

  async function openPath(path: string): Promise<void> {
    try {
      if (!onOpenPath) {
        throw new Error("open_path_unavailable");
      }
      await onOpenPath(path);
    } catch {
      showPathFeedback(path, { kind: "failed", text: "无法打开所在文件夹" });
    }
  }

  async function runForget(path: string): Promise<void> {
    if (forgettingPathsRef.current.has(path)) {
      return;
    }
    forgettingPathsRef.current.add(path);
    setForgettingPaths(current => new Set(current).add(path));
    try {
      await forget(path);
    } catch {
      // runtime 保留原快照并展示统一错误；这里只恢复可重试状态。
    } finally {
      forgettingPathsRef.current.delete(path);
      setForgettingPaths(current => {
        const next = new Set(current);
        next.delete(path);
        return next;
      });
    }
  }

  return (
    <section
      className="recent-material-shelf"
      data-expanded={isExpanded ? "true" : "false"}
      aria-label="NearMate 当前记得"
    >
      <div className="recent-material-shelf-header">
        <button
          type="button"
          className="recent-material-shelf-toggle"
          aria-expanded={isExpanded}
          onClick={toggleExpanded}
        >
          <ChevronRight className="recent-material-shelf-chevron" size={14} aria-hidden="true" />
          <strong>NearMate 当前记得</strong>
          <span className="recent-material-shelf-count">{materials.length} 项</span>
          {unavailableCount > 0 ? (
            <span className="recent-material-shelf-alert">{unavailableCount} 项异常</span>
          ) : null}
        </button>
        {isExpanded ? (
          <button
            type="button"
            disabled={isRefreshing}
            onClick={() => void runRefresh()}
          >
            {isRefreshing ? "刷新中…" : "刷新"}
          </button>
        ) : null}
      </div>
      {isExpanded ? (
        <ul className="recent-material-list">
          {materials.map(material => {
            const isForgetting = forgettingPaths.has(material.path);
            const isForgetArmed = forgetConfirm.isArmed(material.path);
            const feedback = pathFeedback[material.path];
            return (
              <li key={material.path} className="recent-material-item" data-status={material.status}>
                <div className="recent-material-main">
                  <span className="recent-material-name" title={material.display_name}>
                    {material.display_name}
                  </span>
                  <span
                    className="recent-material-meta"
                    title={material.status !== "available" ? "该路径当前不可直接使用，可点击忘记移除" : undefined}
                  >
                    {material.node_kind === "directory" ? "目录" : "文件"}
                    <span aria-hidden="true"> · </span>
                    {recentMaterialStatusLabel(material.status)}
                  </span>
                </div>
                <button
                  type="button"
                  className={isForgetArmed ? "recent-material-forget is-confirm" : "recent-material-forget"}
                  aria-label={isForgetArmed ? `确认忘记 ${material.display_name}` : `忘记 ${material.display_name}`}
                  disabled={isForgetting}
                  onClick={() => {
                    if (!isForgetArmed) {
                      forgetConfirm.arm(material.path);
                      return;
                    }
                    forgetConfirm.reset();
                    void runForget(material.path);
                  }}
                >
                  {isForgetting ? "处理中…" : isForgetArmed ? "确认忘记" : "忘记"}
                </button>
                <details className="recent-material-path">
                  <summary>查看路径</summary>
                  <code>{material.path}</code>
                  <div className="recent-material-path-actions">
                    <button
                      type="button"
                      className="recent-material-path-button"
                      aria-label={`复制 ${material.display_name} 路径`}
                      onClick={() => void copyPath(material.path)}
                    >
                      {feedback?.kind === "copied"
                        ? <Check size={12} aria-hidden="true" />
                        : <Copy size={12} aria-hidden="true" />}
                      <span>复制路径</span>
                    </button>
                    {onOpenPath && material.status === "available" ? (
                      <button
                        type="button"
                        className="recent-material-path-button"
                        aria-label={`打开 ${material.display_name} 所在文件夹`}
                        onClick={() => void openPath(material.path)}
                      >
                        <FolderOpen size={12} aria-hidden="true" />
                        <span>打开所在文件夹</span>
                      </button>
                    ) : null}
                    {feedback ? (
                      <small className="recent-material-path-feedback" data-kind={feedback.kind} role="status">
                        {feedback.text}
                      </small>
                    ) : null}
                  </div>
                </details>
              </li>
            );
          })}
        </ul>
      ) : null}
    </section>
  );
}

/**
 * 把 Backend 稳定状态转换成用户能理解的短文案。
 *
 * Args:
 *   status: Backend 对路径根节点做轻量检查后的状态。
 *
 * Returns:
 *   近期材料列表使用的中文状态名称。
 */
function recentMaterialStatusLabel(status: RecentMaterialStatus): string {
  const labels: Record<RecentMaterialStatus, string> = {
    available: "可用",
    missing: "路径不存在",
    type_changed: "类型已变化",
    unsafe: "路径不安全",
    unreadable: "无法读取"
  };
  return labels[status];
}
