import * as React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PasswordInput } from "./PasswordInput";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("PasswordInput", () => {
  it("支持 -webkit-text-security: disc 时渲染 type=text 配合遮罩类与防自动填充属性，并支持显隐切换", () => {
    vi.stubGlobal("CSS", {
      supports: vi.fn((property: string, value?: string) => property === "-webkit-text-security" && value === "disc")
    });
    const inputRef = React.createRef<HTMLInputElement>();
    const handleChange = vi.fn();

    render(
      <PasswordInput
        aria-label="测试 API Key"
        hideLabel="隐藏测试密钥"
        onChange={handleChange}
        placeholder="已配置；留空保持不变"
        ref={inputRef}
        showLabel="显示测试密钥"
        value="sk-test-123"
      />
    );

    const input = screen.getByLabelText("测试 API Key") as HTMLInputElement;
    expect(inputRef.current).toBe(input);
    expect(input.type).toBe("text");
    expect(input.classList.contains("secret-input-masked")).toBe(true);
    expect(input.getAttribute("data-masked")).toBe("true");
    expect(input.getAttribute("autocomplete")).toBe("off");
    expect(input.getAttribute("autocapitalize")).toBe("off");
    expect(input.getAttribute("autocorrect")).toBe("off");
    expect(input.getAttribute("spellcheck")).toBe("false");
    expect(input.getAttribute("data-1p-ignore")).toBe("true");
    expect(input.getAttribute("data-lpignore")).toBe("true");
    expect(input.getAttribute("data-bwignore")).toBe("true");
    expect(input.getAttribute("data-form-type")).toBe("other");
    expect(input.placeholder).toBe("已配置；留空保持不变");
    expect(input.value).toBe("sk-test-123");

    fireEvent.change(input, { target: { value: "sk-updated-456" } });
    expect(handleChange).toHaveBeenCalledOnce();

    const showButton = screen.getByRole("button", { name: "显示测试密钥" });
    expect(showButton.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(showButton);

    expect(input.type).toBe("text");
    expect(input.classList.contains("secret-input-masked")).toBe(false);
    expect(input.getAttribute("data-masked")).toBe("false");
    const hideButton = screen.getByRole("button", { name: "隐藏测试密钥" });
    expect(hideButton.getAttribute("aria-pressed")).toBe("true");

    fireEvent.click(hideButton);
    expect(input.classList.contains("secret-input-masked")).toBe(true);
    expect(input.getAttribute("data-masked")).toBe("true");
  });

  it("不支持 -webkit-text-security: disc 时回退 type=password 与 autoComplete=new-password", () => {
    vi.stubGlobal("CSS", {
      supports: vi.fn(() => false)
    });

    render(<PasswordInput aria-label="回退密钥框" defaultValue="secret" />);

    const input = screen.getByLabelText("回退密钥框") as HTMLInputElement;
    expect(input.type).toBe("password");
    expect(input.classList.contains("secret-input-masked")).toBe(false);
    expect(input.getAttribute("data-masked")).toBe("true");
    expect(input.getAttribute("autocomplete")).toBe("new-password");
    expect(input.getAttribute("data-1p-ignore")).toBe("true");
    expect(input.getAttribute("data-lpignore")).toBe("true");
    expect(input.getAttribute("data-bwignore")).toBe("true");
    expect(input.getAttribute("data-form-type")).toBe("other");

    fireEvent.click(screen.getByRole("button", { name: "显示密钥" }));
    expect(input.type).toBe("text");
    expect(input.getAttribute("data-masked")).toBe("false");
  });
});
