import { type FormEvent, useEffect, useId, useState } from "react";

import type { BootstrapStatus, QWeatherApiKeyPayload } from "../../api/contracts/bootstrap";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Input } from "@/components/ui/input";
import { PasswordInput } from "@/components/ui/PasswordInput";
import { SettingRow } from "@/components/layout/SettingRow";

type ServiceKeysPanelProps = {
  title: string;
  description: string;
  status: BootstrapStatus;
  isSaving: boolean;
  errorMessage: string | null;
  successMessage?: string | null;
  onClearFeedback?: () => void;
  onDirtyChange?: (dirty: boolean) => void;
  onQWeatherSubmit: (payload: QWeatherApiKeyPayload) => Promise<boolean>;
  onQWeatherDelete?: () => Promise<boolean>;
};

/**
 * 渲染可选扩展服务（和风天气）密钥管理卡片。
 *
 * Args:
 *   title: 面板标题。
 *   description: 当前页面语境下的说明文案。
 *   status: 后端返回的服务密钥布尔状态。
 *   isSaving: 当前是否有天气密钥保存或清除请求进行中。
 *   errorMessage: 保存或清除失败原因。
 *   successMessage: 保存或清除成功回执。
 *   onClearFeedback: 清理旧反馈的回调。
 *   onDirtyChange: 向外汇报是否有未保存草稿。
 *   onQWeatherSubmit: 单独验证并保存和风天气服务配置的回调。
 *   onQWeatherDelete: 清除已保存和风天气配置的回调。
 *
 * Returns:
 *   可填写、验证保存及确认清除和风天气凭据的表单卡片。
 */
export function ServiceKeysPanel({
  title,
  description,
  status,
  isSaving,
  errorMessage,
  successMessage = null,
  onClearFeedback,
  onDirtyChange,
  onQWeatherSubmit,
  onQWeatherDelete
}: ServiceKeysPanelProps): JSX.Element {
  const inputId = useId();
  const [qweatherApiKey, setQweatherApiKey] = useState("");
  const [qweatherApiHost, setQweatherApiHost] = useState("");
  const [hasLocalEdit, setHasLocalEdit] = useState(false);
  const [isConfirmClearOpen, setIsConfirmClearOpen] = useState(false);

  const trimmedQweatherApiKey = qweatherApiKey.trim();
  const trimmedQweatherApiHost = qweatherApiHost.trim();
  const isDirty =
    hasLocalEdit && (trimmedQweatherApiKey.length > 0 || trimmedQweatherApiHost.length > 0);
  const hasPartialConfig =
    (trimmedQweatherApiKey.length > 0 && trimmedQweatherApiHost.length === 0) ||
    (trimmedQweatherApiHost.length > 0 && trimmedQweatherApiKey.length === 0);
  const isQWeatherSubmitDisabled =
    isSaving || trimmedQweatherApiKey.length === 0 || trimmedQweatherApiHost.length === 0;
  const formattedError =
    errorMessage !== null
      ? errorMessage.includes("失败")
        ? errorMessage
        : `和风天气配置失败：${errorMessage}`
      : null;

  useEffect(() => {
    onDirtyChange?.(isDirty);
  }, [isDirty, onDirtyChange]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  function handleDiscardDraft(): void {
    setQweatherApiKey("");
    setQweatherApiHost("");
    setHasLocalEdit(false);
    onClearFeedback?.();
  }

  /**
   * 验证并保存可选和风天气密钥。
   *
   * Args:
   *   event: 表单提交事件。
   */
  async function handleQWeatherSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (isQWeatherSubmitDisabled) {
      return;
    }

    const succeeded = await onQWeatherSubmit({
      qweather_api_key: trimmedQweatherApiKey,
      qweather_api_host: trimmedQweatherApiHost
    });
    if (succeeded) {
      setQweatherApiKey("");
      setQweatherApiHost("");
      setHasLocalEdit(false);
    }
  }

  async function handleConfirmClear(): Promise<void> {
    if (isSaving || onQWeatherDelete === undefined) {
      return;
    }
    const succeeded = await onQWeatherDelete();
    if (succeeded) {
      setQweatherApiKey("");
      setQweatherApiHost("");
      setHasLocalEdit(false);
      setIsConfirmClearOpen(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {formattedError !== null && !isConfirmClearOpen ? (
          <InlineBanner
            message={formattedError}
            onDismiss={onClearFeedback}
            tone="error"
          />
        ) : null}

        {successMessage !== null ? (
          <InlineBanner
            message={successMessage}
            onDismiss={onClearFeedback}
            tone="success"
          />
        ) : null}

        <form autoComplete="off" className="space-y-2" onSubmit={(event) => void handleQWeatherSubmit(event)}>
          <SettingRow
            description="可选；填写和风控制台分配的 API Host 与 API Key，配置后天气查询工具将使用实时数据。"
            layout="field"
            title="和风天气服务配置"
          >
            <div className="space-y-3">
              <div className="flex items-center justify-between gap-2">
                <Badge variant={status.has_qweather_api_key ? "success" : "secondary"}>
                  {status.has_qweather_api_key ? "已配置" : "未配置"}
                </Badge>
                {status.has_qweather_api_key && onQWeatherDelete !== undefined ? (
                  <Button
                    className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                    disabled={isSaving}
                    onClick={() => {
                      onClearFeedback?.();
                      setIsConfirmClearOpen(true);
                    }}
                    size="sm"
                    type="button"
                    variant="ghost"
                  >
                    清除已保存配置
                  </Button>
                ) : null}
              </div>

              <div className="space-y-1">
                <label className="block text-xs font-medium" htmlFor={`${inputId}-host`}>
                  和风天气 API Host
                </label>
                <Input
                  aria-label="和风天气 API Host"
                  autoComplete="off"
                  data-1p-ignore="true"
                  data-bwignore="true"
                  data-form-type="other"
                  data-lpignore="true"
                  disabled={isSaving}
                  id={`${inputId}-host`}
                  onChange={(event) => {
                    setHasLocalEdit(true);
                    setQweatherApiHost(event.target.value);
                    onClearFeedback?.();
                  }}
                  placeholder="abc1234xyz.def.qweatherapi.com"
                  value={qweatherApiHost}
                />
              </div>

              <div className="space-y-1">
                <label className="block text-xs font-medium" htmlFor={`${inputId}-key`}>
                  和风天气 API Key
                </label>
                <PasswordInput
                  aria-label="和风天气 API Key"
                  disabled={isSaving}
                  hideLabel="隐藏和风天气 API Key"
                  id={`${inputId}-key`}
                  onChange={(event) => {
                    setHasLocalEdit(true);
                    setQweatherApiKey(event.target.value);
                    onClearFeedback?.();
                  }}
                  placeholder={status.has_qweather_api_key ? "重新输入以覆盖已保存密钥" : "请输入 API Key"}
                  showLabel="显示和风天气 API Key"
                  value={qweatherApiKey}
                />
              </div>

              {hasPartialConfig ? (
                <p className="text-xs text-warning" role="status">
                  请同时填写 API Host 与 API Key 后再验证保存。
                </p>
              ) : null}

              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs text-muted-foreground">
                  {isDirty ? "有未保存的修改" : ""}
                </span>
                <div className="flex items-center gap-2">
                  {isDirty ? (
                    <Button disabled={isSaving} onClick={handleDiscardDraft} type="button" variant="outline">
                      放弃修改
                    </Button>
                  ) : null}
                  <Button disabled={isQWeatherSubmitDisabled} type="submit">
                    {isSaving ? "验证中…" : "验证并保存"}
                  </Button>
                </div>
              </div>
            </div>
          </SettingRow>
        </form>
      </CardContent>

      <ConfirmDialog
        cancelLabel="取消"
        confirmLabel="确认清除"
        description="清除后将移除已保存的和风天气 API Host 与 API Key，天气工具在重新配置前将不可用。"
        errorMessage={isConfirmClearOpen ? formattedError : null}
        onConfirm={handleConfirmClear}
        onOpenChange={(open) => {
          if (!open && !isSaving) {
            setIsConfirmClearOpen(false);
            onClearFeedback?.();
          }
        }}
        open={isConfirmClearOpen}
        pending={isSaving}
        title="清除和风天气配置？"
        variant="destructive"
      />
    </Card>
  );
}
