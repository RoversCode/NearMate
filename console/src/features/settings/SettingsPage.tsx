import { useCallback, useEffect, useState } from "react";
import { AudioLines, BookHeart, SlidersHorizontal, Cpu, UserRound } from "lucide-react";
import { cn } from "@/lib/utils";
import { ShortcutSettingsPanel } from "./ShortcutSettingsPanel";
import { UserProfileSettingsForm } from "./UserProfileSettingsForm";
import { PersonalMemoryPanel } from "./PersonalMemoryPanel";

import { TtsSetupPanel } from "../bootstrap/TtsSetupPanel";
import { ServiceKeysPanel } from "../bootstrap/ServiceKeysPanel";
import { LlmConfigPanel } from "../llm/LlmConfigPanel";
import { TurnDetectionPanel } from "./TurnDetectionPanel";
import { AudioDeviceSettingsPanel } from "./AudioDeviceSettingsPanel";
import { BackgroundAgentSettingsPanel } from "./BackgroundAgentSettingsPanel";
import { SpeakerVerificationSettingsForm } from "./SpeakerVerificationSettingsForm";
import { ToolWaitingPolicyPanel } from "./ToolWaitingPolicyPanel";
import { Card, CardContent } from "@/components/ui/card";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Switch } from "@/components/ui/switch";
import { EmptyState } from "@/components/layout/EmptyState";
import { PageHeader } from "@/components/layout/PageHeader";
import { SettingRow } from "@/components/layout/SettingRow";
import type { AudioDeviceApplyResult } from "../../api/contracts/audioDevices";
import type { BootstrapStatus, QWeatherApiKeyPayload } from "../../api/contracts/bootstrap";
import type { LlmConfig, LlmConfigUpdatePayload, SupportedLlmModelsResponse } from "../../api/contracts/llm";
import type { ConsoleSettings } from "../../api/contracts/settings";
import type { ShortcutStatusPayload } from "../../api/contracts/shortcutStatus";
import type { ControlConnectionState } from "../../app/consoleTypes";

type SettingsPageProps = {
  /** 控制面 HTTP 根地址；未显式传入时兼容浏览器同源部署。 */
  baseUrl?: string;
  settings: ConsoleSettings | null;
  shortcutStatus: ShortcutStatusPayload | null;
  isSaving: boolean;
  saveErrorMessage: string | null;
  audioDeviceApplyResult: AudioDeviceApplyResult | null;
  bootstrapStatus: BootstrapStatus;
  onBootstrapStatusChange?: (status: BootstrapStatus) => void;
  onVoiceSwitchChange?: (active: boolean) => void;
  connectionState?: ControlConnectionState;
  llmConfig: LlmConfig | null;
  supportedLlmModels: SupportedLlmModelsResponse | null;
  isSavingLlm?: boolean;
  llmSaveErrorMessage?: string | null;
  llmSaveWarningMessage?: string | null;
  llmSaveSuccessMessage?: string | null;
  isSavingQWeather?: boolean;
  qweatherSaveErrorMessage?: string | null;
  qweatherSaveSuccessMessage?: string | null;
  /** 兼容旧调用方测试传入的组合状态字段。 */
  isSavingBootstrap?: boolean;
  bootstrapSaveErrorMessage?: string | null;
  bootstrapSaveWarningMessage?: string | null;
  onClearLlmFeedback?: () => void;
  onClearQWeatherFeedback?: () => void;
  onDirtyChange?: (dirty: boolean) => void;
  onSave: (settings: ConsoleSettings) => Promise<void | boolean>;
  onLocalSettingsChange?: (settings: ConsoleSettings) => void;
  /** 专用设置接口成功后刷新全局 settings_revision 快照。 */
  onSettingsSnapshotRefresh?: (candidateSettings?: ConsoleSettings) => Promise<unknown>;
  onLlmConfigSubmit: (payload: LlmConfigUpdatePayload) => Promise<boolean>;
  onQWeatherSubmit: (payload: QWeatherApiKeyPayload) => Promise<boolean>;
  onQWeatherDelete?: () => Promise<boolean>;
};

type SettingsSwitchConfig = {
  key: "show_speech_bubbles";
  title: string;
  description: string;
};

const settingsSwitches: SettingsSwitchConfig[] = [
  {
    key: "show_speech_bubbles",
    title: "语音气泡",
    description: "在虚拟形象旁显示普通语音气泡。"
  }
];

const settingsCategories = [
  { id: "general", label: "常用", icon: SlidersHorizontal },
  { id: "voice", label: "声音与语音", icon: AudioLines },
  { id: "services", label: "AI 与服务", icon: Cpu },
  { id: "memory", label: "长期记忆", icon: BookHeart },
  { id: "profile", label: "我的信息", icon: UserRound }
];

type DirtySource = "audio" | "toolWaiting" | "backgroundAgent" | "llm" | "qweather" | "profile" | "memory";

/**
 * 渲染控制台设置页，按分区保持挂载并向上汇总未保存草稿状态。
 *
 * Args:
 *   props: 各配置领域的当前快照、独立保存状态与提交回调。
 *
 * Returns:
 *   按常用、声音与语音、AI 与服务、我的信息分区展示的设置界面。
 */
export function SettingsPage({
  baseUrl = window.location.origin,
  settings,
  shortcutStatus,
  isSaving,
  saveErrorMessage,
  audioDeviceApplyResult,
  bootstrapStatus,
  onBootstrapStatusChange,
  onVoiceSwitchChange,
  connectionState = "connected",
  llmConfig,
  supportedLlmModels,
  isSavingLlm,
  llmSaveErrorMessage,
  llmSaveWarningMessage,
  llmSaveSuccessMessage = null,
  isSavingQWeather,
  qweatherSaveErrorMessage,
  qweatherSaveSuccessMessage = null,
  isSavingBootstrap = false,
  bootstrapSaveErrorMessage = null,
  bootstrapSaveWarningMessage = null,
  onClearLlmFeedback,
  onClearQWeatherFeedback,
  onDirtyChange,
  onSave,
  onLocalSettingsChange,
  onSettingsSnapshotRefresh,
  onLlmConfigSubmit,
  onQWeatherSubmit,
  onQWeatherDelete
}: SettingsPageProps): JSX.Element {
  const [selectedCategory, setActiveCategory] = useState("general");
  const voiceOnly = Boolean(onVoiceSwitchChange && !bootstrapStatus.is_initialized);
  const activeCategory = voiceOnly ? "voice" : selectedCategory;
  const [dirtyMap, setDirtyMap] = useState<Record<DirtySource, boolean>>({
    audio: false,
    toolWaiting: false,
    backgroundAgent: false,
    llm: false,
    qweather: false,
    profile: false,
    memory: false
  });

  const updateDirty = useCallback((source: DirtySource, dirty: boolean) => {
    setDirtyMap((current) => (current[source] === dirty ? current : { ...current, [source]: dirty }));
  }, []);

  const handleAudioDirtyChange = useCallback((dirty: boolean) => updateDirty("audio", dirty), [updateDirty]);
  const handleToolWaitingDirtyChange = useCallback((dirty: boolean) => updateDirty("toolWaiting", dirty), [updateDirty]);
  const handleBackgroundAgentDirtyChange = useCallback((dirty: boolean) => updateDirty("backgroundAgent", dirty), [updateDirty]);
  const handleLlmDirtyChange = useCallback((dirty: boolean) => updateDirty("llm", dirty), [updateDirty]);
  const handleQWeatherDirtyChange = useCallback((dirty: boolean) => updateDirty("qweather", dirty), [updateDirty]);
  const handleProfileDirtyChange = useCallback((dirty: boolean) => updateDirty("profile", dirty), [updateDirty]);
  const handleMemoryDirtyChange = useCallback((dirty: boolean) => updateDirty("memory", dirty), [updateDirty]);

  useEffect(() => {
    const anyDirty = Object.values(dirtyMap).some(Boolean);
    onDirtyChange?.(anyDirty);
  }, [dirtyMap, onDirtyChange]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  const dirtyByCategory: Record<string, boolean> = {
    general: false,
    voice: dirtyMap.audio || dirtyMap.toolWaiting,
    services: dirtyMap.backgroundAgent || dirtyMap.llm || dirtyMap.qweather,
    profile: dirtyMap.profile,
    memory: dirtyMap.memory
  };

  if (settings === null) {
    return (
      <section className="space-y-6">
        <PageHeader title="设置" description="正在读取你的偏好设置。" />
        <EmptyState>设置尚未可用。</EmptyState>
      </section>
    );
  }

  // LLM 与和风天气优先使用各自独立的保存态和报错态，避免两张卡片互相串台。
  const effectiveIsSavingLlm = isSavingLlm ?? isSavingBootstrap;
  const effectiveLlmError = llmSaveErrorMessage !== undefined ? llmSaveErrorMessage : bootstrapSaveErrorMessage;
  const effectiveLlmWarning = llmSaveWarningMessage !== undefined ? llmSaveWarningMessage : bootstrapSaveWarningMessage;
  const effectiveIsSavingQWeather = isSavingQWeather ?? isSavingBootstrap;
  const effectiveQWeatherError = qweatherSaveErrorMessage !== undefined ? qweatherSaveErrorMessage : null;

  /**
   * 切换单个设置项并立即提交。
   *
   * Args:
   *   key: 被切换的设置字段。
   */
  async function handleToggle(key: SettingsSwitchConfig["key"]): Promise<void> {
    if (settings === null || isSaving) {
      return;
    }

    // 新设置只修改当前开关，其余字段保持后端最近一次成功返回的状态，避免页面局部操作误覆盖其他设置。
    await onSave({
      ...settings,
      [key]: !settings[key]
    });
  }

  return (
    <section className="space-y-6">
      <PageHeader title="设置" description="让 NearMate 适合你的工作习惯。" />
      <div aria-label="设置分类" className="settings-tabs" role="tablist" hidden={voiceOnly}>
        {settingsCategories.map(({ id, label, icon: Icon }, index) => {
          const isCategoryDirty = Boolean(dirtyByCategory[id]);
          return (
            <button
              aria-controls={`settings-panel-${id}`}
              aria-selected={activeCategory === id}
              className={cn("settings-tab", activeCategory === id && "settings-tab-active")}
              data-dirty={isCategoryDirty ? "true" : undefined}
              id={`settings-tab-${id}`}
              key={id}
              onClick={() => setActiveCategory(id)}
              onKeyDown={(event) => {
                const offset = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
                const nextIndex = event.key === "Home" ? 0 : event.key === "End" ? settingsCategories.length - 1
                  : (index + offset + settingsCategories.length) % settingsCategories.length;
                if (!offset && event.key !== "Home" && event.key !== "End") return;
                event.preventDefault();
                const nextId = settingsCategories[nextIndex].id;
                setActiveCategory(nextId);
                document.getElementById(`settings-tab-${nextId}`)?.focus();
              }}
              role="tab"
              tabIndex={activeCategory === id ? 0 : -1}
              type="button"
            >
              <Icon aria-hidden="true" className="size-4" />
              {label}
              {isCategoryDirty ? (
                <span
                  aria-hidden="true"
                  className="ml-0.5 size-2 rounded-full bg-warning"
                  title="此分类有未保存的修改"
                />
              ) : null}
            </button>
          );
        })}
      </div>

      {saveErrorMessage !== null ? (
        <InlineBanner
          message={saveErrorMessage.includes("失败") ? saveErrorMessage : `保存失败：${saveErrorMessage}`}
          tone="error"
        />
      ) : null}

      <div aria-labelledby="settings-tab-general" className="settings-panel" hidden={activeCategory !== "general"} id="settings-panel-general" role="tabpanel" tabIndex={0}>
        <ShortcutSettingsPanel saveErrorMessage={saveErrorMessage} settings={settings} shortcutStatus={shortcutStatus} isSaving={isSaving} onSave={onSave} />
        <Card>
          <CardContent className="divide-y py-1">
            {settingsSwitches.map((item) => (
              <SettingRow description={item.description} key={item.key} title={item.title}>
                <div className="flex items-center gap-2">
                  <span className="text-sm text-muted-foreground">{settings[item.key] ? "开启" : "关闭"}</span>
                  <Switch
                    aria-label={`${settings[item.key] ? "关闭" : "开启"}${item.title}`}
                    checked={settings[item.key]}
                    disabled={isSaving}
                    onCheckedChange={() => {
                      void handleToggle(item.key);
                    }}
                  />
                </div>
              </SettingRow>
            ))}
          </CardContent>
        </Card>
      </div>

      <div aria-labelledby="settings-tab-voice" className="settings-panel" hidden={activeCategory !== "voice"} id="settings-panel-voice" role="tabpanel" tabIndex={0}>
        {activeCategory === "voice" && onBootstrapStatusChange ? (
          <TtsSetupPanel
            baseUrl={baseUrl}
            status={bootstrapStatus}
            onStatusChange={onBootstrapStatusChange}
            onVoiceSwitchChange={onVoiceSwitchChange}
            versionsOnly
          />
        ) : null}
        {/* 暂停语音时隐藏其他设置，保留未保存的设备草稿。 */}
        <div className="space-y-5" hidden={voiceOnly}>
          {!voiceOnly && activeCategory === "voice" && <TurnDetectionPanel baseUrl={baseUrl} />}
          <AudioDeviceSettingsPanel
            applyResult={audioDeviceApplyResult}
            baseUrl={baseUrl}
            connectionState={connectionState}
            onDirtyChange={handleAudioDirtyChange}
            onSaved={(nextSettings) => {
              onLocalSettingsChange?.(nextSettings);
            }}
            settings={settings}
          />

          <SpeakerVerificationSettingsForm
            baseUrl={baseUrl}
            isSavingSettings={isSaving}
            onSettingsSnapshotRefresh={onSettingsSnapshotRefresh}
          />

          <ToolWaitingPolicyPanel baseUrl={baseUrl} onDirtyChange={handleToolWaitingDirtyChange} />
        </div>
      </div>

      <div aria-labelledby="settings-tab-services" className="settings-panel" hidden={activeCategory !== "services"} id="settings-panel-services" role="tabpanel" tabIndex={0}>
        <BackgroundAgentSettingsPanel
          baseUrl={baseUrl}
          onDirtyChange={handleBackgroundAgentDirtyChange}
          onSettingsChange={onLocalSettingsChange}
        />

        <LlmConfigPanel
          config={llmConfig}
          description="配置对话、记忆与任务理解使用的模型。保存并验证连接后生效。"
          errorMessage={effectiveLlmError}
          isSaving={effectiveIsSavingLlm}
          onClearFeedback={onClearLlmFeedback}
          onDirtyChange={handleLlmDirtyChange}
          onSubmit={onLlmConfigSubmit}
          successMessage={llmSaveSuccessMessage}
          supportedModels={supportedLlmModels}
          title="LLM API 配置"
          warningMessage={effectiveLlmWarning}
        />

        <ServiceKeysPanel
          description="配置可选的天气查询服务。"
          errorMessage={effectiveQWeatherError}
          isSaving={effectiveIsSavingQWeather}
          onClearFeedback={onClearQWeatherFeedback}
          onDirtyChange={handleQWeatherDirtyChange}
          onQWeatherDelete={onQWeatherDelete}
          onQWeatherSubmit={onQWeatherSubmit}
          status={bootstrapStatus}
          successMessage={qweatherSaveSuccessMessage}
          title="扩展服务"
        />
      </div>

      <div aria-labelledby="settings-tab-memory" className="settings-panel" hidden={activeCategory !== "memory"} id="settings-panel-memory" role="tabpanel" tabIndex={0}>
        <PersonalMemoryPanel baseUrl={baseUrl} active={activeCategory === "memory"} onDirtyChange={handleMemoryDirtyChange} />
      </div>

      <div aria-labelledby="settings-tab-profile" className="settings-panel" hidden={activeCategory !== "profile"} id="settings-panel-profile" role="tabpanel" tabIndex={0}>
        <UserProfileSettingsForm
          isSaving={isSaving}
          onDirtyChange={handleProfileDirtyChange}
          onSave={onSave}
          settings={settings}
        />
      </div>
    </section>
  );
}
