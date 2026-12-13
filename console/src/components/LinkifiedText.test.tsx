import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LinkifiedText } from "./LinkifiedText";

describe("Console LinkifiedText", () => {
  it("正确拆分 Markdown 链接与紧跟中文的闭合括号，不把外部括号或后续正文吞入 href", () => {
    const { container } = render(
      <div>
        <LinkifiedText text="详见[官网](https://example.com)已更新，另见(https://docs.example.com/guide.)及【https://mirror.example.com】" />
      </div>
    );

    const links = screen.getAllByRole("link") as HTMLAnchorElement[];
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "https://example.com",
      "https://docs.example.com/guide",
      "https://mirror.example.com"
    ]);
    expect(container.textContent).toBe(
      "详见[官网](https://example.com)已更新，另见(https://docs.example.com/guide.)及【https://mirror.example.com】"
    );
  });

  it("同一无空格串中截断 Markdown 加粗/删除线闭合符后继续识别后续全部链接", () => {
    const { container } = render(
      <div>
        <LinkifiedText text="请访问**https://a.example.com**或~~https://b.example.com~~查看详情" />
      </div>
    );

    const links = screen.getAllByRole("link") as HTMLAnchorElement[];
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "https://a.example.com",
      "https://b.example.com"
    ]);
    expect(container.textContent).toBe(
      "请访问**https://a.example.com**或~~https://b.example.com~~查看详情"
    );
  });

  it("保留 URL 路径内部合法配对的括号，同时截断外层未配对右括号与尾标点", () => {
    const { container } = render(
      <div>
        <LinkifiedText text="(参考 https://en.wikipedia.org/wiki/Rust_(programming_language).)" />
      </div>
    );

    const link = screen.getByRole("link") as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe(
      "https://en.wikipedia.org/wiki/Rust_(programming_language)"
    );
    expect(link.getAttribute("title")).toBe(
      "https://en.wikipedia.org/wiki/Rust_(programming_language)"
    );
    expect(container.textContent).toBe(
      "(参考 https://en.wikipedia.org/wiki/Rust…mming_language).)"
    );
  });
});
