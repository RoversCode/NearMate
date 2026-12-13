import { useCallback, useEffect, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { connectControlSocket } from "@/lib/controlSocket";
import { parseRuntimeInitializationStatus } from "./runtime-status";
import { useRuntimeInitialization } from "./useRuntimeInitialization";
import { RuntimeInitializationDialog } from "./RuntimeInitializationDialog";

type RuntimeInitializationGateProps = {
  children: ReactNode;
  /**
   * 当外层应用壳自行在主内容区统一展示断线横幅时传入。
   * 传入后门禁在 ready/idle 态不再在侧边栏上方渲染重复的整行提示条。
   */
  onReadyConnectionErrorChange?: (error: string | null, recheck: () => void) => void;
};

/**
 * 在必要运行时尚未装配完成时阻止业务页面挂载；就绪后断线仅做轻量提示，不打断用户当前页面。
 *
 * Args:
 *   children: idle 或 ready 状态下可继续使用的配置或控制台页面。
 *   onReadyConnectionErrorChange: 可选回调，将 ready/idle 态断线状态委托给应用壳统一展示。
 * Returns:
 *   连接提示、不可关闭的初始化窗口或带断线提示条的业务页面。
 */
export function RuntimeInitializationGate({
  children,
  onReadyConnectionErrorChange
}: RuntimeInitializationGateProps): JSX.Element {
  const { runtime, connectionError, retrying, accept, read, retry, setConnected } = useRuntimeInitialization(true);
  const triggerRecheck = useCallback(() => {
    void read();
  }, [read]);
  const normalizedConnectionError = connectionError.trim() ? connectionError : null;
  const isReadyOrIdle = runtime !== null && runtime.state !== "initializing" && runtime.state !== "failed";

  useEffect(() => {
    onReadyConnectionErrorChange?.(isReadyOrIdle ? normalizedConnectionError : null, triggerRecheck);
  }, [isReadyOrIdle, normalizedConnectionError, onReadyConnectionErrorChange, triggerRecheck]);

  useEffect(() => {
    const connection = connectControlSocket(window.location.origin, {
      onOpen() { setConnected(true); void read(); },
      onClose() { setConnected(false); void read(); },
      onMessage(message) {
        if (message.type !== "runtime.initialization_changed") return;
        try {
          accept(parseRuntimeInitializationStatus(message.payload));
        } catch {
          // 不完整事件无法证明组件已经就绪，重新读取完整快照。
          void read();
        }
      }
    }, "status");
    const refreshOnFocus = () => { void read(); };
    // 切离标签页时不必额外发请求，只在回到可见状态时校准。
    const refreshOnVisible = () => {
      if (document.visibilityState === "visible") {
        void read();
      }
    };
    window.addEventListener("focus", refreshOnFocus);
    document.addEventListener("visibilitychange", refreshOnVisible);
    return () => {
      connection.close();
      window.removeEventListener("focus", refreshOnFocus);
      document.removeEventListener("visibilitychange", refreshOnVisible);
    };
  }, [accept, read, setConnected]);

  if (runtime === null) {
    return (
      <main className="flex min-h-screen items-center justify-center p-6">
        <section className="w-full max-w-xl space-y-4 rounded-xl border bg-card p-6">
          <h1 className="text-xl font-semibold">正在连接 NearMate 本地服务</h1>
          <p role={connectionError ? "alert" : "status"} className="text-sm text-muted-foreground">
            {connectionError || "正在检查 NearMate 本地服务和初始化进度，请稍候…"}
          </p>
          {connectionError ? <Button variant="outline" onClick={() => void read()}>重新连接</Button> : null}
        </section>
      </main>
    );
  }

  // idle 表示配置尚未齐备，必须允许用户继续向导；真实准备和失败才阻断页面。
  if (runtime.state === "initializing" || runtime.state === "failed") {
    const isFailed = runtime.state === "failed";
    return (
      <div className="min-h-screen bg-background">
        <header className="border-b px-6 py-5">
          <p className="text-lg font-semibold">NearMate</p>
          <p className="mt-1 text-sm text-muted-foreground">
            {isFailed ? "初始化遇到问题，需要你确认或重试" : "正在准备你的桌面伙伴"}
          </p>
        </header>
        <RuntimeInitializationDialog
          connectionError={connectionError}
          onRead={() => void read()}
          onRetry={() => void retry()}
          retrying={retrying}
          runtime={runtime}
        />
      </div>
    );
  }

  const shouldShowLocalBanner = normalizedConnectionError !== null && onReadyConnectionErrorChange === undefined;
  return (
    <>
      {shouldShowLocalBanner ? (
        <div className="border-b bg-background px-4 py-2 sm:px-6">
          <div className="mx-auto max-w-6xl">
            <InlineBanner
              message={normalizedConnectionError}
              onRetry={triggerRecheck}
              retryLabel="重新检查"
              tone="warning"
            />
          </div>
        </div>
      ) : null}
      {children}
    </>
  );
}
