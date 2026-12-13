import { describe, expect, it } from "vitest";
import { calculateResizedAvatarBounds } from "./avatarResizeBounds";

describe("calculateResizedAvatarBounds", () => {
  it("右下角缩放时，会按人物档案比例同步增大宽高", () => {
    expect(
      calculateResizedAvatarBounds({
        direction: "se",
        startBounds: {
          x: 100,
          y: 120,
          width: 420,
          height: 520
        },
        startPoint: {
          screenX: 300,
          screenY: 400
        },
        currentPoint: {
          screenX: 360,
          screenY: 470
        },
        minWidth: 360,
        minHeight: 420,
        aspectRatio: 420 / 520
      })
    ).toEqual({
      x: 100,
      y: 120,
      width: 480,
      height: 594
    });
  });

  it("东侧单边缩放也会按人物档案比例同步改变高度", () => {
    expect(
      calculateResizedAvatarBounds({
        direction: "e",
        startBounds: {
          x: 100,
          y: 120,
          width: 420,
          height: 520
        },
        startPoint: {
          screenX: 300,
          screenY: 400
        },
        currentPoint: {
          screenX: 450,
          screenY: 400
        },
        minWidth: 360,
        minHeight: 420,
        aspectRatio: 420 / 520
      })
    ).toEqual({
      x: 100,
      y: 120,
      width: 570,
      height: 706
    });
  });

  it("南侧单边缩放也会按人物档案比例同步改变宽度", () => {
    expect(
      calculateResizedAvatarBounds({
        direction: "s",
        startBounds: {
          x: 100,
          y: 120,
          width: 420,
          height: 520
        },
        startPoint: {
          screenX: 300,
          screenY: 400
        },
        currentPoint: {
          screenX: 300,
          screenY: 620
        },
        minWidth: 360,
        minHeight: 420,
        aspectRatio: 420 / 520
      })
    ).toEqual({
      x: 100,
      y: 120,
      width: 598,
      height: 740
    });
  });

  it("左上角缩小时命中等比最小尺寸后，会同步修正 x 与 y", () => {
    expect(
      calculateResizedAvatarBounds({
        direction: "nw",
        startBounds: {
          x: 100,
          y: 120,
          width: 420,
          height: 520
        },
        startPoint: {
          screenX: 500,
          screenY: 600
        },
        currentPoint: {
          screenX: 700,
          screenY: 900
        },
        minWidth: 360,
        minHeight: 420,
        aspectRatio: 420 / 520
      })
    ).toEqual({
      width: 360,
      height: 446,
      x: 160,
      y: 194
    });
  });

  it("东/西/南/北四条单边向内拖动都能正常等比缩小，不会卡死无法变小", () => {
    const base = {
      startBounds: { x: 200, y: 120, width: 640, height: 760 },
      startPoint: { screenX: 500, screenY: 500 },
      minWidth: 360,
      minHeight: 420,
      aspectRatio: 640 / 760
    };

    const eastShrunk = calculateResizedAvatarBounds({
      ...base,
      direction: "e",
      currentPoint: { screenX: 400, screenY: 500 }
    });
    expect(eastShrunk.width).toBe(540);
    expect(eastShrunk.height).toBeLessThan(760);

    const westShrunk = calculateResizedAvatarBounds({
      ...base,
      direction: "w",
      currentPoint: { screenX: 600, screenY: 500 }
    });
    expect(westShrunk.width).toBe(540);
    expect(westShrunk.x).toBe(300);

    const southShrunk = calculateResizedAvatarBounds({
      ...base,
      direction: "s",
      currentPoint: { screenX: 500, screenY: 400 }
    });
    expect(southShrunk.height).toBe(660);
    expect(southShrunk.width).toBeLessThan(640);

    const northShrunk = calculateResizedAvatarBounds({
      ...base,
      direction: "n",
      currentPoint: { screenX: 500, screenY: 600 }
    });
    expect(northShrunk.height).toBe(660);
    expect(northShrunk.y).toBe(220);
  });

  it("放大超出显示器上限时会被 maxWidth / maxHeight 等比夹紧", () => {
    const capped = calculateResizedAvatarBounds({
      direction: "se",
      startBounds: { x: 100, y: 100, width: 420, height: 520 },
      startPoint: { screenX: 300, screenY: 300 },
      currentPoint: { screenX: 2500, screenY: 2500 },
      minWidth: 360,
      minHeight: 420,
      maxWidth: 800,
      maxHeight: 900,
      aspectRatio: 420 / 520
    });

    expect(capped.width).toBeLessThanOrEqual(800);
    expect(capped.height).toBeLessThanOrEqual(900);
  });

  it("四角缩放在一轴放大一轴缩小的异号象限跨过对角线时保持平滑连续，不发生突变弹跳", () => {
    const startBounds = { x: 200, y: 200, width: 400, height: 400 };
    const startPoint = { screenX: 200, screenY: 200 };
    // 左上角 nw：deltaX = +60（宽缩小 15%），deltaY 从 -59 到 -61（高放大从 14.75% 跨过 15% 到 15.25%）。
    const beforeCross = calculateResizedAvatarBounds({
      direction: "nw",
      startBounds,
      startPoint,
      currentPoint: { screenX: 260, screenY: 141 },
      minWidth: 240,
      minHeight: 240,
      aspectRatio: 1
    });
    const afterCross = calculateResizedAvatarBounds({
      direction: "nw",
      startBounds,
      startPoint,
      currentPoint: { screenX: 260, screenY: 139 },
      minWidth: 240,
      minHeight: 240,
      aspectRatio: 1
    });

    expect(Math.abs(afterCross.width - beforeCross.width)).toBeLessThanOrEqual(4);
    expect(Math.abs(afterCross.x - beforeCross.x)).toBeLessThanOrEqual(4);
  });
});
