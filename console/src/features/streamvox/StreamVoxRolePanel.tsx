import { type FormEvent, useEffect, useState } from "react";

import { EmptyState } from "@/components/layout/EmptyState";
import { SettingRow } from "@/components/layout/SettingRow";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type {
  StreamVoxConfigPayload,
  StreamVoxCreateRolePayload,
  StreamVoxPreviewRolePayload,
  StreamVoxRuntimeState
} from "../../api/contracts/streamvox";
import { formatTtsBackendLabel } from "../bootstrap/TtsExecutionPanel";
import { getStreamVoxModelDisplayName } from "./streamVoxModelOptions";

export type StreamVoxRolePanelProps = {
  runtime: StreamVoxRuntimeState | null;
  isSaving: boolean;
  errorMessage?: string | null;
  onSaveConfig: (payload: StreamVoxConfigPayload) => Promise<void>;
  onCreateRole: (payload: StreamVoxCreateRolePayload) => Promise<void | boolean>;
  onPreviewRole: (payload: StreamVoxPreviewRolePayload) => Promise<Blob | null>;
  onDeleteRole: (roleName: string) => Promise<void | boolean>;
  onCaptureCurrentVoice: () => Promise<void>;
};

type PendingAction =
  | { type: "create" }
  | { type: "capture" }
  | { type: "preview"; roleName: string }
  | { type: "default"; roleName: string }
  | { type: "delete"; roleName: string };

/**
 * 渲染当前语音模型下的音色管理面板，提供清晰的操作中状态、就近试听回放与删除二次确认。
 *
 * Args:
 *   runtime: 当前本地语音运行状态。
 *   isSaving: 是否正在保存配置或语音未就绪。
 *   onSaveConfig: 保存默认音色。
 *   onCreateRole: 创建新音色。
 *   onPreviewRole: 试听已有音色。
 *   onDeleteRole: 删除已有音色。
 *   onCaptureCurrentVoice: 捕获当前运行音色回角色卡。
 *
 * Returns:
 *   音色创建、试听和角色管理界面。
 */
export function StreamVoxRolePanel({
  runtime,
  isSaving,
  errorMessage = null,
  onSaveConfig,
  onCreateRole,
  onPreviewRole,
  onDeleteRole,
  onCaptureCurrentVoice
}: StreamVoxRolePanelProps): JSX.Element {
  const [newRoleName, setNewRoleName] = useState("");
  const [newRolePromptText, setNewRolePromptText] = useState("");
  const [newRoleAudioFile, setNewRoleAudioFile] = useState<File | null>(null);
  const [uploadedAudioUrl, setUploadedAudioUrl] = useState<string | null>(null);
  const [previewText, setPreviewText] = useState("你好，这是当前角色音色的试听。");
  const [previewAudioUrl, setPreviewAudioUrl] = useState<string | null>(null);
  const [previewedRoleName, setPreviewedRoleName] = useState<string | null>(null);
  const [pendingAction, setPendingAction] = useState<PendingAction | null>(null);
  const [deleteCandidateRole, setDeleteCandidateRole] = useState<string | null>(null);
  const [localDeleteError, setLocalDeleteError] = useState<string | null>(null);
  const [showParentErrorInDeleteDialog, setShowParentErrorInDeleteDialog] = useState(false);

  useEffect(() => {
    if (newRoleAudioFile === null) {
      setUploadedAudioUrl(null);
      return;
    }

    const objectUrl = URL.createObjectURL(newRoleAudioFile);
    setUploadedAudioUrl(objectUrl);
    return () => {
      revokeObjectUrlIfSupported(objectUrl);
    };
  }, [newRoleAudioFile]);

  useEffect(() => {
    return () => {
      if (previewAudioUrl !== null) {
        revokeObjectUrlIfSupported(previewAudioUrl);
      }
    };
  }, [previewAudioUrl]);

  async function handleCreateRole(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (isSaving || newRoleAudioFile === null || !newRoleName.trim() || !newRolePromptText.trim()) {
      return;
    }

    setPendingAction({ type: "create" });
    try {
      const succeeded = await onCreateRole({
        role_name: newRoleName.trim(),
        prompt_text: newRolePromptText.trim(),
        audio_file: newRoleAudioFile
      });
      // 失败时保留名称、文本和文件，用户可以直接修正后重试。
      if (succeeded === false) return;
      setNewRoleName("");
      setNewRolePromptText("");
      setNewRoleAudioFile(null);
    } finally {
      setPendingAction(null);
    }
  }

  async function handlePreviewRole(role: string): Promise<void> {
    if (isSaving || !previewText.trim()) {
      return;
    }

    setPendingAction({ type: "preview", roleName: role });
    try {
      const previewBlob = await onPreviewRole({
        role_name: role,
        text: previewText.trim()
      });
      if (previewBlob === null) {
        return;
      }

      setPreviewedRoleName(role);
      setPreviewAudioUrl((currentUrl) => {
        if (currentUrl !== null) {
          revokeObjectUrlIfSupported(currentUrl);
        }
        return URL.createObjectURL(previewBlob);
      });
    } finally {
      setPendingAction(null);
    }
  }

  async function handleUseRoleAsDefault(role: string): Promise<void> {
    if (isSaving || runtime === null || role === runtime.role_name) {
      return;
    }

    setPendingAction({ type: "default", roleName: role });
    try {
      await onSaveConfig({
        model: runtime.model,
        device: runtime.device,
        llama_backend: runtime.llama_backend,
        role_name: role,
        streamvox_seed: runtime.streamvox_seed,
        inference_options: runtime.inference_options
      });
    } finally {
      setPendingAction(null);
    }
  }

  async function handleCaptureCurrentVoice(): Promise<void> {
    if (isSaving) return;
    setPendingAction({ type: "capture" });
    try {
      await onCaptureCurrentVoice();
    } finally {
      setPendingAction(null);
    }
  }

  async function handleConfirmDeleteRole(): Promise<void> {
    if (deleteCandidateRole === null || isSaving) return;
    const roleName = deleteCandidateRole;
    setLocalDeleteError(null);
    setShowParentErrorInDeleteDialog(false);
    setPendingAction({ type: "delete", roleName });
    try {
      const succeeded = await onDeleteRole(roleName);
      // 删除失败时保留确认弹窗与原试听音频，方便用户在弹窗内看清失败原因后重试。
      if (succeeded === false) {
        setShowParentErrorInDeleteDialog(true);
        return;
      }
      if (previewedRoleName === roleName) {
        setPreviewedRoleName(null);
        setPreviewAudioUrl(null);
      }
      setDeleteCandidateRole(null);
    } catch (error) {
      setLocalDeleteError(error instanceof Error ? error.message : "删除音色失败");
    } finally {
      setPendingAction(null);
    }
  }

  const isCreating = pendingAction?.type === "create";
  const isCapturing = pendingAction?.type === "capture";
  const isDeleting = pendingAction?.type === "delete";
  const canSubmitCreate = Boolean(newRoleAudioFile !== null && newRoleName.trim() && newRolePromptText.trim());

  return (
    <Card>
      <CardHeader>
        <CardTitle>音色管理</CardTitle>
        <CardDescription>上传参考音频创建音色，并管理当前模型下的默认音色。</CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        <details className="rounded-lg border px-4 py-3">
          <summary className="cursor-pointer text-sm font-medium">新建音色</summary>
          <form className="space-y-2" onSubmit={(event) => void handleCreateRole(event)}>
            <SettingRow description="在当前模型下创建一个新音色，不会自动切换当前使用音色。" layout="field" title="新音色名称">
              <Input aria-label="新音色名称" disabled={isSaving} onChange={(event) => setNewRoleName(event.target.value)} value={newRoleName} />
            </SettingRow>
            <SettingRow description="填写参考音频中说出的原文，帮助模型准确还原音色。" layout="field" title="参考音频文本">
              <Textarea aria-label="参考音频文本" disabled={isSaving} onChange={(event) => setNewRolePromptText(event.target.value)} rows={3} value={newRolePromptText} />
            </SettingRow>
            <SettingRow description="本轮支持单参考音频；创建成功后音色缓存由当前模型独立维护。" layout="field" title="参考音频文件">
              <input
                accept="audio/*"
                aria-label="参考音频文件"
                className="w-full text-sm text-muted-foreground file:mr-3 file:rounded-md file:border file:border-input file:bg-card file:px-3 file:py-1.5 file:text-sm file:font-medium file:text-foreground hover:file:bg-accent"
                disabled={isSaving}
                onChange={(event) => setNewRoleAudioFile(event.target.files?.[0] ?? null)}
                type="file"
              />
            </SettingRow>
            {uploadedAudioUrl !== null ? (
              <audio aria-label="上传原音频试听" className="w-full" controls src={uploadedAudioUrl} />
            ) : null}
            <div className="flex flex-wrap items-center gap-3 pt-2">
              <Button disabled={isSaving || !canSubmitCreate} type="submit">
                {isCreating ? "创建中…" : "创建音色"}
              </Button>
              {!canSubmitCreate && !isSaving ? (
                <span className="text-xs text-muted-foreground">填写名称、参考文本并选择音频文件后即可创建。</span>
              ) : null}
            </div>
          </form>
        </details>

        <div className="space-y-4 border-t pt-6">
          {runtime === null ? (
            <EmptyState>正在读取语音服务运行状态。</EmptyState>
          ) : (
            <>
              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-1 rounded-lg border bg-muted/30 p-4">
                  <span className="text-xs text-muted-foreground">当前模型</span>
                  <strong className="block text-sm font-semibold">
                    {getStreamVoxModelDisplayName(runtime.model)}
                  </strong>
                  <small className="text-xs text-muted-foreground">
                    {formatTtsBackendLabel(runtime.device)} · {formatTtsBackendLabel(runtime.llama_backend)}
                  </small>
                </div>
                <div className="space-y-1 rounded-lg border bg-muted/30 p-4">
                  <span className="text-xs text-muted-foreground">采样率</span>
                  <strong className="block text-sm font-semibold">{runtime.sample_rate} Hz</strong>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button
                  aria-label="更新到当前角色卡"
                  disabled={isSaving}
                  onClick={() => void handleCaptureCurrentVoice()}
                  type="button"
                >
                  {isCapturing ? "正在更新到角色卡…" : "更新到当前角色卡"}
                </Button>
              </div>
              <SettingRow description="点击任一音色「试听」时，会用这里的文本生成一段试听音频并显示在对应行下方。" layout="field" title="推理试听文本">
                <Textarea aria-label="推理试听文本" disabled={isSaving} onChange={(event) => setPreviewText(event.target.value)} rows={2} value={previewText} />
              </SettingRow>
              <div aria-label="当前模型音色列表" className="space-y-3">
                {runtime.roles.map((role) => {
                  const isCurrentRole = role === runtime.role_name;
                  const isPreviewingThis = pendingAction?.type === "preview" && pendingAction.roleName === role;
                  const isSwitchingThis = pendingAction?.type === "default" && pendingAction.roleName === role;
                  const isDeletingThis = pendingAction?.type === "delete" && pendingAction.roleName === role;
                  const hasPreviewForThis = previewedRoleName === role && previewAudioUrl !== null;

                  return (
                    <article className="space-y-3 rounded-lg border p-4" key={role}>
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="space-y-1">
                          <h3 className="text-sm font-medium">{role}</h3>
                          <p className="text-xs text-muted-foreground">
                            {isCurrentRole ? "当前使用 · 默认音色" : "备用音色"}
                          </p>
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                          <Button
                            aria-label={`试听 ${role}`}
                            disabled={isSaving || !previewText.trim()}
                            onClick={() => void handlePreviewRole(role)}
                            size="sm"
                            type="button"
                            variant="outline"
                          >
                            {isPreviewingThis ? "合成试听中…" : "试听"}
                          </Button>
                          <Button
                            aria-label={`设为默认音色 ${role}`}
                            disabled={isSaving || isCurrentRole}
                            onClick={() => void handleUseRoleAsDefault(role)}
                            size="sm"
                            type="button"
                            variant="outline"
                          >
                            {isSwitchingThis ? "切换中…" : isCurrentRole ? "当前默认" : "设为默认音色"}
                          </Button>
                          {!isCurrentRole ? (
                            <Button
                              aria-label={`删除 ${role}`}
                              className="ml-2 text-destructive hover:bg-destructive/10 hover:text-destructive"
                              disabled={isSaving}
                              onClick={() => {
                                setLocalDeleteError(null);
                                setShowParentErrorInDeleteDialog(false);
                                setDeleteCandidateRole(role);
                              }}
                              size="sm"
                              type="button"
                              variant="ghost"
                            >
                              {isDeletingThis ? "删除中…" : "删除"}
                            </Button>
                          ) : null}
                        </div>
                      </div>
                      {hasPreviewForThis ? (
                        <div className="space-y-1.5 border-t pt-3">
                          <p className="text-xs text-muted-foreground" role="status">
                            已生成「{role}」的试听音频：
                          </p>
                          <audio aria-label="推理试听音频" className="w-full" controls src={previewAudioUrl} />
                        </div>
                      ) : null}
                    </article>
                  );
                })}
              </div>
            </>
          )}
        </div>
      </CardContent>

      <ConfirmDialog
        cancelLabel="取消"
        confirmLabel="确认删除"
        description={
          deleteCandidateRole !== null
            ? `确定要永久删除音色「${deleteCandidateRole}」吗？删除后对应的本地音色缓存将无法恢复。`
            : ""
        }
        errorMessage={
          localDeleteError ?? (showParentErrorInDeleteDialog ? (errorMessage ?? "删除音色失败，请稍后重试。") : null)
        }
        onConfirm={handleConfirmDeleteRole}
        onOpenChange={(open) => {
          if (!open && !isDeleting) {
            setDeleteCandidateRole(null);
            setLocalDeleteError(null);
            setShowParentErrorInDeleteDialog(false);
          }
        }}
        open={deleteCandidateRole !== null}
        pending={isDeleting}
        title="删除自定义音色？"
        variant="destructive"
      />
    </Card>
  );
}

function revokeObjectUrlIfSupported(objectUrl: string): void {
  if (typeof URL.revokeObjectURL === "function") {
    URL.revokeObjectURL(objectUrl);
  }
}
