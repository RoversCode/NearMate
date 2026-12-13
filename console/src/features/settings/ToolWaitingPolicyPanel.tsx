import { useEffect, useId, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";

import {
  type ToolWaitingFamily,
  type ToolWaitingPoliciesPayload,
  type ToolWaitingTool
} from "../../api/contracts/toolWaitingPolicies";
import {
  fetchToolWaitingPolicies,
  updateToolWaitingFamilyPolicy,
  updateToolWaitingToolPolicy
} from "../../api/services/toolWaitingPolicies";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";

/**
 * 展示工具等待句的启用状态，展开后编辑分类默认值和单个工具例外。
 *
 * Args:
 *   baseUrl: 控制面 HTTP 根地址。
 *   onDirtyChange: 向外汇报当前是否存在未保存的等待句草稿。
 *
 * Returns:
 *   紧凑的策略列表，包含保存反馈、放弃编辑、读取失败重试与恢复继承二次确认。
 */
export function ToolWaitingPolicyPanel({
  baseUrl,
  onDirtyChange
}: {
  baseUrl: string;
  onDirtyChange?: (dirty: boolean) => void;
}): JSX.Element {
  const panelId = useId();
  const [payload, setPayload] = useState<ToolWaitingPoliciesPayload | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [expandedFamilies, setExpandedFamilies] = useState<Set<string>>(new Set());
  // 草稿只存放用户改过的字段，其他项目继续跟随服务端快照；保存一项不会重置其他编辑。
  const [familyDrafts, setFamilyDrafts] = useState<Record<string, string>>({});
  const [toolDrafts, setToolDrafts] = useState<Record<string, string>>({});
  const [customTools, setCustomTools] = useState<Set<string>>(new Set());
  const [hasLocalEdit, setHasLocalEdit] = useState(false);
  const [inheritCandidate, setInheritCandidate] = useState<{
    tool: ToolWaitingTool;
    familyDisplayName: string;
  } | null>(null);
  const [inheritDialogError, setInheritDialogError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const saveInProgress = useRef(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);

  useEffect(() => {
    let isDisposed = false;
    setPayload(null);
    setErrorMessage(null);
    setSavedMessage(null);
    setFamilyDrafts({});
    setToolDrafts({});
    setCustomTools(new Set());
    setHasLocalEdit(false);
    void fetchToolWaitingPolicies(baseUrl)
      .then((nextPayload) => {
        if (!isDisposed) setPayload(nextPayload);
      })
      .catch((error: unknown) => {
        if (!isDisposed) {
          setErrorMessage(error instanceof Error ? error.message : "读取工具等待策略失败");
        }
      });
    return () => { isDisposed = true; };
  }, [baseUrl, loadAttempt]);

  const visibleFamilies = payload?.families.filter((family) => family.latency_class !== "instant") ?? [];
  const isSaving = busyKey !== null;

  const hasAnyDirtyDraft = useMemo(() => {
    if (!hasLocalEdit) {
      return false;
    }
    for (const family of visibleFamilies) {
      const savedPhrases = family.effective_policy.phrases.join("\n");
      if ((familyDrafts[family.family_id] ?? savedPhrases) !== savedPhrases) {
        return true;
      }
      for (const tool of family.tools) {
        if (tool.latency_class === "instant") continue;
        const savedToolPhrases = tool.effective_policy.phrases.join("\n");
        if (customTools.has(tool.name) || (toolDrafts[tool.name] ?? savedToolPhrases) !== savedToolPhrases) {
          return true;
        }
      }
    }
    return false;
  }, [hasLocalEdit, visibleFamilies, familyDrafts, toolDrafts, customTools]);

  useEffect(() => {
    onDirtyChange?.(hasAnyDirtyDraft);
  }, [hasAnyDirtyDraft, onDirtyChange]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  /**
   * 保存分类策略，开关只更改启停状态，文案按钮才提交当前草稿。
   */
  async function saveFamily(
    family: ToolWaitingFamily,
    enabled = family.effective_policy.enabled,
    saveDraft = true
  ): Promise<void> {
    if (saveInProgress.current) return;
    saveInProgress.current = true;
    setBusyKey(family.family_id);
    setErrorMessage(null);
    setSavedMessage(null);
    try {
      const phrases = saveDraft
        ? phrasesFromDraft(familyDrafts[family.family_id] ?? family.effective_policy.phrases.join("\n"))
        : family.effective_policy.phrases;
      const nextPayload = await updateToolWaitingFamilyPolicy(baseUrl, family.family_id, { enabled, phrases });
      setPayload(nextPayload);
      if (saveDraft) {
        setFamilyDrafts((current) => {
          const next = { ...current };
          delete next[family.family_id];
          return next;
        });
      }
      setSavedMessage(`${family.display_name}${saveDraft ? "等待句已保存" : enabled ? "等待反馈已开启" : "等待反馈已关闭"}。`);
    } catch (error: unknown) {
      setErrorMessage(error instanceof Error ? error.message : "保存工具等待策略失败");
    } finally {
      saveInProgress.current = false;
      setBusyKey(null);
    }
  }

  /**
   * 保存单工具文案或恢复继承分类设置，只清除当前工具的草稿。
   */
  async function saveTool(tool: ToolWaitingTool, inheritFamily: boolean): Promise<boolean> {
    if (saveInProgress.current) return false;
    saveInProgress.current = true;
    setBusyKey(tool.name);
    setErrorMessage(null);
    setSavedMessage(null);
    try {
      const nextPayload = await updateToolWaitingToolPolicy(baseUrl, tool.name, inheritFamily
        ? { inherit_family: true }
        : {
            inherit_family: false,
            enabled: tool.user_override?.enabled ?? true,
            phrases: phrasesFromDraft(toolDrafts[tool.name] ?? tool.effective_policy.phrases.join("\n"))
          });
      setPayload(nextPayload);
      setToolDrafts((current) => {
        const next = { ...current };
        delete next[tool.name];
        return next;
      });
      setCustomTools((current) => {
        const next = new Set(current);
        next.delete(tool.name);
        return next;
      });
      setSavedMessage(`${tool.display_name}${inheritFamily ? "已恢复继承分类设置" : "等待句已保存"}。`);
      return true;
    } catch (error: unknown) {
      const message = error instanceof Error ? error.message : "保存工具等待策略失败";
      if (inheritFamily) {
        setInheritDialogError(message);
      }
      setErrorMessage(message);
      return false;
    } finally {
      saveInProgress.current = false;
      setBusyKey(null);
    }
  }

  function clearFamilyDraft(familyId: string): void {
    setFamilyDrafts((current) => {
      const next = { ...current };
      delete next[familyId];
      return next;
    });
  }

  function clearToolLocalDraft(toolName: string, closeCustom: boolean): void {
    setToolDrafts((current) => {
      const next = { ...current };
      delete next[toolName];
      return next;
    });
    if (closeCustom) {
      setCustomTools((current) => {
        const next = new Set(current);
        next.delete(toolName);
        return next;
      });
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>工具等待反馈</CardTitle>
        <CardDescription>工具请求期间先播放一句短回应。开关立即保存，文案编辑后单独保存。</CardDescription>
      </CardHeader>
      <CardContent>
        {errorMessage !== null && inheritCandidate === null ? (
          <div className="mb-3">
            <InlineBanner
              message={errorMessage}
              onDismiss={payload !== null ? () => setErrorMessage(null) : undefined}
              onRetry={payload === null ? () => setLoadAttempt((current) => current + 1) : undefined}
              tone="error"
            />
          </div>
        ) : null}
        {savedMessage !== null ? (
          <div className="mb-3">
            <InlineBanner message={savedMessage} onDismiss={() => setSavedMessage(null)} tone="success" />
          </div>
        ) : null}
        {payload === null && errorMessage === null ? (
          <p className="py-2 text-sm text-muted-foreground" role="status">正在读取工具等待策略…</p>
        ) : null}
        {payload !== null && visibleFamilies.length === 0 ? (
          <p className="py-2 text-sm text-muted-foreground">暂无需要等待反馈的工具。</p>
        ) : null}
        <div className="divide-y">
          {visibleFamilies.map((family) => {
            const isExpanded = expandedFamilies.has(family.family_id);
            const editorId = `${panelId}-${family.family_id}`;
            const savedPhrases = family.effective_policy.phrases.join("\n");
            const familyDraft = familyDrafts[family.family_id] ?? savedPhrases;
            const familyIsDirty = familyDraft !== savedPhrases;
            const visibleTools = family.tools.filter((tool) => tool.latency_class !== "instant");
            return (
              <section key={family.family_id}>
                <div className="flex flex-wrap items-center justify-between gap-3 py-3">
                  <div className="min-w-0 flex-1">
                    <h4 className="text-sm font-medium">{family.display_name}</h4>
                    <p className="mt-0.5 truncate text-xs text-muted-foreground">
                      {familyIsDirty ? "有未保存的文案" : family.effective_policy.phrases[0] || "尚未设置等待句"}
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-3">
                    <span className="text-xs text-muted-foreground">
                      {busyKey === family.family_id ? "保存中…" : family.effective_policy.enabled ? "已开启" : "已关闭"}
                    </span>
                    <Switch
                      aria-label={`${family.effective_policy.enabled ? "关闭" : "开启"}${family.display_name}等待句播报`}
                      checked={family.effective_policy.enabled}
                      disabled={isSaving}
                      onCheckedChange={(checked) => void saveFamily(family, checked, false)}
                    />
                    <Button
                      aria-controls={editorId}
                      aria-expanded={isExpanded}
                      aria-label={`${isExpanded ? "收起" : "编辑"}${family.display_name}等待反馈`}
                      onClick={() => setExpandedFamilies((current) => {
                        const next = new Set(current);
                        if (next.has(family.family_id)) next.delete(family.family_id);
                        else next.add(family.family_id);
                        return next;
                      })}
                      size="sm"
                      type="button"
                      variant="ghost"
                    >
                      {isExpanded ? "收起" : "编辑"}
                      {isExpanded ? <ChevronDown aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
                    </Button>
                  </div>
                </div>
                {isExpanded ? (
                  <div className="space-y-3 border-t border-dashed pb-4 pt-3" id={editorId}>
                    <label className="block text-xs text-muted-foreground" htmlFor={`${editorId}-phrases`}>
                      分类默认等待句 · 每行一句
                    </label>
                    <Textarea
                      aria-label={`${family.display_name}等待句`}
                      disabled={isSaving}
                      id={`${editorId}-phrases`}
                      onChange={(event) => {
                        setHasLocalEdit(true);
                        setFamilyDrafts((current) => ({ ...current, [family.family_id]: event.target.value }));
                        setSavedMessage(null);
                      }}
                      rows={2}
                      value={familyDraft}
                    />
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <span className="text-xs text-muted-foreground">
                        {familyIsDirty ? "有未保存修改" : "与已保存文案一致"}
                      </span>
                      <div className="flex items-center gap-2">
                        {familyIsDirty ? (
                          <Button disabled={isSaving} onClick={() => clearFamilyDraft(family.family_id)} size="sm" type="button" variant="outline">
                            放弃修改
                          </Button>
                        ) : null}
                        <Button disabled={isSaving || !familyIsDirty} onClick={() => void saveFamily(family)} size="sm" type="button">
                          {busyKey === family.family_id ? "保存中…" : `保存${family.display_name}策略`}
                        </Button>
                      </div>
                    </div>
                    {visibleTools.length > 0 ? (
                      <details className="border-t pt-3">
                        <summary className="cursor-pointer text-xs font-medium">单独设置工具（{visibleTools.length}）</summary>
                        <div className="mt-2 divide-y">
                          {visibleTools.map((tool) => {
                            const hasSavedOverride = tool.user_override !== null;
                            const isCustom = customTools.has(tool.name) || hasSavedOverride;
                            const savedToolPhrases = tool.effective_policy.phrases.join("\n");
                            const draft = toolDrafts[tool.name] ?? savedToolPhrases;
                            const toolIsDirty = draft !== savedToolPhrases || customTools.has(tool.name);
                            return (
                              <div className="space-y-2 py-3" key={tool.name}>
                                <div className="flex items-center justify-between gap-3">
                                  <div>
                                    <h5 className="text-sm font-medium">{tool.display_name}</h5>
                                    <p className="text-xs text-muted-foreground">
                                      {hasSavedOverride
                                        ? tool.user_override?.enabled === false
                                          ? "单独配置 · 已关闭"
                                          : "单独配置"
                                        : isCustom
                                          ? "编辑自定义文案（尚未保存）"
                                          : `继承${family.display_name}设置`}
                                    </p>
                                  </div>
                                  <Button
                                    disabled={isSaving}
                                    onClick={() => {
                                      if (!isCustom) {
                                        setHasLocalEdit(true);
                                        setCustomTools((current) => new Set([...current, tool.name]));
                                        setSavedMessage(null);
                                        return;
                                      }
                                      // 尚未保存过覆盖规则时，直接本地收回编辑态，不向后端发无意义的 PUT 请求。
                                      if (!hasSavedOverride) {
                                        clearToolLocalDraft(tool.name, true);
                                        return;
                                      }
                                      setInheritDialogError(null);
                                      setInheritCandidate({ tool, familyDisplayName: family.display_name });
                                    }}
                                    size="sm"
                                    type="button"
                                    variant="outline"
                                  >
                                    {hasSavedOverride
                                      ? `继承${family.display_name}`
                                      : isCustom
                                        ? "取消自定义"
                                        : `自定义${tool.display_name}`}
                                  </Button>
                                </div>
                                {isCustom ? (
                                  <>
                                    <Textarea
                                      aria-label={`${tool.display_name}等待句`}
                                      disabled={isSaving}
                                      onChange={(event) => {
                                        setHasLocalEdit(true);
                                        setToolDrafts((current) => ({ ...current, [tool.name]: event.target.value }));
                                        setSavedMessage(null);
                                      }}
                                      rows={2}
                                      value={draft}
                                    />
                                    <div className="flex flex-wrap items-center justify-between gap-3">
                                      <span className="text-xs text-muted-foreground">
                                        {toolIsDirty ? "有未保存修改" : "与已保存文案一致"}
                                      </span>
                                      <div className="flex items-center gap-2">
                                        {toolIsDirty ? (
                                          <Button
                                            disabled={isSaving}
                                            onClick={() => clearToolLocalDraft(tool.name, !hasSavedOverride)}
                                            size="sm"
                                            type="button"
                                            variant="outline"
                                          >
                                            放弃修改
                                          </Button>
                                        ) : null}
                                        <Button disabled={isSaving || !toolIsDirty} onClick={() => void saveTool(tool, false)} size="sm" type="button">
                                          {busyKey === tool.name ? "保存中…" : `保存${tool.display_name}策略`}
                                        </Button>
                                      </div>
                                    </div>
                                  </>
                                ) : null}
                              </div>
                            );
                          })}
                        </div>
                      </details>
                    ) : null}
                  </div>
                ) : null}
              </section>
            );
          })}
        </div>
      </CardContent>

      <ConfirmDialog
        cancelLabel="取消"
        confirmLabel="确认恢复继承"
        description={
          inheritCandidate !== null
            ? `确定要清除「${inheritCandidate.tool.display_name}」的自定义等待句，并恢复继承「${inheritCandidate.familyDisplayName}」默认设置吗？`
            : ""
        }
        errorMessage={inheritDialogError}
        onConfirm={async () => {
          if (inheritCandidate === null) return;
          setInheritDialogError(null);
          const ok = await saveTool(inheritCandidate.tool, true);
          if (ok) {
            setInheritCandidate(null);
            setInheritDialogError(null);
          }
        }}
        onOpenChange={(open) => {
          if (!open && !isSaving) {
            setInheritCandidate(null);
            setInheritDialogError(null);
          }
        }}
        open={inheritCandidate !== null}
        pending={isSaving}
        title="恢复继承分类默认设置？"
        variant="destructive"
      />
    </Card>
  );
}

/** 把逐行编辑的等待句整理成服务端列表。 */
function phrasesFromDraft(value: string): string[] {
  return value.split(/\r?\n/).map((line) => line.trim()).filter((line) => line.length > 0);
}
