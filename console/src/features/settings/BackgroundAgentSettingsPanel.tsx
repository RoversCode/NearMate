import { type FormEvent, useEffect, useMemo, useRef, useState } from "react";

import type {
  BackgroundAgentConfig,
  BackgroundAgentCredentialType,
  BackgroundAgentEffortLevel,
  BackgroundAgentPermissionMode
} from "../../api/contracts/backgroundAgent";
import type { ConsoleSettings } from "../../api/contracts/settings";
import {
  clearBackgroundAgentCredential,
  fetchBackgroundAgentConfig,
  updateBackgroundAgentConfig
} from "../../api/services/backgroundAgent";
import { fetchSettings } from "../../api/services/settings";
import { formatSavedRefreshWarning } from "../../lib/mutationFeedback";
import { EmptyState } from "@/components/layout/EmptyState";
import { SettingRow } from "@/components/layout/SettingRow";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Input } from "@/components/ui/input";
import { PasswordInput } from "@/components/ui/PasswordInput";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";

const KNOWN_ENVIRONMENT_FIELDS = [
  "ANTHROPIC_BASE_URL",
  "ANTHROPIC_DEFAULT_OPUS_MODEL",
  "ANTHROPIC_DEFAULT_SONNET_MODEL",
  "ANTHROPIC_DEFAULT_HAIKU_MODEL"
] as const;

const MODEL_ALIAS_FIELDS = [
  { key: "ANTHROPIC_DEFAULT_OPUS_MODEL", title: "Opus 别名覆盖", description: "对应 ANTHROPIC_DEFAULT_OPUS_MODEL" },
  { key: "ANTHROPIC_DEFAULT_SONNET_MODEL", title: "Sonnet 别名覆盖", description: "对应 ANTHROPIC_DEFAULT_SONNET_MODEL" },
  { key: "ANTHROPIC_DEFAULT_HAIKU_MODEL", title: "Haiku 别名覆盖", description: "对应 ANTHROPIC_DEFAULT_HAIKU_MODEL" }
] as const;

const RESERVED_ADVANCED_ENVIRONMENT_KEYS = new Set([
  "ANTHROPIC_MODEL",
  "CLAUDE_CODE_EFFORT_LEVEL",
  "CLAUDE_CODE_SUBAGENT_MODEL",
  "ANTHROPIC_API_KEY",
  "ANTHROPIC_AUTH_TOKEN"
]);

type KnownEnvironmentField = (typeof KNOWN_ENVIRONMENT_FIELDS)[number];
type EnvironmentDraft = Record<KnownEnvironmentField, string>;

/**
 * 渲染当前角色后台工作使用的 Claude Code 配置面板。
 *
 * Args:
 *   baseUrl: NearMate 本地服务同源地址。
 *   onDirtyChange: 向外汇报后台工作表单是否存在未保存修改。
 *   onSettingsChange: 保存或读取配置后同步完整的普通设置快照。
 *
 * Returns:
 *   人话标签化、带凭据显隐/清除与高级参数校验提示的后台工作表单。
 */
export function BackgroundAgentSettingsPanel({
  baseUrl,
  onDirtyChange,
  onSettingsChange
}: {
  baseUrl: string;
  onDirtyChange?: (dirty: boolean) => void;
  /** 后台配置保存后，把提交点的完整设置快照同步回普通设置页。 */
  onSettingsChange?: (settings: ConsoleSettings) => void;
}): JSX.Element {
  const [config, setConfig] = useState<BackgroundAgentConfig | null>(null);
  const [environment, setEnvironment] = useState<EnvironmentDraft>(emptyEnvironmentDraft());
  const [advancedEnvironment, setAdvancedEnvironment] = useState("");
  const [credentialType, setCredentialType] = useState<BackgroundAgentCredentialType>("api_key");
  const [credentialValue, setCredentialValue] = useState("");
  const [model, setModel] = useState("");
  const [effortLevel, setEffortLevel] = useState<BackgroundAgentEffortLevel | "">("");
  const [maxTurns, setMaxTurns] = useState<number | "">(30);
  const [permissionMode, setPermissionMode] = useState<BackgroundAgentPermissionMode>("acceptEdits");
  const [hasLocalEdit, setHasLocalEdit] = useState(false);
  const [isAdvancedOpen, setIsAdvancedOpen] = useState(false);
  const [isConfirmClearCredentialOpen, setIsConfirmClearCredentialOpen] = useState(false);
  const [clearCredentialErrorMessage, setClearCredentialErrorMessage] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const [refreshWarningMessage, setRefreshWarningMessage] = useState<string | null>(null);
  const onSettingsChangeRef = useRef(onSettingsChange);

  useEffect(() => {
    // SettingsPage 每次渲染都会创建新的回调；单独保存最新引用，避免普通设置更新时重复拉取后台配置。
    onSettingsChangeRef.current = onSettingsChange;
  }, [onSettingsChange]);

  useEffect(() => {
    let cancelled = false;
    setErrorMessage(null);
    setRefreshWarningMessage(null);
    void fetchBackgroundAgentConfig(baseUrl)
      .then((loadedConfig) => {
        if (cancelled) {
          return;
        }
        applyConfigToDraft(loadedConfig);
        if (loadedConfig.settings !== undefined) {
          onSettingsChangeRef.current?.(loadedConfig.settings);
        }
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setErrorMessage(error instanceof Error ? error.message : "读取后台工作配置失败");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [baseUrl, loadAttempt]);

  /** 把 Backend 的独立后台配置同步到表单草稿。 */
  function applyConfigToDraft(nextConfig: BackgroundAgentConfig): void {
    setConfig(nextConfig);
    setEnvironment(
      Object.fromEntries(
        KNOWN_ENVIRONMENT_FIELDS.map((key) => [key, nextConfig.environment[key] ?? ""])
      ) as EnvironmentDraft
    );
    setAdvancedEnvironment(formatAdvancedEnvironment(nextConfig.environment));
    setCredentialType(nextConfig.credential_type);
    setCredentialValue("");
    // 空模型表示尚未配置；必须保留用户明确保存的值，不自动沿用聊天模型。
    setModel(nextConfig.model.trim());
    setEffortLevel(nextConfig.effort_level ?? "");
    setMaxTurns(nextConfig.max_turns);
    setPermissionMode(nextConfig.permission_mode);
    setHasLocalEdit(false);
  }

  const advancedEnvValidation = useMemo(
    () => validateAdvancedEnvironment(advancedEnvironment),
    [advancedEnvironment]
  );
  const hasValidModel = model.trim().length > 0;
  const hasValidMaxTurns = isValidMaxTurns(maxTurns);
  const hasAdvancedIssue = !hasValidMaxTurns || advancedEnvValidation.errors.length > 0;

  useEffect(() => {
    // 若折叠的高级运行参数里存在校验错误，自动展开避免底部保存按钮无故灰掉找不到原因。
    if (hasAdvancedIssue) {
      setIsAdvancedOpen(true);
    }
  }, [hasAdvancedIssue]);

  const isDirty = useMemo(() => {
    if (!hasLocalEdit || config === null) return false;
    const savedEnv = Object.fromEntries(
      KNOWN_ENVIRONMENT_FIELDS.map((key) => [key, config.environment[key] ?? ""])
    ) as EnvironmentDraft;
    const envChanged = KNOWN_ENVIRONMENT_FIELDS.some((key) => environment[key] !== savedEnv[key]);
    return (
      envChanged ||
      advancedEnvironment !== formatAdvancedEnvironment(config.environment) ||
      credentialType !== config.credential_type ||
      credentialValue.trim().length > 0 ||
      model.trim() !== config.model.trim() ||
      effortLevel !== (config.effort_level ?? "") ||
      maxTurns !== config.max_turns ||
      permissionMode !== config.permission_mode
    );
  }, [hasLocalEdit, config, environment, advancedEnvironment, credentialType, credentialValue, model, effortLevel, maxTurns, permissionMode]);

  useEffect(() => {
    onDirtyChange?.(isDirty);
  }, [isDirty, onDirtyChange]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  async function syncCommittedSettings(committedSettings: ConsoleSettings | undefined): Promise<void> {
    let resolvedSettings = committedSettings;
    if (resolvedSettings === undefined) {
      try {
        resolvedSettings = await fetchSettings(baseUrl);
      } catch (refreshError) {
        setRefreshWarningMessage(formatSavedRefreshWarning(refreshError, "设置快照暂时不可用"));
      }
    }
    if (resolvedSettings !== undefined) {
      onSettingsChange?.(resolvedSettings);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (isSaving) {
      return;
    }
    const normalizedModel = model.trim();
    if (!normalizedModel) {
      setErrorMessage("请填写后台工作主模型后再保存。");
      return;
    }
    if (!isValidMaxTurns(maxTurns)) {
      setIsAdvancedOpen(true);
      setErrorMessage("最大执行轮数必须是 0 到 200 之间的整数。");
      return;
    }
    if (advancedEnvValidation.errors.length > 0) {
      setIsAdvancedOpen(true);
      setErrorMessage(advancedEnvValidation.errors[0]);
      return;
    }

    setIsSaving(true);
    setErrorMessage(null);
    setSavedMessage(null);
    setRefreshWarningMessage(null);
    try {
      const saved = await updateBackgroundAgentConfig(baseUrl, {
        settings: {
          environment: {
            ...advancedEnvValidation.entries,
            ...Object.fromEntries(
              Object.entries(environment).filter(([, value]) => value.trim().length > 0)
            )
          },
          model: normalizedModel,
          effort_level: effortLevel || null,
          max_turns: maxTurns,
          permission_mode: permissionMode
        },
        credential_type: credentialType,
        credential_value: credentialValue,
        clear_credential: false
      });
      applyConfigToDraft(saved);
      await syncCommittedSettings(saved.settings);
      setSavedMessage("已保存；之后创建的新任务会使用这套配置，运行中的任务不受影响。");
    } catch (error: unknown) {
      setErrorMessage(error instanceof Error ? error.message : "保存后台工作配置失败");
    } finally {
      setIsSaving(false);
    }
  }

  async function handleConfirmClearCredential(): Promise<void> {
    if (isSaving) {
      return;
    }
    setIsSaving(true);
    setClearCredentialErrorMessage(null);
    setErrorMessage(null);
    setSavedMessage(null);
    setRefreshWarningMessage(null);
    try {
      // 使用专用凭据删除接口，只清除密钥，绝不偷存表单中尚未保存的模型/环境草稿，也不会因模型为空触发 422。
      const cleared = await clearBackgroundAgentCredential(baseUrl);
      setConfig(cleared);
      setCredentialType(cleared.credential_type);
      setCredentialValue("");
      await syncCommittedSettings(cleared.settings);
      setIsConfirmClearCredentialOpen(false);
      setSavedMessage("已清除后台工作凭据。");
    } catch (error: unknown) {
      setClearCredentialErrorMessage(
        error instanceof Error ? error.message : "清除后台工作凭据失败"
      );
    } finally {
      setIsSaving(false);
    }
  }

  function handleDiscardDraft(): void {
    if (config === null) {
      return;
    }
    applyConfigToDraft(config);
    setErrorMessage(null);
    setSavedMessage(null);
    setRefreshWarningMessage(null);
  }

  if (config === null) {
    return (
      <Card>
        <CardHeader><CardTitle>后台工作</CardTitle></CardHeader>
        <CardContent>
          {errorMessage ? (
            <InlineBanner
              message={errorMessage}
              onRetry={() => setLoadAttempt((value) => value + 1)}
              retryLabel="重新加载后台工作配置"
              tone="error"
            />
          ) : (
            <EmptyState>正在读取后台工作配置。</EmptyState>
          )}
        </CardContent>
      </Card>
    );
  }

  const submitDisabledReason = !hasValidModel
    ? "请先填写后台工作主模型名称。"
    : !hasValidMaxTurns
      ? "请将「高级运行参数」中的最大执行轮数修正为 0 到 200 的整数。"
      : advancedEnvValidation.errors.length > 0
        ? advancedEnvValidation.errors[0]
        : null;

  return (
    <Card>
      <CardHeader className="flex-row items-center justify-between gap-4 space-y-0">
        <div className="space-y-1.5">
          <CardTitle>后台工作</CardTitle>
          <CardDescription>单独配置 Claude Code 接入方、凭据、模型和访问权限；与下方 LLM 职责配置互不继承。</CardDescription>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant={config.credential_configured ? "success" : "secondary"}>
            {config.credential_configured ? "凭据已配置" : "尚未配置"}
          </Badge>
          {config.credential_configured ? (
            <Button
              className="text-destructive hover:bg-destructive/10 hover:text-destructive"
              disabled={isSaving}
              onClick={() => {
                setClearCredentialErrorMessage(null);
                setIsConfirmClearCredentialOpen(true);
              }}
              size="sm"
              type="button"
              variant="ghost"
            >
              清除凭据
            </Button>
          ) : null}
        </div>
      </CardHeader>
      <CardContent>
        <form
          autoComplete="off"
          className="divide-y"
          onChange={() => {
            setHasLocalEdit(true);
            setSavedMessage(null);
            setRefreshWarningMessage(null);
          }}
          onSubmit={(event) => void handleSubmit(event)}
        >
          <SettingRow
            description="选填；使用第三方兼容接入方时填写（对应 ANTHROPIC_BASE_URL）。"
            layout="field"
            title="接口地址"
          >
            <Input
              aria-label="ANTHROPIC_BASE_URL"
              autoComplete="off"
              data-1p-ignore="true"
              data-bwignore="true"
              data-form-type="other"
              data-lpignore="true"
              disabled={isSaving}
              onChange={(event) => setEnvironment({ ...environment, ANTHROPIC_BASE_URL: event.target.value })}
              placeholder="https://api.anthropic.com"
              value={environment.ANTHROPIC_BASE_URL}
            />
          </SettingRow>

          <SettingRow description="按接入方文档选择密钥类型；留空会保留同类型已保存凭据。" layout="field" title="认证凭据">
            <div className="space-y-2">
              <Select
                aria-label="Claude Code 凭据类型"
                disabled={isSaving}
                onChange={(event) => setCredentialType(event.target.value as BackgroundAgentCredentialType)}
                value={credentialType}
              >
                <option value="api_key">API 密钥（ANTHROPIC_API_KEY）</option>
                <option value="auth_token">认证令牌（ANTHROPIC_AUTH_TOKEN）</option>
              </Select>
              <PasswordInput
                aria-label="Claude Code 凭据"
                disabled={isSaving}
                hideLabel="隐藏 Claude Code 凭据"
                onChange={(event) => setCredentialValue(event.target.value)}
                placeholder={config.credential_configured ? "已配置；留空保持不变" : "请输入凭据"}
                showLabel="显示 Claude Code 凭据"
                value={credentialValue}
              />
            </div>
          </SettingRow>

          <SettingRow description="必填；填写此接入方支持的模型名称，不会沿用日常对话模型。" layout="field" title="后台工作主模型">
            <Input
              aria-label="后台工作主模型"
              autoComplete="off"
              data-1p-ignore="true"
              data-bwignore="true"
              data-form-type="other"
              data-lpignore="true"
              disabled={isSaving}
              onChange={(event) => setModel(event.target.value)}
              placeholder="请输入接入方的模型名称"
              value={model}
            />
          </SettingRow>

          <SettingRow description="留空时使用模型默认强度；较高强度通常会消耗更多输出 Token。" layout="field" title="推理强度">
            <Select
              aria-label="后台工作推理强度"
              disabled={isSaving}
              onChange={(event) => setEffortLevel(event.target.value as BackgroundAgentEffortLevel | "")}
              value={effortLevel}
            >
              <option value="">模型默认（高 / high）</option>
              <option value="low">低（low）</option>
              <option value="medium">中（medium）</option>
              <option value="high">高（high）</option>
              <option value="xhigh">极高（xhigh）</option>
              <option value="max">最大（max）</option>
            </Select>
          </SettingRow>

          <div className="py-4">
            <details>
              <summary className="cursor-pointer text-sm font-medium">高级模型映射</summary>
              <p className="mt-2 text-sm text-muted-foreground">只有 Claude Code 请求 Opus、Sonnet 或 Haiku 别名时才使用这些覆盖值。</p>
              <div className="mt-2 divide-y">
                {MODEL_ALIAS_FIELDS.map((field) => (
                  <SettingRow description={field.description} key={field.key} layout="field" title={field.title}>
                    <Input
                      aria-label={field.key}
                      autoComplete="off"
                      data-1p-ignore="true"
                      data-bwignore="true"
                      data-form-type="other"
                      data-lpignore="true"
                      disabled={isSaving}
                      onChange={(event) => setEnvironment({ ...environment, [field.key]: event.target.value })}
                      value={environment[field.key]}
                    />
                  </SettingRow>
                ))}
              </div>
            </details>
          </div>

          <details
            className="py-4"
            onToggle={(event) => setIsAdvancedOpen((event.currentTarget as HTMLDetailsElement).open)}
            open={isAdvancedOpen}
          >
            <summary className="cursor-pointer text-sm font-medium">高级运行参数</summary>
            <SettingRow
              description="每行一个 KEY=VALUE；只接受未被上方字段占用的 ANTHROPIC_ 或 CLAUDE_CODE_ 非密钥变量。"
              layout="field"
              title="自定义环境变量"
            >
              <div className="space-y-1.5">
                <Textarea
                  aria-label="Claude Code 高级环境变量"
                  disabled={isSaving}
                  onChange={(event) => setAdvancedEnvironment(event.target.value)}
                  placeholder="例如 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1"
                  rows={4}
                  value={advancedEnvironment}
                />
                {advancedEnvValidation.errors.length > 0 ? (
                  <p className="text-xs font-medium text-destructive" role="alert">
                    {advancedEnvValidation.errors.join("；")}
                  </p>
                ) : null}
              </div>
            </SettingRow>
            <SettingRow description="达到上限时结束任务；填写 0 表示不限制轮数（范围 0–200）。" layout="field" title="最大执行轮数">
              <div className="space-y-1.5">
                <Input
                  aria-label="后台工作最大轮数"
                  autoComplete="off"
                  disabled={isSaving}
                  max={200}
                  min={0}
                  onChange={(event) => {
                    const rawValue = event.target.value;
                    setMaxTurns(rawValue === "" ? "" : Number(rawValue));
                  }}
                  step={1}
                  type="number"
                  value={maxTurns}
                />
                {!hasValidMaxTurns ? (
                  <p className="text-xs font-medium text-destructive" role="alert">
                    最大执行轮数必须是 0 到 200 之间的整数。
                  </p>
                ) : null}
              </div>
            </SettingRow>
          </details>

          <SettingRow
            description={
              permissionMode === "bypassPermissions"
                ? "全权限模式不会为 Bash 或文件修改请求确认，请只在你信任当前任务时开启。"
                : "工作区内文件编辑自动允许，执行命令等敏感操作会先向你请求确认。"
            }
            layout="field"
            title="操作权限模式"
          >
            <Select
              aria-label="后台工作权限模式"
              disabled={isSaving}
              onChange={(event) => setPermissionMode(event.target.value as BackgroundAgentPermissionMode)}
              value={permissionMode}
            >
              <option value="acceptEdits">编辑自动允许，敏感操作询问（默认）</option>
              <option value="bypassPermissions">全权限免确认（谨慎开启）</option>
            </Select>
          </SettingRow>

          {permissionMode === "bypassPermissions" ? (
            <div className="py-3">
              <InlineBanner
                message="全权限模式已开启：后台工作执行命令和系统操作时不会再弹窗等待你的确认，请谨慎使用。"
                tone="warning"
              />
            </div>
          ) : null}

          {errorMessage !== null ? (
            <div className="py-3">
              <InlineBanner message={errorMessage} onDismiss={() => setErrorMessage(null)} tone="error" />
            </div>
          ) : null}
          {refreshWarningMessage !== null ? (
            <div className="py-3">
              <InlineBanner message={refreshWarningMessage} onDismiss={() => setRefreshWarningMessage(null)} tone="warning" />
            </div>
          ) : null}
          {savedMessage !== null ? (
            <div className="py-3">
              <InlineBanner message={savedMessage} onDismiss={() => setSavedMessage(null)} tone="success" />
            </div>
          ) : null}

          <div className="flex flex-wrap items-center justify-between gap-3 pt-4">
            <span className="text-xs text-muted-foreground" role="status">
              {submitDisabledReason ?? (isDirty ? "有未保存的修改" : "")}
            </span>
            <div className="flex items-center gap-2">
              {isDirty ? (
                <Button disabled={isSaving} onClick={handleDiscardDraft} type="button" variant="outline">
                  放弃修改
                </Button>
              ) : null}
              <Button disabled={isSaving || submitDisabledReason !== null} type="submit">
                {isSaving ? "保存中…" : "保存后台工作配置"}
              </Button>
            </div>
          </div>
        </form>
      </CardContent>

      <ConfirmDialog
        cancelLabel="取消"
        confirmLabel="确认清除"
        description="清除后将删除已保存的后台工作凭据，在重新填入凭据前后台工作任务将无法启动。"
        errorMessage={clearCredentialErrorMessage}
        onConfirm={handleConfirmClearCredential}
        onOpenChange={(open) => {
          if (!open && !isSaving) {
            setIsConfirmClearCredentialOpen(false);
            setClearCredentialErrorMessage(null);
          }
        }}
        open={isConfirmClearCredentialOpen}
        pending={isSaving}
        title="清除后台工作凭据？"
        variant="destructive"
      />
    </Card>
  );
}

function emptyEnvironmentDraft(): EnvironmentDraft {
  return Object.fromEntries(KNOWN_ENVIRONMENT_FIELDS.map((key) => [key, ""])) as EnvironmentDraft;
}

function formatAdvancedEnvironment(environment: Record<string, string>): string {
  return Object.entries(environment)
    .filter(([key]) => !KNOWN_ENVIRONMENT_FIELDS.includes(key as KnownEnvironmentField))
    .map(([key, value]) => `${key}=${value}`)
    .join("\n");
}

/**
 * 校验并解析高级环境变量文本，拒绝静默丢弃格式错误或保留键。
 */
function validateAdvancedEnvironment(text: string): {
  entries: Record<string, string>;
  errors: string[];
} {
  const entries: Record<string, string> = {};
  const errors: string[] = [];

  for (const [index, rawLine] of text.split(/\r?\n/).entries()) {
    const trimmed = rawLine.trim();
    if (!trimmed) continue;
    const separatorIndex = trimmed.indexOf("=");
    if (separatorIndex <= 0) {
      errors.push(`第 ${index + 1} 行格式无效，请使用 KEY=VALUE 形式`);
      continue;
    }
    const key = trimmed.slice(0, separatorIndex).trim().toUpperCase();
    const value = trimmed.slice(separatorIndex + 1).trim();
    if (!key || !value) {
      errors.push(`第 ${index + 1} 行缺少变量名或值`);
      continue;
    }
    if (RESERVED_ADVANCED_ENVIRONMENT_KEYS.has(key)) {
      errors.push(`环境变量 ${key} 已由上方专用配置管理，请勿重复填写`);
      continue;
    }
    entries[key] = value;
  }

  return { entries, errors };
}

/** 判断轮次输入是否能通过 Backend 的严格整数边界。 */
function isValidMaxTurns(value: number | ""): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 && value <= 200;
}
