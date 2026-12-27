import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { AppHeader } from "./components/layout/AppHeader";
import { AppSidebar } from "./components/layout/AppSidebar";
import { StatusBadge } from "./components/layout/StatusBadge";
import { ConfirmDialog } from "./components/ui/ConfirmDialog";
import { InlineBanner } from "./components/ui/InlineBanner";
import { TooltipProvider } from "./components/ui/tooltip";
import { BootstrapSetupPage } from "./features/bootstrap/BootstrapSetupPage";
import {
  consoleSections,
  type ConsoleLoadState,
  type ConsoleSectionId,
  type ControlConnectionState
} from "./app/consoleTypes";
import { renderActiveSection } from "./app/renderActiveSection";
import { useConsoleActions } from "./app/useConsoleActions";
import { useConsoleData } from "./app/useConsoleData";
import { useConsoleNavigation } from "./app/useConsoleNavigation";
import { RuntimeInitializationGate } from "./features/runtime-initialization/RuntimeInitializationGate";
import { NEARMATE_CONSOLE_TITLE } from "./brand/brandIdentity";

/**
 * 渲染本地控制台应用壳层。
 *
 * Returns:
 *   根据 bootstrap 状态渲染首次初始化页或普通控制台工作台；运行时重建后保留本次向导的完成交接。
 */
export function App(): JSX.Element {
  // 运行时门禁会在运行时重建时卸载业务页面；交接意图放在这里，用户才能看完首次使用说明。
  const [onboardingActive, setOnboardingActive] = useState(false);
  const [runtimeConnectionError, setRuntimeConnectionError] = useState<string | null>(null);
  const recheckRuntimeRef = useRef<(() => void) | null>(null);

  const handleReadyConnectionErrorChange = useCallback((error: string | null, recheck: () => void) => {
    setRuntimeConnectionError(error);
    recheckRuntimeRef.current = recheck;
  }, []);

  const handleRecheckRuntime = useCallback(() => {
    recheckRuntimeRef.current?.();
  }, []);

  return (
    <RuntimeInitializationGate onReadyConnectionErrorChange={handleReadyConnectionErrorChange}>
      <ConsoleApplication
        onboardingActive={onboardingActive}
        onOnboardingChange={setOnboardingActive}
        onRecheckRuntime={handleRecheckRuntime}
        runtimeConnectionError={runtimeConnectionError}
      />
    </RuntimeInitializationGate>
  );
}

/**
 * 运行时完成状态检查后挂载首次配置或日常控制台。
 *
 * Args:
 *   onboardingActive: 本次首次向导是否仍等待用户主动进入控制台。
 *   onOnboardingChange: 在应用壳层保存向导交接意图的回调。
 *   onRecheckRuntime: 触发运行时门禁立即重新检查服务连接的回调。
 *   runtimeConnectionError: 运行时门禁在 ready/idle 态上报的断线说明。
 * Returns:
 *   首次设置、完成说明或普通管理页面；运行时阻断交给初始化门禁。
 */
function ConsoleApplication({
  onboardingActive,
  onOnboardingChange,
  onRecheckRuntime,
  runtimeConnectionError
}: {
  onboardingActive: boolean;
  onOnboardingChange: (active: boolean) => void;
  onRecheckRuntime: () => void;
  runtimeConnectionError: string | null;
}): JSX.Element {
  const baseUrl = window.location.origin;
  // 跟踪当前页是否有未保存表单草稿，切换主导航、浏览器后退或关闭标签页前弹出保护提示。
  const [isSectionDirty, setIsSectionDirty] = useState(false);
  const [switchingVoiceInSettings, setSwitchingVoiceInSettings] = useState(false);
  const [pendingNavSection, setPendingNavSection] = useState<ConsoleSectionId | null>(null);
  const isSectionDirtyRef = useRef(false);
  isSectionDirtyRef.current = isSectionDirty;

  const handleDirtyChange = useCallback((dirty: boolean) => {
    isSectionDirtyRef.current = dirty;
    setIsSectionDirty(dirty);
  }, []);

  const navigation = useConsoleNavigation({
    shouldBlockPopState: (nextNavState) => {
      if (!isSectionDirtyRef.current) {
        return false;
      }
      setPendingNavSection(nextNavState.sectionId);
      return true;
    }
  });
  const dataController = useConsoleData(baseUrl);
  const {
    consoleData,
    setConsoleData,
    bootstrapStatus,
    setBootstrapStatus,
    isConsoleAvailable,
    loadState,
    connectionState,
    loadConsoleData,
    loadCharacterCardData
  } = dataController;
  const actions = useConsoleActions({
    baseUrl,
    consoleData,
    setConsoleData,
    setBootstrapStatus,
    loadConsoleData
  });

  const restrictToStreamVox = bootstrapStatus !== null && !bootstrapStatus.is_initialized;
  // Only a switch started in this settings view may finish there. On reload,
  // a pending task is still recovered by the full voice manager.
  const keepVoicePicker = switchingVoiceInSettings && navigation.sectionId === "settings" &&
    isConsoleAvailable && bootstrapStatus?.voice.has_confirmed_voice === true;
  const activeSectionId: ConsoleSectionId = restrictToStreamVox && !keepVoicePicker ? "streamvox" : navigation.sectionId;

  useEffect(() => {
    // 只有从未确认过语音的用户才进入首次向导；既有用户切换模型时会暂时失去 is_initialized，但仍可管理语音。
    if (bootstrapStatus && !isConsoleAvailable && bootstrapStatus.voice.has_confirmed_voice !== true) {
      onOnboardingChange(true);
    }
  }, [bootstrapStatus, isConsoleAvailable, onOnboardingChange]);

  useEffect(() => {
    isSectionDirtyRef.current = false;
    setIsSectionDirty(false);
    setPendingNavSection(null);
  }, [activeSectionId, isConsoleAvailable, onboardingActive]);

  useEffect(() => {
    if (!isSectionDirty) {
      return;
    }
    const handleBeforeUnload = (event: BeforeUnloadEvent): void => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, [isSectionDirty]);

  useEffect(() => {
    if (
      navigation.sectionId === "character-cards" &&
      !onboardingActive &&
      bootstrapStatus?.is_initialized &&
      loadState.status === "ready"
    ) {
      void loadCharacterCardData(baseUrl);
    }
  }, [baseUrl, bootstrapStatus, loadState.status, navigation.sectionId, onboardingActive]);

  // 任一实时通道断连都统一收口为单一“重连中”状态，避免顶栏与门禁叠出两条断线横幅。
  const effectiveConnectionState: ControlConnectionState =
    connectionState === "reconnecting" || Boolean(runtimeConnectionError?.trim()) ? "reconnecting" : "connected";

  // 首屏失败或断线时给用户明确的重试入口，一次点击同时刷新运行时状态和页面数据。
  const retryLoadConsoleData = (): void => {
    onRecheckRuntime();
    void loadConsoleData(baseUrl);
  };

  const handleSelectSection = useCallback((nextSectionId: ConsoleSectionId): void => {
    if (nextSectionId === navigation.sectionId) {
      return;
    }
    if (isSectionDirty) {
      setPendingNavSection(nextSectionId);
      return;
    }
    navigation.navigate(nextSectionId);
  }, [isSectionDirty, navigation]);

  // bootstrap 状态是进入控制台的第一道门禁；状态未返回前只展示外壳，避免普通导航短暂暴露。
  if (bootstrapStatus === null) {
    return (
      <TooltipProvider>
        <SimpleShell
          connectionState={effectiveConnectionState}
          copy="正在检查首次初始化状态，确认前不会加载普通控制台页面。"
          loadState={loadState}
          onRetry={retryLoadConsoleData}
        />
      </TooltipProvider>
    );
  }

  // 首次未初始化、LLM 失效仍回到引导；已有管理会话在准备语音时保留当前页面。
  if (!isConsoleAvailable || onboardingActive) {
    return (
      <TooltipProvider>
        <SimpleShell
          connectionState={effectiveConnectionState}
          copy="跟随引导完成首次设置，让桌面角色能够与你聊天。"
          loadState={loadState}
          onRetry={retryLoadConsoleData}
        >
          <BootstrapSetupPage
            baseUrl={baseUrl}
            errorMessage={actions.llmSaveErrorMessage ?? actions.bootstrapSaveErrorMessage}
            isSaving={actions.isSavingLlm || actions.isSavingBootstrap}
            warningMessage={actions.llmSaveWarningMessage ?? actions.bootstrapSaveWarningMessage}
            llmConfig={consoleData.llmConfig}
            onClearFeedback={actions.clearLlmFeedback}
            onComplete={async () => {
              if (!bootstrapStatus.is_initialized) return;
              // 先完成整页加载再开放按需页面，避免角色卡在旧快照与新快照间重复请求。
              await loadConsoleData(baseUrl);
              onOnboardingChange(false);
            }}
            onLlmConfigSubmit={actions.handleSaveLlmConfig}
            status={bootstrapStatus}
            supportedLlmModels={consoleData.supportedLlmModels}
            onStatusChange={setBootstrapStatus}
          />
        </SimpleShell>
      </TooltipProvider>
    );
  }

  const activeSectionLabel =
    consoleSections.find((section) => section.id === activeSectionId)?.label ?? "控制台";

  return (
    <TooltipProvider>
      <div className="flex min-h-screen flex-col lg:flex-row">
        <AppSidebar
          activeSectionId={activeSectionId}
          onSelectSection={handleSelectSection}
          restrictToStreamVox={restrictToStreamVox}
        />

        <div className="flex min-w-0 flex-1 flex-col">
          <AppHeader
            connectionState={effectiveConnectionState}
            loadState={loadState}
            title={activeSectionLabel}
          />

          <main id="console-main" className="min-w-0 flex-1 px-4 py-6 sm:px-6 lg:px-8">
            <div className="mx-auto w-full max-w-6xl space-y-4">
              {effectiveConnectionState === "reconnecting" && loadState.status !== "failed" ? (
                <InlineBanner
                  message="与 NearMate 本地服务的实时连接已断开，正在自动重连。当前页面草稿不会丢失。"
                  onRetry={retryLoadConsoleData}
                  retryLabel="立即刷新"
                  tone="warning"
                />
              ) : null}

              {loadState.status === "failed" && loadState.errorMessage !== null ? (
                <InlineBanner
                  message={formatLoadError(loadState.errorMessage)}
                  onRetry={retryLoadConsoleData}
                  tone="error"
                />
              ) : null}

              {renderActiveSection({
                activeSectionId,
                activityId: navigation.activityId,
                taskView: navigation.taskView,
                baseUrl,
                onDirtyChange: handleDirtyChange,
                onVoiceSwitchChange: setSwitchingVoiceInSettings,
                onNavigateActivity: activityId => navigation.navigate("tasks", activityId),
                onNavigateTaskView: taskView => navigation.navigate("tasks", null, taskView),
                dataController: {
                  ...dataController,
                  connectionState: effectiveConnectionState,
                  bootstrapStatus
                },
                actions
              })}
            </div>
          </main>
        </div>
      </div>

      <ConfirmDialog
        cancelLabel="继续编辑"
        confirmLabel="放弃修改并离开"
        description="当前页面还有未保存的修改。切换页面会丢失这些尚未提交的内容。"
        onConfirm={() => {
          const target = pendingNavSection;
          handleDirtyChange(false);
          setPendingNavSection(null);
          if (target !== null) {
            navigation.navigate(target);
          }
        }}
        onOpenChange={(open) => {
          if (!open) {
            setPendingNavSection(null);
          }
        }}
        open={pendingNavSection !== null}
        title="离开当前页面？"
        variant="destructive"
      />

      <ConfirmDialog
        cancelLabel="取消"
        confirmLabel="激活并同步语音"
        description={
          actions.pendingVoiceSyncActivation !== null
            ? `角色「${actions.pendingVoiceSyncActivation.cardName}」声明的语音与当前运行语音未匹配。你可以激活并同步切换语音、仅激活角色卡，或取消本次操作。`
            : ""
        }
        onCancel={actions.cancelActivateCharacterCard}
        onConfirm={() => actions.confirmActivateCharacterCard(true)}
        onOpenChange={(open) => {
          if (!open) {
            actions.cancelActivateCharacterCard();
          }
        }}
        onSecondary={() => actions.confirmActivateCharacterCard(false)}
        open={actions.pendingVoiceSyncActivation !== null}
        pending={actions.isSavingCharacterCard}
        secondaryLabel="仅激活角色卡"
        title="同步切换角色语音？"
      />
    </TooltipProvider>
  );
}

type SimpleShellProps = {
  copy: string;
  loadState: ConsoleLoadState;
  connectionState: ControlConnectionState;
  onRetry: () => void;
  children?: ReactNode;
};

/**
 * 渲染门禁态（检查中/未初始化）使用的单栏简易外壳。
 *
 * Args:
 *   copy: 外壳头部展示的说明文案。
 *   loadState: 首屏接口加载状态。
 *   connectionState: 控制面实时连接状态。
 *   onRetry: 首屏加载失败后重新发起加载的回调。
 *   children: 可选的门禁内容（如首次初始化表单）。
 *
 * Returns:
 *   居中单栏布局，包含品牌头部、状态徽标与内容区。
 */
function SimpleShell({ copy, loadState, connectionState, onRetry, children }: SimpleShellProps): JSX.Element {
  return (
    <main className="mx-auto flex min-h-screen w-full max-w-4xl flex-col gap-4 px-4 py-6">
      <header className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3 rounded-xl border bg-card px-6 py-4 shadow-sm">
        <div className="space-y-1.5">
          <h1 className="text-2xl font-semibold tracking-tight">{NEARMATE_CONSOLE_TITLE}</h1>
          <p className="max-w-xl text-sm leading-relaxed text-muted-foreground">{copy}</p>
        </div>
        <StatusBadge connectionState={connectionState} loadState={loadState} />
      </header>

      {connectionState === "reconnecting" && loadState.status !== "failed" ? (
        <InlineBanner
          message="与 NearMate 本地服务的实时连接已断开，正在自动重连。当前页面草稿不会丢失。"
          onRetry={onRetry}
          retryLabel="立即刷新"
          tone="warning"
        />
      ) : null}

      {loadState.status === "failed" && loadState.errorMessage !== null ? (
        <InlineBanner
          message={formatLoadError(loadState.errorMessage)}
          onRetry={onRetry}
          tone="error"
        />
      ) : null}

      {children !== undefined ? (
        <div className="rounded-xl border bg-card shadow-sm">{children}</div>
      ) : null}
    </main>
  );
}

function formatLoadError(errorMessage: string): string {
  return errorMessage.startsWith("加载失败") ? errorMessage : `加载失败：${errorMessage}`;
}
