import { describe, expect, it } from "vitest";

import {
  isAvatarActivationPoint,
  isAvatarInteractionPoint,
  resolveAvatarActivationRect,
  resolveAvatarActionRailRect,
  resolveAvatarInteractionHotspotRect,
  resolveAvatarResizeFrameRect
} from "./avatarInteractionGeometry";

describe("avatarInteractionGeometry", () => {
  const petBounds = { x: 180, y: 120, width: 220, height: 500 };

  it("动作栏矩形锚定人物右侧，而不是透明窗口右上角", () => {
    expect(
      resolveAvatarActionRailRect({
        petBounds,
        viewportWidth: 920,
        viewportHeight: 760
      })
    ).toEqual({
      x: 412,
      y: 128,
      width: 44,
      height: 164
    });
  });

  it("主交互热区按人物边界比例落在头部和上半身中心", () => {
    expect(resolveAvatarInteractionHotspotRect(petBounds)).toEqual({
      x: 250,
      y: 210,
      width: 79,
      height: 170
    });
    expect(resolveAvatarInteractionHotspotRect(null)).toBeNull();
  });

  it("第四个动作按钮扩展命中区，切回普通模型后恢复三按钮高度", () => {
    const commonInput = { petBounds, viewportWidth: 920, viewportHeight: 760 };
    const reactionRail = resolveAvatarActionRailRect({
      ...commonInput,
      hasReactionButton: true
    });
    const normalRail = resolveAvatarActionRailRect({
      ...commonInput,
      hasReactionButton: false
    });
    const fourthButtonPoint = { x: reactionRail.x + 22, y: reactionRail.y + 180 };

    expect(reactionRail.height).toBe(194);
    expect(normalRail.height).toBe(164);
    expect(isAvatarInteractionPoint({
      point: fourthButtonPoint,
      petBounds: null,
      buttonRect: reactionRail,
      resizeFrameRect: null
    })).toBe(true);
    expect(isAvatarInteractionPoint({
      point: fourthButtonPoint,
      petBounds: null,
      buttonRect: normalRail,
      resizeFrameRect: null
    })).toBe(false);
  });

  it("第五个表情按钮继续扩展命中区", () => {
    const expressionRail = resolveAvatarActionRailRect({
      petBounds,
      viewportWidth: 920,
      viewportHeight: 760,
      hasReactionButton: true,
      hasExpressionButton: true
    });
    expect(expressionRail.height).toBe(242);
    expect(isAvatarInteractionPoint({
      point: { x: expressionRail.x + 22, y: expressionRail.y + 228 },
      petBounds: null,
      buttonRect: expressionRail,
      resizeFrameRect: null
    })).toBe(true);
  });

  it("核心激活矩形复用主交互热区", () => {
    expect(resolveAvatarActivationRect(petBounds)).toEqual({
      x: 250,
      y: 210,
      width: 79,
      height: 170
    });
    expect(resolveAvatarActivationRect(null)).toBeNull();
  });

  it("人物外接边界内但小热区外不会触发首次激活，小热区内才会触发", () => {
    expect(
      isAvatarActivationPoint({
        point: { x: 220, y: 320 },
        petBounds
      })
    ).toBe(false);
    expect(
      isAvatarActivationPoint({
        point: { x: 260, y: 520 },
        petBounds
      })
    ).toBe(false);
    expect(
      isAvatarActivationPoint({
        point: { x: 280, y: 260 },
        petBounds
      })
    ).toBe(true);
  });

  it("小热区、按钮和通行走廊都算作可交互区域", () => {
    const buttonRect = resolveAvatarActionRailRect({
      petBounds,
      viewportWidth: 920,
      viewportHeight: 760
    });
    const resizeFrameRect = resolveAvatarResizeFrameRect(petBounds);

    expect(
      isAvatarInteractionPoint({
        point: { x: 280, y: 260 },
        petBounds,
        buttonRect,
        resizeFrameRect
      })
    ).toBe(true);
    expect(
      isAvatarInteractionPoint({
        point: { x: 420, y: 140 },
        petBounds,
        buttonRect,
        resizeFrameRect
      })
    ).toBe(true);
    expect(
      isAvatarInteractionPoint({
        point: { x: 405, y: 150 },
        petBounds,
        buttonRect,
        resizeFrameRect
      })
    ).toBe(true);
  });

  it("缩放框只在边缘和四角保持交互，中间透明区域不保持交互", () => {
    const resizeFrameRect = resolveAvatarResizeFrameRect(petBounds);

    expect(
      isAvatarInteractionPoint({
        point: { x: 172, y: 320 },
        petBounds: null,
        buttonRect: null,
        resizeFrameRect
      })
    ).toBe(true);
    expect(
      isAvatarInteractionPoint({
        point: { x: 190, y: 320 },
        petBounds: null,
        buttonRect: null,
        resizeFrameRect
      })
    ).toBe(false);
  });

  it("远离人物的透明窗口空白不会进入交互态", () => {
    const buttonRect = resolveAvatarActionRailRect({
      petBounds,
      viewportWidth: 920,
      viewportHeight: 760
    });
    const resizeFrameRect = resolveAvatarResizeFrameRect(petBounds);

    expect(
      isAvatarInteractionPoint({
        point: { x: 760, y: 150 },
        petBounds,
        buttonRect,
        resizeFrameRect
      })
    ).toBe(false);
    expect(
      isAvatarInteractionPoint({
        point: { x: 80, y: 520 },
        petBounds,
        buttonRect,
        resizeFrameRect
      })
    ).toBe(false);
  });

  it("缩放框只包围人物边界并留出可见提示空间", () => {
    expect(resolveAvatarResizeFrameRect(petBounds)).toEqual({
      x: 168,
      y: 108,
      width: 244,
      height: 524
    });
    expect(resolveAvatarResizeFrameRect(null)).toBeNull();
  });

  it("窗口居中在屏幕内时上报完整 visibleArea 不会把动作栏误翻到左侧；仅在右缘被屏幕裁切时才翻左，且从身体滑向左侧或右侧动作栏全程无穿透死区", () => {
    const chibiPetBounds = { x: 80, y: 60, width: 350, height: 380 };
    const chibiHotspot = { xRatio: 0.16, yRatio: 0.24, widthRatio: 0.48, heightRatio: 0.46 };

    // 居中未裁切窗口（visibleRight === viewportWidth = 480）：动作栏稳定留在右侧，不因 visibleArea 非空而跳左。
    const centeredRail = resolveAvatarActionRailRect({
      petBounds: chibiPetBounds,
      viewportWidth: 480,
      viewportHeight: 480,
      visibleArea: { visibleLeft: 0, visibleTop: 0, visibleRight: 480, visibleBottom: 480 },
      hasReactionButton: true,
      hasExpressionButton: true
    });
    expect(centeredRail.x).toBe(420);

    // 从核心激活热区（x=248..304）一路向右滑向右侧动作栏（x=420）途经肩部外沿（x=350, 390, 415）全程保持交互。
    for (const slideX of [220, 310, 350, 390, 415, 430]) {
      expect(
        isAvatarInteractionPoint({
          point: { x: slideX, y: 200 },
          petBounds: chibiPetBounds,
          interactionHotspot: chibiHotspot,
          buttonRect: centeredRail,
          resizeFrameRect: null
        })
      ).toBe(true);
    }

    // 窗口右半侧被显示器边缘裁切（visibleRight = 320 < 480）：自动翻转到左侧可见安全区，且从激活热区向左滑全程无死区。
    const rightClippedRail = resolveAvatarActionRailRect({
      petBounds: { x: 60, y: 60, width: 350, height: 380 },
      viewportWidth: 480,
      viewportHeight: 480,
      visibleArea: { visibleLeft: 0, visibleTop: 0, visibleRight: 320, visibleBottom: 480 },
      hasReactionButton: true,
      hasExpressionButton: true
    });
    expect(rightClippedRail.x).toBe(16);

    for (const slideX of [140, 110, 85, 62, 40]) {
      expect(
        isAvatarInteractionPoint({
          point: { x: slideX, y: 200 },
          petBounds: { x: 60, y: 60, width: 350, height: 380 },
          interactionHotspot: chibiHotspot,
          buttonRect: rightClippedRail,
          resizeFrameRect: null
        })
      ).toBe(true);
    }
  });
});
