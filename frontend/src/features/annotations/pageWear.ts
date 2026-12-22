/**
 * Pure derived calculations for Page Wear and collective passage activity.
 *
 * Page Wear represents accumulated reading history purely in the UI and is
 * never persisted in PostgreSQL. Weighting by distinct readers keeps a single
 * reader from artificially aging a page beyond the lightest wear tier.
 */

import type { AnnotationItem } from "../../lib/api/annotations.ts";
import type { PageFragment } from "../reader/pagination.ts";

export type PageWearLevel = 0 | 1 | 2 | 3;

export interface WearActivityMetrics {
  readonly uniqueReaders: number;
  readonly annotationCount: number;
  readonly commentCount: number;
}

export interface ParagraphCollectiveState extends WearActivityMetrics {
  readonly wearLevel: PageWearLevel;
}

/**
 * Derive a subtle visual wear tier (0..3) from collective page or paragraph activity.
 *
 * - Level 0: untouched
 * - Level 1: touched by 1 reader (or light activity), capped at 1 for a single reader
 * - Level 2: revisited by >= 2 distinct readers (capped at 2 until >= 3 readers participate)
 * - Level 3: well-worn by >= 3 distinct readers with sustained marks and discussion
 */
export function computePageWearLevel(metrics: WearActivityMetrics): PageWearLevel {
  if (metrics.annotationCount <= 0 || metrics.uniqueReaders <= 0) {
    return 0;
  }

  const weightedScore = metrics.annotationCount * 2 + Math.max(0, metrics.commentCount);
  if (metrics.uniqueReaders >= 3 && weightedScore >= 8) {
    return 3;
  }
  if (metrics.uniqueReaders >= 2 && weightedScore >= 4) {
    return 2;
  }
  return 1;
}

/** Deduplicate annotations by id and compute distinct reader, mark, and comment totals. */
export function summarizeAnnotationsActivity(
  annotations: readonly AnnotationItem[],
): WearActivityMetrics {
  const seenIds = new Set<string>();
  const readers = new Set<string>();
  let annotationCount = 0;
  let commentCount = 0;

  for (const ann of annotations) {
    if (seenIds.has(ann.id)) {
      continue;
    }
    seenIds.add(ann.id);
    annotationCount += 1;
    readers.add(ann.author.username);
    commentCount += Math.max(0, ann.comment_count ?? 0);
  }

  return {
    uniqueReaders: readers.size,
    annotationCount,
    commentCount,
  };
}

/** Compute Page Wear for one Book Mode page from annotations intersecting its visible fragments. */
export function computePageWearForFragments(
  fragments: readonly PageFragment[],
  annotationsByParagraph: ReadonlyMap<string, readonly AnnotationItem[]>,
): PageWearLevel {
  const matched: AnnotationItem[] = [];
  for (const fragment of fragments) {
    const candidates = annotationsByParagraph.get(fragment.paragraph.id);
    if (!candidates) {
      continue;
    }
    for (const ann of candidates) {
      if (ann.start_offset < fragment.endOffset && ann.end_offset > fragment.startOffset) {
        matched.push(ann);
      }
    }
  }
  return computePageWearLevel(summarizeAnnotationsActivity(matched));
}

/** Compute derived wear and collective reader metrics for one Scroll Mode paragraph. */
export function computeParagraphCollectiveState(
  annotations: readonly AnnotationItem[],
): ParagraphCollectiveState {
  const metrics = summarizeAnnotationsActivity(annotations);
  return {
    ...metrics,
    wearLevel: computePageWearLevel(metrics),
  };
}

/** Format a quiet collective activity summary for the contextual annotation drawer header. */
export function formatCollectiveSummary(annotations: readonly AnnotationItem[]): string | null {
  const metrics = summarizeAnnotationsActivity(annotations);
  if (metrics.annotationCount === 0) {
    return null;
  }
  const marksLabel = metrics.annotationCount === 1 ? "mark" : "marks";
  const readersLabel = metrics.uniqueReaders === 1 ? "reader" : "readers";
  return `${metrics.annotationCount} ${marksLabel} · ${metrics.uniqueReaders} ${readersLabel}`;
}
