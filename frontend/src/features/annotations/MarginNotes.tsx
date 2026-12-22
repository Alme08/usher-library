import { useLayoutEffect, useMemo, useRef, useState } from "react";
import type { JSX, RefObject } from "react";

import type { AnnotationItem } from "../../lib/api/annotations.ts";
import { DEFAULT_HANDWRITING_SLUG, DEFAULT_INK_STYLE_SLUG } from "../../lib/api/profile.ts";
import type { PageFragment } from "../reader/pagination.ts";
import { clusterAndPlaceNotes, measureNoteOffsetsInContainer } from "./marginLayout.ts";
import type { MarginCluster } from "./marginLayout.ts";
import { selectPageMarginNotes } from "./segments.ts";

interface MarginNotesProps {
  readonly pageRef: RefObject<HTMLElement | null>;
  readonly fragments: readonly PageFragment[];
  readonly annotationsByParagraph: ReadonlyMap<string, readonly AnnotationItem[]>;
  readonly currentUsername: string | null;
  readonly showMarks: boolean;
  readonly pageNumber: number;
  readonly onOpenAnnotations: (annotations: readonly AnnotationItem[], title: string) => void;
}

/**
 * Renders line-aligned handwritten margin notes in a desktop Book Mode page
 * margin, clustering nearby lines and merging overflow so cards never clip.
 */
export function MarginNotes({
  pageRef,
  fragments,
  annotationsByParagraph,
  currentUsername,
  showMarks,
  pageNumber,
  onOpenAnnotations,
}: MarginNotesProps): JSX.Element {
  const asideRef = useRef<HTMLElement | null>(null);
  const [clusters, setClusters] = useState<readonly MarginCluster[]>([]);

  const allPageNotes = useMemo(() => {
    if (!showMarks) {
      return [];
    }
    return selectPageMarginNotes(fragments, annotationsByParagraph, currentUsername, 20)
      .allPageNotes;
  }, [annotationsByParagraph, currentUsername, fragments, showMarks]);

  useLayoutEffect(() => {
    const pageEl = pageRef.current;
    const asideEl = asideRef.current;
    if (!showMarks || allPageNotes.length === 0 || !pageEl || !asideEl) {
      return;
    }

    function recompute(): void {
      if (!pageEl || !asideEl) return;
      const measured = measureNoteOffsetsInContainer(pageEl, asideEl, allPageNotes);
      const maxHeightPx = Math.max(asideEl.clientHeight - 20, 140);
      const next = clusterAndPlaceNotes(measured, {
        currentUsername,
        bandThresholdPx: 54,
        estimatedClusterHeightPx: 108,
        minGapPx: 14,
        maxHeightPx,
        maxClusters: 3,
      });
      setClusters(next);
    }

    recompute();
    const observer =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => recompute()) : null;
    observer?.observe(pageEl);
    return () => observer?.disconnect();
  }, [allPageNotes, currentUsername, pageNumber, pageRef, showMarks]);

  if (!showMarks || allPageNotes.length === 0) {
    return <aside className="book-margin" aria-hidden="true" />;
  }

  return (
    <aside
      ref={asideRef}
      className="book-margin book-margin--active"
      aria-label={`Margin notes for page ${pageNumber}`}
    >
      {clusters.map((cluster) => {
        const note = cluster.leadNote;
        const handwritingSlug = note.author.handwriting_font?.slug ?? DEFAULT_HANDWRITING_SLUG;
        const inkSlug = note.author.ink_style?.slug ?? DEFAULT_INK_STYLE_SLUG;
        return (
          <div
            key={cluster.id}
            className="margin-note-cluster"
            style={{ top: `${cluster.top}px` }}
          >
            <button
              type="button"
              className="margin-note-card"
              onClick={() =>
                onOpenAnnotations(
                  cluster.notes,
                  cluster.notes.length === 1
                    ? `Margin note — Page ${pageNumber}`
                    : `Notes on page ${pageNumber}`,
                )
              }
            >
              <span
                className="margin-note-body"
                data-handwriting-font={handwritingSlug}
                data-ink-style={inkSlug}
              >
                {note.body}
              </span>
              <span className="margin-note-author">
                — {note.author.display_name}
                {(note.comment_count ?? 0) > 0 && (
                  <span className="margin-note-replies">
                    {" "}
                    · {note.comment_count}{" "}
                    {note.comment_count === 1 ? "comment" : "comments"}
                  </span>
                )}
              </span>
            </button>

            {cluster.overflowCount > 0 && (
              <button
                type="button"
                className="margin-overflow-btn"
                onClick={() => onOpenAnnotations(cluster.notes, `Notes on page ${pageNumber}`)}
              >
                +{cluster.overflowCount} more {cluster.overflowCount === 1 ? "note" : "notes"}
              </button>
            )}
          </div>
        );
      })}
    </aside>
  );
}
