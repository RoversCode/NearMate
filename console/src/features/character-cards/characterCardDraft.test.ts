import { describe, expect, it } from "vitest";

import { createCharacterCardPayload, createCharacterCardsPayload } from "../../test/characterCardFixtures";
import {
  areCharacterCardsEquivalent,
  buildCloneCardId,
  mergeCharacterCardDraft,
  parseEmotionGradingText,
  parseVoiceInferenceOptionsText,
  parseVoiceSeedText,
  prepareCharacterCardForSave,
  shouldSyncDraftFromActivePayload,
  updateExampleDialoguesField,
  updateListField,
  updateRelationshipsField,
  updateStreamVoxExamplesField,
  validateEmotionGradingText
} from "./characterCardDraft";

describe("character card draft helpers", () => {
  it("合并资产刷新时保留脏列表并接纳未编辑的封面和语音摘要", () => {
    const baseline = createCharacterCardPayload().card!;
    const draft = { ...baseline, inner_core: { ...baseline.inner_core, values: ["本地草稿"] } };
    const incoming = createCharacterCardPayload().card!;
    incoming.meta.avatar_path = "assets/new-cover.jpg";
    incoming.meta.voice_binding.audio_sha256 = "new-audio-hash";
    incoming.inner_core.values = ["服务端列表"];

    const merged = mergeCharacterCardDraft(draft, baseline, incoming);
    expect(merged.inner_core.values).toEqual(["本地草稿"]);
    expect(merged.meta.avatar_path).toBe("assets/new-cover.jpg");
    expect(merged.meta.voice_binding.audio_sha256).toBe("new-audio-hash");
    expect(baseline.meta.avatar_path).toBeNull();
  });

  it("合并字典不把已删除参数变成 undefined 条目", () => {
    expect(mergeCharacterCardDraft({ a: 3, b: 2 }, { a: 1, b: 2 }, { a: 1 })).toEqual({ a: 3 });
    expect(mergeCharacterCardDraft({ a: 1 }, { a: 1, b: 2 }, { a: 3, b: 4 })).toEqual({ a: 3 });
  });

  it("保存前会过滤空白列表项并规范化模型示例", () => {
    const payload = createCharacterCardPayload();
    if (payload.card === null) {
      throw new Error("测试角色卡不应为空");
    }

    const preparedCard = prepareCharacterCardForSave({
      ...payload.card,
      inner_core: {
        ...payload.card.inner_core,
        values: [" 温柔 ", "", "清醒"]
      },
      voiceprint: {
        ...payload.card.voiceprint,
        streamvox_examples: {
          generic: {
            items: [
              {
                title: " 问候 ",
                user: " 你好 ",
                char: " 你好呀 ",
                expected_tool: "start_background_work"
              },
              {
                title: " 看图 ",
                user: " 这张截图是什么 ",
                char: " 这是设置界面 ",
                expected_tool: null
              },
              { title: "", user: "缺标题", char: "应丢弃", expected_tool: null }
            ]
          },
          models: {}
        }
      }
    });

    expect(preparedCard.inner_core.values).toEqual(["温柔", "清醒"]);
    expect(preparedCard.voiceprint.streamvox_examples.generic.items).toEqual([
      { title: "问候", user: "你好", char: "你好呀", expected_tool: "start_background_work" },
      { title: "看图", user: "这张截图是什么", char: "这是设置界面", expected_tool: null }
    ]);
  });

  it("只有草稿仍对应当前激活卡时才同步父级刷新", () => {
    const activePayload = createCharacterCardPayload();
    const draftCard = activePayload.card;
    if (draftCard === null) {
      throw new Error("测试角色卡不应为空");
    }

    expect(shouldSyncDraftFromActivePayload(draftCard, activePayload)).toBe(true);
    expect(
      shouldSyncDraftFromActivePayload(
        {
          ...draftCard,
          meta: {
            ...draftCard.meta,
            card_id: "other-card"
          }
        },
        activePayload
      )
    ).toBe(false);
  });

  it("复制角色卡时会生成不冲突的编号", () => {
    const cardsPayload = createCharacterCardsPayload();

    expect(buildCloneCardId("yae-miko", cardsPayload.cards)).toBe("yae-miko_copy");
    expect(buildCloneCardId("huohua", cardsPayload.cards)).toBe("huohua_copy");
  });

  it("编辑态保留换行、空行和半填项，保存前才统一规范化", () => {
    const baseCard = createCharacterCardPayload().card!;
    const afterEnter = updateListField(baseCard, "inner_core.values", "护短\n");
    expect(afterEnter.inner_core.values).toEqual(["护短", ""]);

    const withBlankRelationship = updateRelationshipsField(baseCard, [
      ...baseCard.relationships.social_relationships,
      { type: "", pattern: "" }
    ]);
    expect(withBlankRelationship.relationships.social_relationships).toHaveLength(
      baseCard.relationships.social_relationships.length + 1
    );

    const withPartialDialogue = updateExampleDialoguesField(baseCard, [{ user: "只有用户说话", char: "" }]);
    expect(withPartialDialogue.voiceprint.example_dialogues.items).toEqual([{ user: "只有用户说话", char: "" }]);

    const withBlankModelExample = updateStreamVoxExamplesField(baseCard, "generic", {
      items: [{ title: "新情境", user: "", char: "", expected_tool: null }]
    });
    expect(withBlankModelExample.voiceprint.streamvox_examples.generic.items).toHaveLength(1);

    const prepared = prepareCharacterCardForSave(withPartialDialogue);
    expect(prepared.voiceprint.example_dialogues.items).toEqual([]);
  });

  it("情绪分档兼容中文冒号，语音参数与种子返回可读校验错误", () => {
    expect(parseEmotionGradingText("开心：哈哈\n生气: 别糊弄我\n未写完的行")).toEqual({
      开心: "哈哈",
      生气: "别糊弄我"
    });
    expect(parseVoiceSeedText("42")).toEqual({ value: 42, error: null });
    expect(parseVoiceSeedText("")).toEqual({ value: null, error: null });
    expect(parseVoiceSeedText("abc").error).toContain("非负整数");
    expect(parseVoiceInferenceOptionsText('{"icl":false}')).toEqual({ value: { icl: false }, error: null });
    expect(parseVoiceInferenceOptionsText("[1,2]").error).toContain("JSON 对象");
    expect(parseVoiceInferenceOptionsText("{broken").error).toContain("JSON 格式有误");
  });

  it("情绪分档严格校验缺少冒号、空白键值和重复档名，防止保存时静默丢失", () => {
    expect(validateEmotionGradingText("开心：太好了: 真的！\n\n生气: 别糊弄我")).toEqual({
      value: {
        开心: "太好了: 真的！",
        生气: "别糊弄我"
      },
      error: null
    });
    expect(validateEmotionGradingText("开心：哈哈\n未写完的行").error).toContain("第 2 行缺少冒号分隔符");
    expect(validateEmotionGradingText("开心：").error).toContain("需同时填写情绪档名称与原话内容");
    expect(validateEmotionGradingText("开心: 第一句\n开心：第二句").error).toContain("「开心」重复出现");
  });

  it("角色卡语义等价对比忽略 JSON 键顺序与可选空值差异", () => {
    const left = createCharacterCardPayload().card!;
    const right = createCharacterCardPayload().card!;
    left.meta.voice_binding.inference_options = { a: 1, b: 2 };
    right.meta.voice_binding.inference_options = { b: 2, a: 1 };
    delete (left.meta.voice_binding as { audio_sha256?: string | null }).audio_sha256;
    right.meta.voice_binding.audio_sha256 = null;

    expect(areCharacterCardsEquivalent(left, right)).toBe(true);

    right.meta.name = "不同名字";
    expect(areCharacterCardsEquivalent(left, right)).toBe(false);
  });
});
