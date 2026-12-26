/**
 * Pure vertical clustering and collision-free placement for line-aligned
 * margin notes (desktop Book Mode & Scroll Mode) and line indicators (mobile).
 *
 * Positions are derived purely at render time from measured DOM mark rects;
 * canonical storage remains exclusively `(paragraph_id, start_offset, end_offset)`.
 */

import type { AnnotationItem } from "../../lib/api/annotations.ts";

export interface PositionedNoteItem {
  readonly note: AnnotationItem;
  readonly desiredTop: number;
}

export interface MarginCluster {
  readonly id: string;
  readonly top: number;
  readonly leadNote: AnnotationItem;
  readonly notes: readonly AnnotationItem[];
  readonly overflowCount: number;
}

export interface MarginLayoutOptions {
  readonly currentUsername: string | null;
  /** Vertical distance (px) within which notes merge into one line cluster. */
  readonly bandThresholdPx: number;
  /** Estimated visual height (px) of a single-note cluster for anti-overlap spacing. */
  readonly estimatedClusterHeightPx: number;
  /** Additional vertical height (px) reserved when a cluster renders an overflow button. */
  readonly overflowExtraHeightPx?: number;
  /** Minimum vertical gap (px) between consecutive clusters. */
  readonly minGapPx?: number;
  /** Optional ceiling height (px) (e.g. Book Mode page height) to prevent clipping. */
  readonly maxHeightPx?: number;
  /** Optional maximum number of distinct clusters to display. */
  readonly maxClusters?: number;
}

function prioritizeNotes(
  notes: readonly AnnotationItem[],
  currentUsername: string | null,
): AnnotationItem[] {
  return [...notes].sort((a, b) => {
    const aOwn = currentUsername !== null && a.author.username === currentUsername ? 1 : 0;
    const bOwn = currentUsername !== null && b.author.username === currentUsername ? 1 : 0;
    if (aOwn !== bOwn) return bOwn - aOwn;
    return b.created_at.localeCompare(a.created_at);
  });
}

/**
 * Group notes that live on the same visual line band and resolve vertical
 * collisions so clusters sit aligned with their annotated passages without
 * overlapping or clipping past ``maxHeightPx``.
 */
export function clusterAndPlaceNotes(
  items: readonly PositionedNoteItem[],
  options: MarginLayoutOptions,
): readonly MarginCluster[] {
  if (items.length === 0) {
    return [];
  }

  const minGapPx = options.minGapPx ?? 10;
  const overflowExtraHeightPx = options.overflowExtraHeightPx ?? 0;
  const clusterHeight = (noteCount: number): number =>
    options.estimatedClusterHeightPx + (noteCount > 1 ? overflowExtraHeightPx : 0);

  const sorted = [...items].sort((a, b) => {
    if (a.desiredTop !== b.desiredTop) {
      return a.desiredTop - b.desiredTop;
    }
    return a.note.start_offset - b.note.start_offset;
  });

  // Step 1: group notes whose line tops fall within the same vertical band.
  const rawGroups: Array<{ anchorTop: number; notes: AnnotationItem[] }> = [];
  for (const item of sorted) {
    const clampedTop = Math.max(0, Math.round(item.desiredTop));
    const prev = rawGroups[rawGroups.length - 1];
    if (prev && clampedTop - prev.anchorTop <= options.bandThresholdPx) {
      prev.notes.push(item.note);
    } else {
      rawGroups.push({ anchorTop: clampedTop, notes: [item.note] });
    }
  }

  // Step 2: resolve vertical collisions and enforce optional maxHeight / maxClusters.
  const placed: Array<{ top: number; notes: AnnotationItem[] }> = [];
  for (const group of rawGroups) {
    const prev = placed[placed.length - 1];
    const minAllowedTop = prev
      ? prev.top + clusterHeight(prev.notes.length) + minGapPx
      : 0;
    const candidateTop = Math.max(group.anchorTop, minAllowedTop);
    const groupHeight = clusterHeight(group.notes.length);

    const exceedsCount =
      options.maxClusters !== undefined && placed.length >= options.maxClusters;
    const exceedsHeight =
      options.maxHeightPx !== undefined &&
      placed.length > 0 &&
      candidateTop + groupHeight > options.maxHeightPx;

    if ((exceedsCount || exceedsHeight) && prev) {
      prev.notes.push(...group.notes);
      continue;
    }

    const finalTop =
      options.maxHeightPx !== undefined
        ? Math.max(0, Math.min(candidateTop, Math.max(0, options.maxHeightPx - groupHeight)))
        : candidateTop;

    placed.push({ top: finalTop, notes: [...group.notes] });
  }

  return placed.map((entry) => {
    const prioritized = prioritizeNotes(entry.notes, options.currentUsername);
    const leadNote = prioritized[0]!;
    return {
      id: leadNote.id,
      top: entry.top,
      leadNote,
      notes: prioritized,
      overflowCount: Math.max(0, prioritized.length - 1),
    };
  });
}

/**
 * Measure the relative ``top`` offset (in px) of the first ``<mark>`` node
 * belonging to each note inside ``scopeEl``, relative to ``referenceEl``.
 */
export function measureNoteOffsetsInContainer(
  scopeEl: HTMLElement,
  referenceEl: HTMLElement,
  notes: readonly AnnotationItem[],
): readonly PositionedNoteItem[] {
  if (notes.length === 0) {
    return [];
  }
  const refRect = referenceEl.getBoundingClientRect();
  const markEls = scopeEl.querySelectorAll<HTMLElement>("mark[data-annotation-ids]");
  const firstTopById = new Map<string, number>();

  markEls.forEach((mark) => {
    const idsAttr = mark.dataset.annotationIds;
    if (!idsAttr) return;
    const markTop = mark.getBoundingClientRect().top - refRect.top;
    for (const id of idsAttr.split(",")) {
      if (id && !firstTopById.has(id)) {
        firstTopById.set(id, markTop);
      }
    }
  });

  return notes.map((note) => ({
    note,
    desiredTop: firstTopById.get(note.id) ?? 0,
  }));
}
