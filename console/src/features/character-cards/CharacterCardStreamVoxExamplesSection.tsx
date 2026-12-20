import {
  CHARACTER_CARD_EXPECTED_TOOLS,
  type CharacterCard,
  type CharacterCardExpectedTool,
  isCharacterCardExpectedTool
} from "../../api/contracts/characterCards";
import { type StreamVoxExampleRow, resolveStreamVoxExampleSet } from "./characterCardDraft";
import { InlineBanner } from "@/components/ui/InlineBanner";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";

import { CharacterField, FieldGroup, TextAreaField, TextField, useStableRowKeys } from "./CharacterCardFields";

const STREAMVOX_EXAMPLE_MODEL_OPTIONS = [
  { value: "generic", label: "通用" },
  { value: "voxcpm2-gguf", label: "VoxCPM2（GGUF）" },
  { value: "s2-pro-4b-gguf", label: "S2-Pro 4B（GGUF）" },
  { value: "breeze-tts-2-gguf", label: "Breeze TTS 2（GGUF）" }
];

const EXPECTED_TOOL_LABEL_BY_ID: Record<CharacterCardExpectedTool, string> = {
  lookup_current_fact: "当前事实查询",
  analyze_deeply: "深度分析",
  start_background_work: "后台工作"
};

/**
 * 渲染 StreamVox 模型示例编辑区。
 *
 * Args:
 *   card: 当前草稿角色卡。
 *   targetModel: 当前编辑的目标模型。
 *   disabled: 是否禁用自动生成动作。
 *   characterAuthoringEnabled: 角色创作 LLM 职责是否已启用。
 *   isGenerating: 当前是否正在调用模型生成示例。
 *   generationMessage: 生成完成后的提示。
 *   onTargetModelChange: 切换模型槽位。
 *   onGenerate: 生成模型示例。
 *   onExamplesChange: 写回当前模型槽位的示例集。
 *
 * Returns:
 *   模型示例选择器和示例编辑器。
 */
export function StreamVoxExamplesSectionEditor({
  card,
  targetModel,
  disabled,
  characterAuthoringEnabled = true,
  isGenerating = false,
  rowKeyEpoch = 0,
  generationMessage,
  onTargetModelChange,
  onGenerate,
  onExamplesChange
}: {
  card: CharacterCard;
  targetModel: string;
  disabled: boolean;
  characterAuthoringEnabled?: boolean;
  isGenerating?: boolean;
  rowKeyEpoch?: number;
  generationMessage: string | null;
  onTargetModelChange: (targetModel: string) => void;
  onGenerate: () => void;
  onExamplesChange: (targetModel: string, value: StreamVoxExampleRow[]) => void;
}): JSX.Element {
  const exampleSet = resolveStreamVoxExampleSet(card, targetModel);

  return (
    <FieldGroup title="模型示例">
      <CharacterField description="选择当前要生成或编辑的模型槽位。" title="示例目标模型">
        <Select aria-label="示例目标模型" onChange={(event) => onTargetModelChange(event.target.value)} value={targetModel}>
          {STREAMVOX_EXAMPLE_MODEL_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </Select>
      </CharacterField>
      <div className="space-y-2">
        <Button disabled={disabled || isGenerating} onClick={onGenerate} type="button" variant="outline">
          {isGenerating ? "正在生成…" : "生成模型示例"}
        </Button>
        {!characterAuthoringEnabled ? (
          <InlineBanner
            message="当前未开启角色创作模型，无法自动生成模型示例；仍可手动填写。如需开启，请前往「设置 → AI 与服务」。"
            tone="info"
          />
        ) : null}
      </div>
      {generationMessage !== null ? <InlineBanner message={generationMessage} tone="success" /> : null}
      <StreamVoxExampleEditor
        scopeKey={`${card.meta.card_id}:${targetModel}:${rowKeyEpoch}`}
        value={exampleSet.items}
        onChange={(value) => onExamplesChange(targetModel, value)}
      />
    </FieldGroup>
  );
}

/**
 * 渲染单个模型槽位下的示例列表编辑器。
 *
 * Args:
 *   scopeKey: 角色卡与模型槽位标识，用于隔离不同槽位的行 key。
 *   value: 当前槽位的示例行。
 *   onChange: 示例列表变化回调。
 *
 * Returns:
 *   可按任意位置增删的示例行编辑区。
 */
function StreamVoxExampleEditor({
  scopeKey,
  value,
  onChange
}: {
  scopeKey: string;
  value: StreamVoxExampleRow[];
  onChange: (value: StreamVoxExampleRow[]) => void;
}): JSX.Element {
  const resolvedValue = value.length > 0 ? value : [emptyStreamVoxExampleRow()];
  const { keys, removeKeyAt } = useStableRowKeys(resolvedValue.length, scopeKey);

  function removeAt(index: number): void {
    removeKeyAt(index);
    onChange(resolvedValue.filter((_, itemIndex) => itemIndex !== index));
  }

  return (
    <div className="space-y-4">
      {resolvedValue.map((scenario, index) => {
        const canRemove =
          resolvedValue.length > 1 ||
          Boolean(scenario.title || scenario.user || scenario.char || scenario.expected_tool !== null);
        return (
          <div className="space-y-3 rounded-lg border bg-muted/30 p-4" key={keys[index]}>
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-muted-foreground">模型示例 {index + 1}</span>
              {canRemove ? (
                <Button
                  aria-label={`删除模型示例 ${index + 1}`}
                  className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                  onClick={() => removeAt(index)}
                  size="sm"
                  type="button"
                  variant="ghost"
                >
                  删除此条
                </Button>
              ) : null}
            </div>
            <TextField
              description="写这条示例演示的产品情境。"
              label={`示例标题 ${index + 1}`}
              onChange={(nextTitle) =>
                onChange(resolvedValue.map((item, itemIndex) => (itemIndex === index ? { ...item, title: nextTitle } : item)))
              }
              value={scenario.title}
            />
            <TextAreaField
              description="写用户会怎么触发这个场景。"
              label={`示例用户 ${index + 1}`}
              onChange={(nextUser) =>
                onChange(resolvedValue.map((item, itemIndex) => (itemIndex === index ? { ...item, user: nextUser } : item)))
              }
              value={scenario.user}
            />
            <TextAreaField
              description="写角色在该模型能力下会说出口的话。"
              label={`示例角色 ${index + 1}`}
              onChange={(nextChar) =>
                onChange(resolvedValue.map((item, itemIndex) => (itemIndex === index ? { ...item, char: nextChar } : item)))
              }
              value={scenario.char}
            />
            <CharacterField
              description="选择这条示例预期触发的现役能力；不需要调用工具时选择无。"
              title={`预期工具 ${index + 1}`}
            >
              <Select
                aria-label={`预期工具 ${index + 1}`}
                onChange={(event) => {
                  const nextExpectedTool = event.target.value;
                  if (nextExpectedTool !== "" && !isCharacterCardExpectedTool(nextExpectedTool)) {
                    return;
                  }
                  onChange(
                    resolvedValue.map((item, itemIndex) =>
                      itemIndex === index
                        ? { ...item, expected_tool: nextExpectedTool === "" ? null : nextExpectedTool }
                        : item
                    )
                  );
                }}
                value={scenario.expected_tool ?? ""}
              >
                <option value="">无（直接回答）</option>
                {CHARACTER_CARD_EXPECTED_TOOLS.map((expectedTool) => (
                  <option key={expectedTool} value={expectedTool}>
                    {EXPECTED_TOOL_LABEL_BY_ID[expectedTool]}
                  </option>
                ))}
              </Select>
            </CharacterField>
          </div>
        );
      })}
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => onChange([...resolvedValue, emptyStreamVoxExampleRow()])} type="button" variant="outline">
          添加模型示例
        </Button>
      </div>
    </div>
  );
}

function emptyStreamVoxExampleRow(): StreamVoxExampleRow {
  return { title: "", user: "", char: "", expected_tool: null };
}
