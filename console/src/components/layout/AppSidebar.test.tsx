import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { AppSidebar } from "./AppSidebar";

describe("AppSidebar brand", () => {
  it("显示 NearMate 图标和正式产品名，不再显示历史占位品牌", () => {
    const { container } = render(
      <AppSidebar activeSectionId="settings" onSelectSection={vi.fn()} />
    );

    expect(container.textContent).toContain("NearMate");
    expect(container.textContent).not.toContain("VC");
    expect(container.textContent).not.toContain("虚拟伴侣");
    expect(container.querySelector('img[src*="icon"]')).not.toBeNull();
    const manualLink = container.querySelector<HTMLAnchorElement>('a[href="https://roverscode.github.io/NearMate/guide/index.html"]');
    expect(manualLink?.textContent).toContain("使用手册");
    expect(manualLink?.target).toBe("_blank");
  });

  it("语音未就绪锁定导航时外层触发器支持键盘聚焦且不叠加原生 title 属性", () => {
    render(
      <TooltipProvider>
        <AppSidebar activeSectionId="streamvox" onSelectSection={vi.fn()} restrictToStreamVox />
      </TooltipProvider>
    );

    const disabledSettingsButton = screen.getByRole("button", { name: "设置" }) as HTMLButtonElement;
    expect(disabledSettingsButton.disabled).toBe(true);
    const triggerWrapper = disabledSettingsButton.parentElement as HTMLElement;
    expect(triggerWrapper.getAttribute("tabindex")).toBe("0");
    expect(triggerWrapper.getAttribute("title")).toBeNull();
  });
});
