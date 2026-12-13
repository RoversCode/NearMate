import { type FormEvent, useEffect, useRef, useState } from "react";
import type { ConsoleSettings } from "../../api/contracts/settings";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Textarea } from "@/components/ui/textarea";

type UserProfileSettingsFormProps = {
  settings: ConsoleSettings;
  isSaving: boolean;
  onDirtyChange?: (dirty: boolean) => void;
  onSave: (settings: ConsoleSettings) => Promise<void | boolean>;
};

/**
 * 渲染用户资料设置表单卡片，具备未修改禁用、保存成功回执、放弃修改和草稿防覆盖保护。
 *
 * Args:
 *   settings: 后端返回的完整设置快照。
 *   isSaving: 当前设置保存状态。
 *   onDirtyChange: 向外汇报当前表单是否存在未保存修改。
 *   onSave: 提交完整快照的保存回调。
 *
 * Returns:
 *   可编辑自我简介和自由补充的用户资料卡片。
 */
export function UserProfileSettingsForm({
  settings,
  isSaving,
  onDirtyChange,
  onSave
}: UserProfileSettingsFormProps): JSX.Element {
  const [userSelfIntro, setUserSelfIntro] = useState(settings.user_self_intro);
  const [userExtraNotes, setUserExtraNotes] = useState(settings.user_extra_notes);
  const [hasLocalEdit, setHasLocalEdit] = useState(false);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const hasLocalEditRef = useRef(false);
  hasLocalEditRef.current = hasLocalEdit;
  const isDirty =
    hasLocalEdit &&
    (userSelfIntro !== settings.user_self_intro || userExtraNotes !== settings.user_extra_notes);

  useEffect(() => {
    // 仅在用户尚未手动修改草稿时同步远端快照，避免后台推送的设置刷新悄悄覆盖正在打字的内容。
    if (!hasLocalEditRef.current) {
      setUserSelfIntro(settings.user_self_intro);
      setUserExtraNotes(settings.user_extra_notes);
    }
  }, [settings.user_self_intro, settings.user_extra_notes]);

  useEffect(() => {
    onDirtyChange?.(isDirty);
  }, [isDirty, onDirtyChange]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  /**
   * 提交用户资料设置。
   *
   * Args:
   *   event: 表单提交事件。
   */
  async function handleSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (isSaving || !isDirty) {
      return;
    }

    setSavedMessage(null);
    const trimmedIntro = userSelfIntro.trim();
    const trimmedNotes = userExtraNotes.trim();
    // 提交完整设置快照，避免只保存用户资料时覆盖其他普通设置字段。
    const result = await onSave({
      ...settings,
      user_self_intro: trimmedIntro,
      user_extra_notes: trimmedNotes
    });
    if (result !== false) {
      setUserSelfIntro(trimmedIntro);
      setUserExtraNotes(trimmedNotes);
      hasLocalEditRef.current = false;
      setHasLocalEdit(false);
      setSavedMessage("我的信息已保存。");
    }
  }

  function handleReset(): void {
    setUserSelfIntro(settings.user_self_intro);
    setUserExtraNotes(settings.user_extra_notes);
    hasLocalEditRef.current = false;
    setHasLocalEdit(false);
    setSavedMessage(null);
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>我的信息</CardTitle>
        <CardDescription>
          这些内容只来自你在控制台的手动填写；每个角色怎么称呼你，请在角色卡里配置。
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {savedMessage !== null ? (
          <InlineBanner
            message={savedMessage}
            onDismiss={() => setSavedMessage(null)}
            tone="success"
          />
        ) : null}

        <form className="space-y-5" onSubmit={(event) => void handleSubmit(event)}>
          <div className="space-y-2">
            <h3 className="text-sm font-medium">自我简介</h3>
            <Textarea
              aria-label="自我简介"
              disabled={isSaving}
              onChange={(event) => {
                const nextValue = event.target.value;
                setUserSelfIntro(nextValue);
                setHasLocalEdit(
                  nextValue !== settings.user_self_intro || userExtraNotes !== settings.user_extra_notes
                );
                setSavedMessage(null);
              }}
              rows={3}
              value={userSelfIntro}
            />
            <p className="text-sm text-muted-foreground">简短介绍你是谁、现在主要在做什么。</p>
          </div>

          <div className="space-y-2">
            <h3 className="text-sm font-medium">自由补充</h3>
            <Textarea
              aria-label="自由补充"
              disabled={isSaving}
              onChange={(event) => {
                const nextValue = event.target.value;
                setUserExtraNotes(nextValue);
                setHasLocalEdit(
                  userSelfIntro !== settings.user_self_intro || nextValue !== settings.user_extra_notes
                );
                setSavedMessage(null);
              }}
              rows={4}
              value={userExtraNotes}
            />
            <p className="text-sm text-muted-foreground">补充少量你希望角色了解的稳定背景。</p>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <span className="text-xs text-muted-foreground">
              {isDirty ? "有未保存的修改" : "与已保存内容一致"}
            </span>
            <div className="flex items-center gap-2">
              {isDirty ? (
                <Button disabled={isSaving} onClick={handleReset} type="button" variant="outline">
                  放弃修改
                </Button>
              ) : null}
              <Button disabled={isSaving || !isDirty} type="submit">
                {isSaving ? "保存中…" : "保存我的信息"}
              </Button>
            </div>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
