import { Fragment } from "react";

type LinkifiedTextProps = {
  text: string;
};

type TextPart =
  | { kind: "text"; value: string }
  | { kind: "url"; value: string };

const HTTP_URL_PATTERN = /https?:\/\/[^\s<>"'`\[\]，。；！？、（）【】“”‘’《》〈〉「」『』]+/giu;
const TRAILING_PUNCTUATION = /[.,!?;:*~，。！？；：、`”’》〉」』]/u;
const URL_BRACKET_PAIRS = [["(", ")"], ["[", "]"], ["{", "}"]] as const;
const MARKDOWN_INLINE_CLOSERS = ["**", "~~"] as const;

/**
 * 把 Console 公共文本中的 HTTP(S) 地址展示为安全的新窗口链接。
 *
 * Args:
 *   props: 需要识别链接的原始正文。
 *
 * Returns:
 *   保留完整点击目标且缩短视觉文案的行内内容。
 */
export function LinkifiedText({ text }: LinkifiedTextProps): JSX.Element {
  return (
    <>
      {splitText(text).map((part, index) => part.kind === "text" ? (
        <Fragment key={`text-${index}`}>{part.value}</Fragment>
      ) : (
        <a
          className="underline underline-offset-2"
          href={part.value}
          key={`url-${index}`}
          rel="noopener noreferrer"
          target="_blank"
          title={part.value}
        >
          {shortenUrl(part.value)}
        </a>
      ))}
    </>
  );
}

function splitText(text: string): TextPart[] {
  const parts: TextPart[] = [];
  const pattern = new RegExp(HTTP_URL_PATTERN.source, HTTP_URL_PATTERN.flags);
  let cursor = 0;
  let match = pattern.exec(text);

  while (match !== null) {
    const matchIndex = match.index;
    const rawMatch = match[0];
    const url = trimUrlPunctuation(rawMatch);
    if (!url) {
      // 候选段被截空时仅前进 1 个字符继续扫描，防止跳过同一无空格串后方的合法链接。
      pattern.lastIndex = matchIndex + 1;
      match = pattern.exec(text);
      continue;
    }
    if (url.length < rawMatch.length) {
      // 当 Markdown 闭合符或外部右括号提前截断当前 URL 时，回退正则游标以继续识别截断点之后的剩余链接。
      pattern.lastIndex = matchIndex + url.length;
    }
    if (matchIndex > cursor) {
      parts.push({ kind: "text", value: text.slice(cursor, matchIndex) });
    }
    parts.push({ kind: "url", value: url });
    cursor = matchIndex + url.length;
    match = pattern.exec(text);
  }

  if (cursor < text.length) {
    parts.push({ kind: "text", value: text.slice(cursor) });
  }
  return parts;
}

function trimUrlPunctuation(value: string): string {
  // 先在 Markdown 行内闭合符或未配对的外部闭合括号处截断，避免把 `**` 或 `)已更新` 吞入链接。
  let candidate = truncateAtUnmatchedClosingBracket(truncateMarkdownCloser(value));
  let changed = true;
  while (candidate && changed) {
    changed = false;
    while (candidate && TRAILING_PUNCTUATION.test(candidate[candidate.length - 1] ?? "")) {
      candidate = candidate.slice(0, -1);
      changed = true;
    }
    for (const [opening, closing] of URL_BRACKET_PAIRS) {
      if (
        candidate.endsWith(closing) &&
        countCharacter(candidate, closing) > countCharacter(candidate, opening)
      ) {
        candidate = candidate.slice(0, -1);
        changed = true;
        break;
      }
    }
  }
  return /^https?:\/\/$/iu.test(candidate) ? "" : candidate;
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

function truncateAtUnmatchedClosingBracket(value: string): string {
  let openParens = 0;
  let openBraces = 0;
  for (let index = 0; index < value.length; index += 1) {
    const character = value[index];
    if (character === "(") {
      openParens += 1;
    } else if (character === ")") {
      if (openParens === 0) {
        return value.slice(0, index);
      }
      openParens -= 1;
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

function countCharacter(value: string, target: string): number {
  return [...value].filter(character => character === target).length;
}

function shortenUrl(url: string): string {
  if (url.length <= 52) {
    return url;
  }
  return `${url.slice(0, 34)}…${url.slice(-15)}`;
}
