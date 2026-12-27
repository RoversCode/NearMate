import { Fragment } from "react";

type LinkifiedTextProps = {
  text: string;
  highlight?: string;
};

type TextPart =
  | { kind: "text"; value: string }
  | { kind: "url"; value: string };

const HTTP_URL_PATTERN = /https?:\/\/[^\s<>"'`\[\]，。；！？、（）【】“”‘’《》〈〉「」『』]+/giu;
const TRAILING_PUNCTUATION = /[.,!?;:*~，。！？；：、`”’》〉」』]/u;
const URL_BRACKET_PAIRS = [["(", ")"], ["[", "]"], ["{", "}"]] as const;
const MARKDOWN_INLINE_CLOSERS = ["**", "~~"] as const;

/** 查找按字面量匹配，保留原始文字与链接边界，不解释用户输入的正则或 HTML。 */
function markText(value: string, query: string) {
  const lower = value.toLowerCase();
  let offset = 0;
  const parts = [];
  for (let i = lower.indexOf(query); i !== -1; i = lower.indexOf(query, offset)) {
    parts.push(value.slice(offset, i), <mark key={i}>{value.slice(i, i + query.length)}</mark>);
    offset = i + query.length;
  }
  return offset ? [...parts, value.slice(offset)] : value;
}

/**
 * 在 Desktop 文本中保留完整 URL 目标，同时用紧凑文案展示并经受控 IPC 打开。
 *
 * Args:
 *   props: 需要识别 HTTP(S) 链接的原始文本。
 *
 * Returns:
 *   普通文本与可点击链接交错组成的行内内容。
 */
export function LinkifiedText({ text, highlight }: LinkifiedTextProps): JSX.Element {
  return (
    <>
      {splitLinkifiedText(text).map((part, index) => {
        if (part.kind === "text") {
          return <Fragment key={`text-${index}`}>{highlight ? markText(part.value, highlight) : part.value}</Fragment>;
        }
        return (
          <button
            className="linkified-text-url"
            key={`url-${index}`}
            role="link"
            type="button"
            title={part.value}
            onClick={() => {
              void window.companionChat?.openExternalUrl?.(part.value).catch(error => {
                window.companionChat?.reportDiagnostic(
                  "warn",
                  "chat.external_url_open_failed",
                  error
                );
              });
            }}
          >
            {highlight && part.value.toLowerCase().includes(highlight)
              ? <mark>{shortenUrl(part.value)}</mark>
              : shortenUrl(part.value)}
          </button>
        );
      })}
    </>
  );
}

/**
 * 把正文拆成不会丢失原字符的普通文本和 HTTP(S) URL 片段。
 *
 * Args:
 *   text: 原始展示正文。
 *
 * Returns:
 *   按原顺序排列的文本片段。
 */
function splitLinkifiedText(text: string): TextPart[] {
  const parts: TextPart[] = [];
  const pattern = new RegExp(HTTP_URL_PATTERN.source, HTTP_URL_PATTERN.flags);
  let cursor = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    const matchIndex = match.index;
    const rawMatch = match[0];
    const url = trimUrlPunctuation(rawMatch);
    if (!url) {
      // 当前仅匹配到裸协议头（如 https://...），跳过协议头继续扫描后续真实链接，避免漏掉同串后续 URL 或死循环。
      const protocolLength = rawMatch.toLowerCase().startsWith("https://") ? 8 : 7;
      pattern.lastIndex = matchIndex + Math.min(rawMatch.length, protocolLength);
      continue;
    }
    if (matchIndex > cursor) {
      parts.push({ kind: "text", value: text.slice(cursor, matchIndex) });
    }
    parts.push({ kind: "url", value: url });
    cursor = matchIndex + url.length;
    // 若候选串被 `**` / 未配对 `)` 提前截断，把正则游标回退到截断点，确保同一无空格串内的第二个 URL 仍能被识别。
    if (url.length < rawMatch.length) {
      pattern.lastIndex = cursor;
    }
  }
  if (cursor < text.length) {
    parts.push({ kind: "text", value: text.slice(cursor) });
  }
  return parts;
}

function trimUrlPunctuation(value: string): string {
  // 先截断紧贴 URL 的 Markdown 加粗/删除线闭合符，再在首个未配对闭合括号处截断（如 `[官网](https://example.com)已更新`）。
  let candidate = truncateAtUnmatchedClosingBracket(truncateMarkdownCloser(value));
  let changed = true;
  while (candidate && changed) {
    changed = false;
    // 尾标点与不平衡闭合括号交替收敛，确保 `(详见 https://example.com/docs.)` 能同时剥离 `)` 与 `.`。
    while (candidate && TRAILING_PUNCTUATION.test(candidate[candidate.length - 1] ?? "")) {
      candidate = candidate.slice(0, -1);
      changed = true;
    }
    for (const [opening, closing] of URL_BRACKET_PAIRS) {
      const trimmed = trimUnbalancedClosingBracket(candidate, opening, closing);
      if (trimmed !== candidate) {
        candidate = trimmed;
        changed = true;
        break;
      }
    }
  }
  return /^https?:\/\/$/iu.test(candidate) ? "" : candidate;
}

function truncateAtUnmatchedClosingBracket(value: string): string {
  let openParentheses = 0;
  let openBraces = 0;
  for (let index = 0; index < value.length; index += 1) {
    const character = value[index];
    if (character === "(") {
      openParentheses += 1;
    } else if (character === ")") {
      if (openParentheses === 0) {
        return value.slice(0, index);
      }
      openParentheses -= 1;
    } else if (character === "{") {
      openBraces += 1;
    } else if (character === "}") {
      if (openBraces === 0) {
        return value.slice(0, index);
      }
      openBraces -= 1;
    }
  }
  return value;
}

function truncateMarkdownCloser(value: string): string {
  let cutIndex = value.length;
  for (const closer of MARKDOWN_INLINE_CLOSERS) {
    const foundIndex = value.indexOf(closer);
    if (foundIndex > 0 && foundIndex < cutIndex) {
      cutIndex = foundIndex;
    }
  }
  return value.slice(0, cutIndex);
}

function trimUnbalancedClosingBracket(value: string, opening: string, closing: string): string {
  let candidate = value;
  while (
    candidate.endsWith(closing) &&
    countCharacter(candidate, closing) > countCharacter(candidate, opening)
  ) {
    candidate = candidate.slice(0, -1);
  }
  return candidate;
}

function countCharacter(value: string, target: string): number {
  return [...value].filter(character => character === target).length;
}

function shortenUrl(url: string): string {
  const maxLength = 52;
  if (url.length <= maxLength) {
    return url;
  }
  return `${url.slice(0, 34)}…${url.slice(-15)}`;
}
