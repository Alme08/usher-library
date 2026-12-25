/**
 * Exact DOM-measured pagination for desktop Book Mode.
 *
 * Uses an invisible offscreen sandbox inheriting `.book-page-body` typography
 * and width to binary-search exact UTF-16 word/line split offsets against the
 * real rendered pixel height of each page. This eliminates the 3-5 line bottom
 * gaps and mid-line cutoffs inherent to character-count heuristics while keeping
 * every fragment anchored to canonical `[startOffset, endOffset)` UTF-16 offsets.
 */

import type { Paragraph } from "../../lib/api/books.ts";
import type { PageFragment, ReaderPage } from "./pagination.ts";
import { classifyParagraph } from "./paragraphFormat.ts";
import type { ParagraphVisualRole } from "./paragraphFormat.ts";

export interface DomPaginationOptions {
  readonly containerEl: HTMLElement;
  readonly chapterTitle: string;
  readonly bookAuthor: string;
}

const BOTTOM_SAFETY_PX = 4;

export function skipLeadingWhitespace(text: string, offset: number): number {
  let cursor = offset;
  while (cursor < text.length && /\s/.test(text[cursor] ?? "")) {
    cursor += 1;
  }
  return cursor;
}

/**
 * Collect all valid UTF-16 end offsets after `startOffset` where a paragraph
 * can be cleanly split without breaking inside a word or leaving trailing whitespace.
 */
export function collectBreakOffsets(
  text: string,
  startOffset: number,
  preferNewlines: boolean,
): number[] {
  const offsets: number[] = [];

  if (preferNewlines) {
    let cursor = startOffset;
    while (cursor < text.length) {
      const nl = text.indexOf("\n", cursor);
      if (nl === -1) {
        let end = text.length;
        while (end > cursor && /\s/.test(text[end - 1] ?? "")) {
          end -= 1;
        }
        if (end > startOffset) {
          offsets.push(end);
        }
        break;
      }
      let end = nl;
      while (end > cursor && /\s/.test(text[end - 1] ?? "")) {
        end -= 1;
      }
      if (end > startOffset && offsets[offsets.length - 1] !== end) {
        offsets.push(end);
      }
      cursor = nl + 1;
    }
    if (offsets.length > 1) {
      return offsets;
    }
    offsets.length = 0;
  }

  let cursor = startOffset;
  while (cursor < text.length) {
    while (cursor < text.length && /\s/.test(text[cursor] ?? "")) {
      cursor += 1;
    }
    if (cursor >= text.length) {
      break;
    }
    while (cursor < text.length && !/\s/.test(text[cursor] ?? "")) {
      cursor += 1;
    }
    if (cursor > startOffset) {
      offsets.push(cursor);
    }
  }

  return offsets;
}

function paragraphClassName(role: ParagraphVisualRole, isContinuation: boolean): string {
  const classes = ["reader-paragraph", `reader-paragraph--${role}`];
  if (isContinuation) {
    classes.push("reader-paragraph--continued");
  }
  return classes.join(" ");
}

function createOpeningHeader(chapterTitle: string, bookAuthor: string): HTMLElement {
  const header = document.createElement("header");
  header.className = "chapter-opening";

  const title = document.createElement("div");
  title.className = "chapter-opening-title";
  title.textContent = chapterTitle;

  const author = document.createElement("p");
  author.className = "chapter-opening-author";
  author.textContent = bookAuthor;

  header.append(title, author);
  return header;
}

export function paginateParagraphsInDom(
  paragraphs: readonly Paragraph[],
  options: DomPaginationOptions,
): readonly ReaderPage[] | null {
  if (typeof document === "undefined" || paragraphs.length === 0) {
    return null;
  }

  const { containerEl, chapterTitle, bookAuthor } = options;
  const containerRect = containerEl.getBoundingClientRect();
  const bodyWidth = containerRect.width;
  const bodyHeight = containerRect.height;
  if (bodyWidth < 80 || bodyHeight < 120) {
    return null;
  }

  const maxHeight = Math.max(80, Math.floor(bodyHeight) - BOTTOM_SAFETY_PX);

  const sandbox = document.createElement("div");
  sandbox.className = "book-page-body book-measure-sandbox";
  sandbox.setAttribute("aria-hidden", "true");
  // Use 100% width so the sandbox matches containerEl's exact subpixel CSS box
  // without clientWidth integer rounding that can spill a trailing word onto an extra line.
  sandbox.style.width = "100%";
  containerEl.appendChild(sandbox);

  try {
    // Measure actual rendered single-line prose height inside the live cascade.
    const probeP = document.createElement("p");
    probeP.className = "reader-paragraph reader-paragraph--prose";
    probeP.textContent = "Hg";
    sandbox.appendChild(probeP);
    const probeStyles = window.getComputedStyle(probeP);
    const parsedLineHeight = Number.parseFloat(probeStyles.lineHeight);
    const lineHeight =
      Number.isFinite(parsedLineHeight) && parsedLineHeight > 0
        ? parsedLineHeight
        : probeP.getBoundingClientRect().height || 28;
    sandbox.textContent = "";

    const pages: ReaderPage[] = [];
    let currentFragments: PageFragment[] = [];

    function resetSandboxForPage(isFirstPage: boolean): void {
      sandbox.textContent = "";
      if (isFirstPage) {
        sandbox.appendChild(createOpeningHeader(chapterTitle, bookAuthor));
      }
    }

    function flushPage(): void {
      if (currentFragments.length === 0) {
        return;
      }
      pages.push({
        pageNumber: pages.length + 1,
        fragments: currentFragments,
      });
      currentFragments = [];
      resetSandboxForPage(false);
    }

    function currentSandboxHeight(): number {
      return Math.max(sandbox.scrollHeight, sandbox.getBoundingClientRect().height);
    }

    function fitsAloneOnFreshPage(role: ParagraphVisualRole, textSlice: string): boolean {
      const savedNodes = Array.from(sandbox.childNodes);
      sandbox.textContent = "";
      const testP = document.createElement("p");
      testP.className = paragraphClassName(role, false);
      testP.textContent = textSlice;
      sandbox.appendChild(testP);
      const fits = currentSandboxHeight() <= maxHeight;
      sandbox.textContent = "";
      for (const node of savedNodes) {
        sandbox.appendChild(node);
      }
      return fits;
    }

    resetSandboxForPage(true);

    for (const paragraph of paragraphs) {
      const role = classifyParagraph(paragraph);
      const text = paragraph.text;
      let cursor = 0;

      while (cursor < text.length) {
        const isContinuation = cursor > 0;
        const remainingSlice = text.slice(cursor);
        const heightBefore = currentSandboxHeight();

        const pEl = document.createElement("p");
        pEl.className = paragraphClassName(role, isContinuation);
        pEl.textContent = remainingSlice;
        sandbox.appendChild(pEl);

        // Entire remaining slice fits on the current page.
        if (currentSandboxHeight() <= maxHeight) {
          currentFragments.push({
            paragraph,
            startOffset: cursor,
            endOffset: text.length,
          });
          break;
        }

        // Keep short verse stanzas and epigraphs unbroken when they fit whole on a fresh page.
        if (
          currentFragments.length > 0 &&
          (role === "verse" || role === "epigraph") &&
          fitsAloneOnFreshPage(role, remainingSlice)
        ) {
          pEl.remove();
          flushPage();
          continue;
        }

        // Binary search the furthest word/line boundary whose rendered height fits.
        const breakOffsets = collectBreakOffsets(text, cursor, role === "verse");
        let lo = 0;
        let hi = breakOffsets.length - 1;
        let bestIdx = -1;

        while (lo <= hi) {
          const mid = (lo + hi) >> 1;
          pEl.textContent = text.slice(cursor, breakOffsets[mid]);
          if (currentSandboxHeight() <= maxHeight) {
            bestIdx = mid;
            lo = mid + 1;
          } else {
            hi = mid - 1;
          }
        }

        // Nothing fit on a non-empty page -> start a fresh page.
        if (bestIdx === -1) {
          if (currentFragments.length > 0) {
            pEl.remove();
            flushPage();
            continue;
          }
          // Guarantee forward progress on an empty page even for an oversized single word/line.
          bestIdx = 0;
        }

        let chosenIdx = bestIdx;
        pEl.textContent = text.slice(cursor, breakOffsets[chosenIdx]);
        const addedHeight = pEl.getBoundingClientRect().height;

        // Orphan guard: if fewer than 2 lines of a new paragraph fit at the bottom of a
        // populated page, start the paragraph cleanly on the next page.
        if (
          currentFragments.length > 0 &&
          heightBefore > 0 &&
          addedHeight < lineHeight * 1.75
        ) {
          pEl.remove();
          flushPage();
          continue;
        }

        // Widow guard for prose: if a split would strand only 1 trailing line on the next
        // page and this slice has at least 4 lines, pull back one visual line so the next
        // page begins with at least 2 lines.
        if (role === "prose" && chosenIdx > 0 && addedHeight >= lineHeight * 3.6) {
          const tentativeEnd = breakOffsets[chosenIdx]!;
          const tentativeNext = skipLeadingWhitespace(text, tentativeEnd);
          if (tentativeNext < text.length) {
            const probeWidow = document.createElement("p");
            probeWidow.className = paragraphClassName("prose", true);
            probeWidow.textContent = text.slice(tentativeNext);
            sandbox.appendChild(probeWidow);
            const widowHeight = probeWidow.getBoundingClientRect().height;
            probeWidow.remove();

            if (widowHeight < lineHeight * 1.65) {
              const targetHeight = addedHeight - lineHeight * 0.5;
              let pullIdx = chosenIdx - 1;
              while (pullIdx > 0) {
                pEl.textContent = text.slice(cursor, breakOffsets[pullIdx]);
                if (pEl.getBoundingClientRect().height <= targetHeight) {
                  chosenIdx = pullIdx;
                  break;
                }
                pullIdx -= 1;
              }
            }
          }
        }

        const safeEnd = breakOffsets[chosenIdx] ?? text.length;
        currentFragments.push({
          paragraph,
          startOffset: cursor,
          endOffset: safeEnd,
        });

        const nextCursor = skipLeadingWhitespace(text, safeEnd);
        if (nextCursor < text.length) {
          flushPage();
        }
        cursor = nextCursor;
      }
    }

    flushPage();
    return pages;
  } finally {
    sandbox.remove();
  }
}
