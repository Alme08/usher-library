/**
 * Maps browser text selections inside canonical ``[data-paragraph-id]`` nodes
 * back to exact half-open UTF-16 offsets ``[startOffset, endOffset)``.
 *
 * Works cleanly even when the paragraph is split into multiple ``<mark>``
 * spans because ``ParagraphBlock`` keeps DOM text content 1:1 with the
 * canonical paragraph slice.
 */

export interface SelectionRect {
  readonly top: number;
  readonly left: number;
  readonly width: number;
  readonly height: number;
}

export type ParagraphSelectionResult =
  | { readonly kind: "none" }
  | { readonly kind: "multi_paragraph"; readonly rect: SelectionRect }
  | {
      readonly kind: "valid";
      readonly paragraphId: string;
      readonly startOffset: number;
      readonly endOffset: number;
      readonly selectedText: string;
      readonly rect: SelectionRect;
    };

/**
 * Trim leading/trailing whitespace from a half-open UTF-16 selection inside a
 * slice while keeping offsets strictly aligned to canonical paragraph indexes.
 */
export function normalizeSliceSelection(
  sliceText: string,
  sliceStartOffset: number,
  localStart: number,
  localEnd: number,
): { readonly startOffset: number; readonly endOffset: number; readonly selectedText: string } | null {
  const clampedStart = Math.max(0, Math.min(localStart, sliceText.length));
  const clampedEnd = Math.max(0, Math.min(localEnd, sliceText.length));
  let start = Math.min(clampedStart, clampedEnd);
  let end = Math.max(clampedStart, clampedEnd);

  while (start < end && /\s/.test(sliceText[start] ?? "")) {
    start += 1;
  }
  while (end > start && /\s/.test(sliceText[end - 1] ?? "")) {
    end -= 1;
  }

  if (end <= start) {
    return null;
  }

  return {
    startOffset: sliceStartOffset + start,
    endOffset: sliceStartOffset + end,
    selectedText: sliceText.slice(start, end),
  };
}

function findParagraphElement(node: Node | null): HTMLElement | null {
  let current: Node | null = node;
  while (current) {
    if (current instanceof HTMLElement && current.dataset.paragraphId) {
      return current;
    }
    current = current.parentNode;
  }
  return null;
}

function computeLocalUtf16Offset(root: HTMLElement, targetNode: Node, targetOffset: number): number | null {
  if (targetNode === root) {
    let total = 0;
    const limit = Math.min(targetOffset, root.childNodes.length);
    for (let i = 0; i < limit; i += 1) {
      total += root.childNodes[i]?.textContent?.length ?? 0;
    }
    return total;
  }

  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let total = 0;
  let current = walker.nextNode();
  while (current) {
    if (current === targetNode) {
      return total + targetOffset;
    }
    total += (current.textContent ?? "").length;
    current = walker.nextNode();
  }

  // Handle element containers inside the paragraph (e.g. a <mark> element boundary).
  if (targetNode instanceof HTMLElement && root.contains(targetNode)) {
    let offset = 0;
    const range = document.createRange();
    range.setStart(root, 0);
    range.setEnd(targetNode, targetOffset);
    offset = range.toString().length;
    return offset;
  }

  return null;
}

/**
 * Inspect the live browser ``Selection`` inside the reader and resolve canonical
 * single-paragraph UTF-16 offsets or detect multi-paragraph drags cleanly.
 */
export function inspectParagraphSelection(selection: Selection | null): ParagraphSelectionResult {
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
    return { kind: "none" };
  }

  const range = selection.getRangeAt(0);
  const startEl = findParagraphElement(range.startContainer);
  const endEl = findParagraphElement(range.endContainer);

  if (!startEl && !endEl) {
    return { kind: "none" };
  }

  const domRect = range.getBoundingClientRect();
  if (domRect.width === 0 && domRect.height === 0) {
    return { kind: "none" };
  }
  const rect: SelectionRect = {
    top: domRect.top,
    left: domRect.left,
    width: domRect.width,
    height: domRect.height,
  };

  if (!startEl || !endEl || startEl !== endEl) {
    return { kind: "multi_paragraph", rect };
  }

  const paragraphId = startEl.dataset.paragraphId;
  if (!paragraphId) {
    return { kind: "none" };
  }

  const sliceStartOffset = Number.parseInt(startEl.dataset.startOffset ?? "0", 10);
  const sliceText = startEl.textContent ?? "";
  const localStart = computeLocalUtf16Offset(startEl, range.startContainer, range.startOffset);
  const localEnd = computeLocalUtf16Offset(startEl, range.endContainer, range.endOffset);

  if (localStart === null || localEnd === null) {
    return { kind: "none" };
  }

  const normalized = normalizeSliceSelection(sliceText, sliceStartOffset, localStart, localEnd);
  if (!normalized) {
    return { kind: "none" };
  }

  return {
    kind: "valid",
    paragraphId,
    startOffset: normalized.startOffset,
    endOffset: normalized.endOffset,
    selectedText: normalized.selectedText,
    rect,
  };
}
