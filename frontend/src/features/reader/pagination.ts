/**
 * Deterministic client-side pagination for desktop Book Mode.
 *
 * Pages are derived strictly in the frontend from canonical paragraphs and
 * viewport-measured page metrics; page coordinates are never persisted.
 * When a paragraph exceeds the remaining vertical budget of a page, it flows
 * onto the next page at a word or line-break boundary using exact half-open
 * UTF-16 offsets `[startOffset, endOffset)` so browser text selections always
 * map 1:1 back to canonical paragraph offsets in PostgreSQL.
 */

import type { Paragraph } from "../../lib/api/books.ts";
import { classifyParagraph } from "./paragraphFormat.ts";

export interface PageFragment {
  readonly paragraph: Paragraph;
  readonly startOffset: number;
  readonly endOffset: number;
}

export interface ReaderPage {
  readonly pageNumber: number;
  readonly fragments: readonly PageFragment[];
}

export interface BookSpreadPages {
  readonly spreadIndex: number;
  readonly left: ReaderPage;
  readonly right: ReaderPage | null;
}

export interface PaginationOptions {
  readonly maxLinesPerPage?: number;
  readonly charsPerLine?: number;
  readonly firstPageReservedLines?: number;
}

const DEFAULT_MAX_LINES_PER_PAGE = 16;
const DEFAULT_CHARS_PER_LINE = 48;
const DEFAULT_FIRST_PAGE_RESERVED_LINES = 4;
const MIN_ORPHAN_LINES = 2;
const MIN_WIDOW_LINES = 2;

interface Token {
  readonly start: number;
  readonly end: number;
  readonly text: string;
}

function tokenizeLine(text: string, lineStart: number, lineEnd: number): Token[] {
  const tokens: Token[] = [];
  let cursor = lineStart;
  while (cursor < lineEnd) {
    while (cursor < lineEnd && (text[cursor] === " " || text[cursor] === "\t")) {
      cursor += 1;
    }
    if (cursor >= lineEnd) break;
    const wordStart = cursor;
    while (cursor < lineEnd && text[cursor] !== " " && text[cursor] !== "\t") {
      cursor += 1;
    }
    tokens.push({
      start: wordStart,
      end: cursor,
      text: text.slice(wordStart, cursor),
    });
  }
  return tokens;
}

function skipLeadingWhitespace(text: string, offset: number): number {
  let cursor = offset;
  while (cursor < text.length && /\s/.test(text[cursor] ?? "")) {
    cursor += 1;
  }
  return cursor;
}

function paragraphSpacingLines(paragraph: Paragraph, isContinuation: boolean): number {
  const role = classifyParagraph(paragraph);
  if (role === "epigraph") {
    return isContinuation ? 0.6 : 1.5;
  }
  if (role === "verse") {
    return isContinuation ? 0.5 : 0.9;
  }
  if (role === "footnote") {
    return isContinuation ? 0.6 : 1.5;
  }
  return 0.45;
}

/**
 * Simulate word-wrapped visual line count for a text slice.
 */
export function estimateTextLines(text: string, charsPerLine = DEFAULT_CHARS_PER_LINE): number {
  const width = Math.max(16, Math.floor(charsPerLine));
  if (text.length === 0) {
    return 0;
  }

  let totalLines = 0;
  let lineStart = 0;

  while (lineStart <= text.length) {
    const newlineIndex = text.indexOf("\n", lineStart);
    const lineEnd = newlineIndex === -1 ? text.length : newlineIndex;
    const tokens = tokenizeLine(text, lineStart, lineEnd);

    if (tokens.length === 0) {
      totalLines += 1;
    } else {
      let currentLen = 0;
      let visualLines = 1;
      for (const token of tokens) {
        const wordLen = token.text.length;
        if (currentLen === 0) {
          if (wordLen > width) {
            visualLines += Math.ceil(wordLen / width) - 1;
            currentLen = wordLen % width || width;
          } else {
            currentLen = wordLen;
          }
        } else if (currentLen + 1 + wordLen <= width) {
          currentLen += 1 + wordLen;
        } else {
          visualLines += 1;
          if (wordLen > width) {
            visualLines += Math.ceil(wordLen / width) - 1;
            currentLen = wordLen % width || width;
          } else {
            currentLen = wordLen;
          }
        }
      }
      totalLines += visualLines;
    }

    if (newlineIndex === -1) break;
    lineStart = newlineIndex + 1;
  }

  return totalLines;
}

/**
 * Find the furthest UTF-16 end offset starting at `startOffset` whose word-wrapped
 * text fits within `maxLines` lines, breaking cleanly at word or newline boundaries.
 */
function findSliceEndOffset(
  text: string,
  startOffset: number,
  maxLines: number,
  charsPerLine: number,
): number {
  const width = Math.max(16, Math.floor(charsPerLine));
  const lineBudget = Math.max(1, Math.floor(maxLines));

  let linesUsed = 0;
  let lastValidEnd = startOffset;
  let lineStart = startOffset;

  while (lineStart < text.length) {
    const newlineIndex = text.indexOf("\n", lineStart);
    const lineEnd = newlineIndex === -1 ? text.length : newlineIndex;
    const tokens = tokenizeLine(text, lineStart, lineEnd);

    if (tokens.length === 0) {
      if (linesUsed + 1 > lineBudget && lastValidEnd > startOffset) {
        return lastValidEnd;
      }
      linesUsed += 1;
    } else {
      let currentLen = 0;
      let startedLine = false;

      for (const token of tokens) {
        const wordLen = token.text.length;
        let extraLines = 0;
        let nextLen = 0;

        if (!startedLine) {
          extraLines = Math.max(1, Math.ceil(wordLen / width));
          nextLen = wordLen > width ? wordLen % width || width : wordLen;
        } else if (currentLen + 1 + wordLen <= width) {
          extraLines = 0;
          nextLen = currentLen + 1 + wordLen;
        } else {
          extraLines = Math.max(1, Math.ceil(wordLen / width));
          nextLen = wordLen > width ? wordLen % width || width : wordLen;
        }

        if (linesUsed + extraLines > lineBudget) {
          if (lastValidEnd > startOffset) {
            return lastValidEnd;
          }
          // Guarantee forward progress if even the first word exceeds the budget.
          return token.end;
        }

        linesUsed += extraLines;
        currentLen = nextLen;
        startedLine = true;
        lastValidEnd = token.end;
      }
    }

    if (newlineIndex === -1) {
      return text.length;
    }
    lineStart = newlineIndex + 1;
    if (linesUsed >= lineBudget && lastValidEnd > startOffset) {
      return lastValidEnd;
    }
  }

  return lastValidEnd > startOffset ? lastValidEnd : text.length;
}

export function paginateParagraphs(
  paragraphs: readonly Paragraph[],
  options?: PaginationOptions,
): readonly ReaderPage[] {
  if (paragraphs.length === 0) {
    return [];
  }

  const maxLines = Math.max(4, Math.floor(options?.maxLinesPerPage ?? DEFAULT_MAX_LINES_PER_PAGE));
  const charsPerLine = Math.max(18, Math.floor(options?.charsPerLine ?? DEFAULT_CHARS_PER_LINE));
  const firstPageReserved = Math.max(
    0,
    Math.min(maxLines - 2, options?.firstPageReservedLines ?? DEFAULT_FIRST_PAGE_RESERVED_LINES),
  );

  const pages: ReaderPage[] = [];
  let currentFragments: PageFragment[] = [];
  let linesUsed = firstPageReserved;

  function flushPage(): void {
    if (currentFragments.length === 0) {
      return;
    }
    pages.push({
      pageNumber: pages.length + 1,
      fragments: currentFragments,
    });
    currentFragments = [];
    linesUsed = 0;
  }

  for (const paragraph of paragraphs) {
    let cursor = 0;
    const text = paragraph.text;

    while (cursor < text.length) {
      const isContinuation = cursor > 0;
      const spacing = paragraphSpacingLines(paragraph, isContinuation);
      const remainingSlice = text.slice(cursor);
      const fullLinesNeeded = estimateTextLines(remainingSlice, charsPerLine);
      const remainingBudget = maxLines - linesUsed;

      // Entire remaining slice fits on the current page.
      if (fullLinesNeeded <= remainingBudget) {
        currentFragments.push({
          paragraph,
          startOffset: cursor,
          endOffset: text.length,
        });
        linesUsed += fullLinesNeeded + spacing;
        break;
      }

      // Keep short verse stanzas and epigraphs unbroken when they fit on one page,
      // and avoid leaving fewer than MIN_ORPHAN_LINES at the bottom of a page.
      // Prose paragraphs otherwise flow naturally across pages so pages stay full.
      const role = classifyParagraph(paragraph);
      const keepWholeOnFreshPage =
        (role === "verse" || role === "epigraph") && fullLinesNeeded <= maxLines;
      if (
        currentFragments.length > 0 &&
        (remainingBudget < MIN_ORPHAN_LINES || keepWholeOnFreshPage)
      ) {
        flushPage();
        continue;
      }

      // Split the paragraph cleanly on a word/newline boundary within the page budget.
      const sliceBudget = Math.max(1, Math.floor(remainingBudget));
      const endOffset = findSliceEndOffset(text, cursor, sliceBudget, charsPerLine);
      let safeEnd = endOffset > cursor ? endOffset : text.length;

      // Widow control for prose: avoid carrying a lone 1-line remainder onto the
      // next page when pulling one line back keeps the current page well-filled.
      if (role === "prose" && sliceBudget >= MIN_ORPHAN_LINES + 2) {
        const tentativeNext = skipLeadingWhitespace(text, safeEnd);
        if (tentativeNext < text.length) {
          const remainderLines = estimateTextLines(text.slice(tentativeNext), charsPerLine);
          if (remainderLines < MIN_WIDOW_LINES) {
            const pulledEnd = findSliceEndOffset(text, cursor, sliceBudget - 1, charsPerLine);
            if (pulledEnd > cursor && pulledEnd < safeEnd) {
              safeEnd = pulledEnd;
            }
          }
        }
      }

      currentFragments.push({
        paragraph,
        startOffset: cursor,
        endOffset: safeEnd,
      });

      const nextCursor = skipLeadingWhitespace(text, safeEnd);
      if (nextCursor < text.length) {
        flushPage();
      } else {
        linesUsed += estimateTextLines(text.slice(cursor, safeEnd), charsPerLine) + spacing;
      }
      cursor = nextCursor;
    }
  }

  flushPage();
  return pages;
}

export function groupPagesIntoSpreads(
  pages: readonly ReaderPage[],
): readonly BookSpreadPages[] {
  const spreads: BookSpreadPages[] = [];

  for (let idx = 0; idx < pages.length; idx += 2) {
    const left = pages[idx];
    if (left === undefined) continue;
    const right = pages[idx + 1] ?? null;
    spreads.push({
      spreadIndex: spreads.length,
      left,
      right,
    });
  }

  return spreads;
}

export interface ReadingAnchor {
  readonly paragraphId: string;
  readonly offset: number;
}

export function findSpreadIndexForParagraph(
  spreads: readonly BookSpreadPages[],
  paragraphId: string,
  offset = 0,
): number {
  let firstMatch = -1;

  for (const spread of spreads) {
    const allFragments = spread.right
      ? [...spread.left.fragments, ...spread.right.fragments]
      : spread.left.fragments;

    for (const frag of allFragments) {
      if (frag.paragraph.id !== paragraphId) continue;
      if (firstMatch === -1) {
        firstMatch = spread.spreadIndex;
      }
      if (frag.startOffset <= offset && offset < frag.endOffset) {
        return spread.spreadIndex;
      }
    }
  }

  return firstMatch === -1 ? 0 : firstMatch;
}

export function getAnchorForSpread(spread: BookSpreadPages | undefined): ReadingAnchor | null {
  const first = spread?.left.fragments[0];
  if (!first) {
    return null;
  }
  return {
    paragraphId: first.paragraph.id,
    offset: first.startOffset,
  };
}

export function getAnchorParagraphId(spread: BookSpreadPages | undefined): string | null {
  return spread?.left.fragments[0]?.paragraph.id ?? null;
}
