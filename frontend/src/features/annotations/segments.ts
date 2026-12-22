/**
 * Pure UTF-16 sweep-line text segmentation and desktop margin note selection.
 *
 * Keeps DOM text nodes strictly 1:1 with canonical paragraph UTF-16 offsets
 * even when multiple readers highlight overlapping passages.
 */

import type { AnnotationItem } from "../../lib/api/annotations.ts";
import { DEFAULT_INK_STYLE_SLUG } from "../../lib/api/profile.ts";
import type { PageFragment } from "../reader/pagination.ts";

export type DensityLevel = 0 | 1 | 2 | 3;

export interface TextSegment {
  readonly startOffset: number;
  readonly endOffset: number;
  readonly text: string;
  readonly annotationIds: readonly string[];
  readonly count: number;
  readonly uniqueReaderCount: number;
  readonly densityLevel: DensityLevel;
  readonly hasNote: boolean;
  /** Non-null only when a single annotation covers this segment. */
  readonly primaryInkSlug: string | null;
}

export interface PageMarginSelection {
  readonly visibleNotes: readonly AnnotationItem[];
  readonly overflowCount: number;
  readonly allPageNotes: readonly AnnotationItem[];
}

export function computeDensityLevel(uniqueReaderCount: number): DensityLevel {
  if (uniqueReaderCount <= 0) return 0;
  if (uniqueReaderCount === 1) return 1;
  if (uniqueReaderCount <= 3) return 2;
  return 3;
}

/**
 * Partition ``sliceText`` (covering canonical ``[sliceStartOffset, sliceStartOffset + sliceText.length)``)
 * into contiguous non-overlapping segments carrying exact annotation coverage.
 *
 * Concatenating ``segments.map(s => s.text).join("")`` always equals ``sliceText``.
 */
export function buildTextSegments(
  sliceText: string,
  sliceStartOffset: number,
  annotations: readonly AnnotationItem[],
): readonly TextSegment[] {
  const sliceEndOffset = sliceStartOffset + sliceText.length;
  if (sliceText.length === 0) {
    return [];
  }

  const relevant = annotations.filter(
    (ann) => ann.start_offset < sliceEndOffset && ann.end_offset > sliceStartOffset,
  );

  if (relevant.length === 0) {
    return [
      {
        startOffset: sliceStartOffset,
        endOffset: sliceEndOffset,
        text: sliceText,
        annotationIds: [],
        count: 0,
        uniqueReaderCount: 0,
        densityLevel: 0,
        hasNote: false,
        primaryInkSlug: null,
      },
    ];
  }

  const boundarySet = new Set<number>([sliceStartOffset, sliceEndOffset]);
  for (const ann of relevant) {
    boundarySet.add(Math.max(ann.start_offset, sliceStartOffset));
    boundarySet.add(Math.min(ann.end_offset, sliceEndOffset));
  }
  const boundaries = Array.from(boundarySet).sort((a, b) => a - b);

  const segments: TextSegment[] = [];
  for (let i = 0; i < boundaries.length - 1; i += 1) {
    const segStart = boundaries[i];
    const segEnd = boundaries[i + 1];
    if (segStart === undefined || segEnd === undefined || segEnd <= segStart) {
      continue;
    }

    const covering = relevant.filter(
      (ann) => ann.start_offset <= segStart && ann.end_offset >= segEnd,
    );
    const count = covering.length;
    const uniqueReaderCount = new Set(covering.map((ann) => ann.author.username)).size;
    const hasNote = covering.some((ann) => ann.kind === "note");
    const primaryInkSlug =
      count === 1
        ? (covering[0]?.author.ink_style?.slug ?? DEFAULT_INK_STYLE_SLUG)
        : null;

    segments.push({
      startOffset: segStart,
      endOffset: segEnd,
      text: sliceText.slice(segStart - sliceStartOffset, segEnd - sliceStartOffset),
      annotationIds: covering.map((ann) => ann.id),
      count,
      uniqueReaderCount,
      densityLevel: computeDensityLevel(uniqueReaderCount),
      hasNote,
      primaryInkSlug,
    });
  }

  return segments;
}

/**
 * Select up to ``maxVisible`` short notes to render directly in a desktop Book
 * Mode page margin, prioritizing the current reader's notes and then recency.
 */
export function selectPageMarginNotes(
  fragments: readonly PageFragment[],
  annotationsByParagraph: ReadonlyMap<string, readonly AnnotationItem[]>,
  currentUsername: string | null,
  maxVisible = 2,
): PageMarginSelection {
  const seen = new Set<string>();
  const matched: AnnotationItem[] = [];

  for (const fragment of fragments) {
    const candidates = annotationsByParagraph.get(fragment.paragraph.id);
    if (!candidates) continue;

    for (const ann of candidates) {
      if (ann.kind !== "note" || seen.has(ann.id)) continue;
      if (ann.start_offset < fragment.endOffset && ann.end_offset > fragment.startOffset) {
        seen.add(ann.id);
        matched.push(ann);
      }
    }
  }

  matched.sort((a, b) => {
    const aOwn = currentUsername !== null && a.author.username === currentUsername ? 1 : 0;
    const bOwn = currentUsername !== null && b.author.username === currentUsername ? 1 : 0;
    if (aOwn !== bOwn) return bOwn - aOwn;
    return b.created_at.localeCompare(a.created_at);
  });

  const visibleNotes = matched.slice(0, maxVisible);
  return {
    visibleNotes,
    overflowCount: Math.max(0, matched.length - visibleNotes.length),
    allPageNotes: matched,
  };
}
