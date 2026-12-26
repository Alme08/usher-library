import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { JSX, MouseEvent } from "react";

import {
  ArrowLeftIcon,
  BookOpenIcon,
  EyeIcon,
  EyeOffIcon,
} from "../../components/Icons.tsx";
import type { AnnotationItem } from "../../lib/api/annotations.ts";
import type { BookDetail, ChapterDetail, Paragraph } from "../../lib/api/books.ts";
import { DEFAULT_HANDWRITING_SLUG, DEFAULT_INK_STYLE_SLUG } from "../../lib/api/profile.ts";
import { buildBookPath, buildLibraryPath } from "../../lib/routing.ts";
import { clusterAndPlaceNotes, measureNoteOffsetsInContainer } from "../annotations/marginLayout.ts";
import type { MarginCluster } from "../annotations/marginLayout.ts";
import { computeParagraphCollectiveState } from "../annotations/pageWear.ts";
import { AuthControls } from "../auth/AuthControls.tsx";
import type { AuthState } from "../auth/useAuth.ts";
import { ParagraphBlock } from "./ParagraphBlock.tsx";

interface ScrollReaderProps {
  readonly book: BookDetail;
  readonly chapter: ChapterDetail;
  readonly initialParagraphId: string | null;
  readonly canUseBookMode: boolean;
  readonly auth: AuthState;
  readonly annotationsByParagraph: ReadonlyMap<string, readonly AnnotationItem[]>;
  readonly showMarks: boolean;
  readonly onToggleShowMarks: () => void;
  readonly onSelectAnnotationIds: (annotationIds: readonly string[], title: string) => void;
  readonly onOpenAnnotations: (annotations: readonly AnnotationItem[], title: string) => void;
  readonly onVisibleParagraphChange: (paragraphId: string) => void;
  readonly onSwitchToBook: () => void;
  readonly onNavigate: (path: string) => void;
}

interface ScrollParagraphRowProps {
  readonly paragraph: Paragraph;
  readonly annotations: readonly AnnotationItem[];
  readonly currentUsername: string | null;
  readonly showMarks: boolean;
  readonly onSelectAnnotationIds: (annotationIds: readonly string[], title: string) => void;
  readonly onOpenAnnotations: (annotations: readonly AnnotationItem[], title: string) => void;
}

const SIDENOTE_ESTIMATED_HEIGHT = 128;
const SIDENOTE_OVERFLOW_EXTRA_HEIGHT = 42;

function ScrollParagraphRow({
  paragraph,
  annotations,
  currentUsername,
  showMarks,
  onSelectAnnotationIds,
  onOpenAnnotations,
}: ScrollParagraphRowProps): JSX.Element {
  const rowRef = useRef<HTMLDivElement | null>(null);
  const [badgeClusters, setBadgeClusters] = useState<readonly MarginCluster[]>([]);
  const [sidenoteClusters, setSidenoteClusters] = useState<readonly MarginCluster[]>([]);

  const noteAnnotations = useMemo(
    () => (showMarks ? annotations.filter((item) => item.kind === "note") : []),
    [annotations, showMarks],
  );

  useLayoutEffect(() => {
    const rowEl = rowRef.current;
    if (!showMarks || noteAnnotations.length === 0 || !rowEl) {
      return;
    }

    function recompute(): void {
      if (!rowEl) return;
      const measured = measureNoteOffsetsInContainer(rowEl, rowEl, noteAnnotations);
      setBadgeClusters(
        clusterAndPlaceNotes(measured, {
          currentUsername,
          bandThresholdPx: 34,
          estimatedClusterHeightPx: 34,
          minGapPx: 8,
        }),
      );
      setSidenoteClusters(
        clusterAndPlaceNotes(measured, {
          currentUsername,
          bandThresholdPx: 64,
          estimatedClusterHeightPx: SIDENOTE_ESTIMATED_HEIGHT,
          overflowExtraHeightPx: SIDENOTE_OVERFLOW_EXTRA_HEIGHT,
          minGapPx: 14,
        }),
      );
    }

    recompute();
    const observer =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => recompute()) : null;
    observer?.observe(rowEl);
    return () => observer?.disconnect();
  }, [currentUsername, noteAnnotations, showMarks]);

  const lastSidenote = sidenoteClusters[sidenoteClusters.length - 1];
  const sidenoteRailMinHeight =
    showMarks && lastSidenote
      ? lastSidenote.top +
      SIDENOTE_ESTIMATED_HEIGHT +
      (lastSidenote.overflowCount > 0 ? SIDENOTE_OVERFLOW_EXTRA_HEIGHT : 0)
      : 0;
  const wearLevel = useMemo(
    () => (showMarks ? computeParagraphCollectiveState(annotations).wearLevel : 0),
    [annotations, showMarks],
  );

  return (
    <div ref={rowRef} className="scroll-paragraph-row" data-wear={wearLevel}>
      <ParagraphBlock
        paragraph={paragraph}
        annotations={annotations}
        showMarks={showMarks}
        onSelectAnnotationIds={onSelectAnnotationIds}
      />

      {showMarks &&
        badgeClusters.map((cluster) => (
          <button
            key={cluster.id}
            type="button"
            className="paragraph-note-indicator"
            style={{ top: `${cluster.top}px` }}
            aria-label={`View ${cluster.notes.length} ${cluster.notes.length === 1 ? "note" : "notes"
              } on this passage`}
            onClick={() =>
              onOpenAnnotations(
                cluster.notes,
                cluster.notes.length === 1
                  ? "Margin note"
                  : `Passage notes (${cluster.notes.length})`,
              )
            }
          >
            {cluster.notes.length}
          </button>
        ))}

      {showMarks && sidenoteClusters.length > 0 && (
        <aside
          className="scroll-sidenote-rail"
          style={{ minHeight: `${sidenoteRailMinHeight}px` }}
          aria-label={`Margin notes for paragraph ${paragraph.position}`}
        >
          {sidenoteClusters.map((cluster) => {
            const leadNote = cluster.leadNote;
            return (
              <div
                key={cluster.id}
                className="scroll-sidenote"
                style={{ top: `${cluster.top}px` }}
              >
                <button
                  type="button"
                  className="margin-note-card"
                  onClick={() =>
                    onOpenAnnotations(
                      cluster.notes,
                      cluster.notes.length === 1
                        ? "Margin note"
                        : `Passage notes (${cluster.notes.length})`,
                    )
                  }
                >
                  <span
                    className="margin-note-body"
                    data-handwriting-font={
                      leadNote.author.handwriting_font?.slug ?? DEFAULT_HANDWRITING_SLUG
                    }
                    data-ink-style={leadNote.author.ink_style?.slug ?? DEFAULT_INK_STYLE_SLUG}
                  >
                    {leadNote.body}
                  </span>
                  <span className="margin-note-author">
                    — {leadNote.author.display_name}
                    {(leadNote.comment_count ?? 0) > 0 && (
                      <span className="margin-note-replies">
                        {" "}
                        · {leadNote.comment_count}{" "}
                        {leadNote.comment_count === 1 ? "comment" : "comments"}
                      </span>
                    )}
                  </span>
                </button>
                {cluster.overflowCount > 0 && (
                  <button
                    type="button"
                    className="margin-overflow-btn"
                    onClick={() =>
                      onOpenAnnotations(
                        cluster.notes,
                        `Passage notes (${cluster.notes.length})`,
                      )
                    }
                  >
                    +{cluster.overflowCount} more {cluster.overflowCount === 1 ? "note" : "notes"}
                  </button>
                )}
              </div>
            );
          })}
        </aside>
      )}
    </div>
  );
}

export function ScrollReader({
  book,
  chapter,
  initialParagraphId,
  canUseBookMode,
  auth,
  annotationsByParagraph,
  showMarks,
  onToggleShowMarks,
  onSelectAnnotationIds,
  onOpenAnnotations,
  onVisibleParagraphChange,
  onSwitchToBook,
  onNavigate,
}: ScrollReaderProps): JSX.Element {
  const articleRef = useRef<HTMLElement | null>(null);
  const hasScrolledInitialRef = useRef(false);

  // Anchor scroll position to the saved canonical paragraph on mount or mode switch.
  useEffect(() => {
    if (hasScrolledInitialRef.current) {
      return;
    }
    hasScrolledInitialRef.current = true;

    const firstId = chapter.paragraphs[0]?.id ?? null;
    if (!initialParagraphId || initialParagraphId === firstId) {
      return;
    }

    const container = articleRef.current;
    if (!container) {
      return;
    }
    const target = container.querySelector<HTMLElement>(
      `[data-paragraph-id="${CSS.escape(initialParagraphId)}"]`,
    );
    if (target) {
      target.scrollIntoView({ behavior: "auto", block: "start" });
    }
  }, [chapter.paragraphs, initialParagraphId]);

  // Track the topmost readable canonical paragraph without storing scroll pixel offsets.
  useEffect(() => {
    const container = articleRef.current;
    if (!container || typeof IntersectionObserver === "undefined") {
      return;
    }

    const visiblePositions = new Map<string, number>();
    const elements = container.querySelectorAll<HTMLElement>("[data-paragraph-id]");

    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const el = entry.target as HTMLElement;
          const id = el.dataset.paragraphId;
          const pos = Number(el.dataset.paragraphPosition ?? "0");
          if (!id) continue;

          if (entry.isIntersecting) {
            visiblePositions.set(id, pos);
          } else {
            visiblePositions.delete(id);
          }
        }

        if (visiblePositions.size === 0) {
          return;
        }

        let topId: string | null = null;
        let topPos = Number.POSITIVE_INFINITY;
        for (const [id, pos] of visiblePositions.entries()) {
          if (pos < topPos) {
            topPos = pos;
            topId = id;
          }
        }
        if (topId !== null) {
          onVisibleParagraphChange(topId);
        }
      },
      {
        rootMargin: "-12% 0px -65% 0px",
        threshold: 0,
      },
    );

    elements.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, [chapter.id, onVisibleParagraphChange]);

  function handleBackToLibrary(event: MouseEvent<HTMLAnchorElement>): void {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
      return;
    }
    event.preventDefault();
    onNavigate(buildLibraryPath());
  }

  return (
    <div className="scroll-stage" data-paper-texture={auth.paperTextureSlug}>
      <a href="#reader-content" className="skip-link">
        Skip to text
      </a>
      <header className="scroll-topbar">
        <div className="scroll-topbar-inner">
          <a
            href={buildLibraryPath()}
            className="nav-link nav-link--paper"
            onClick={handleBackToLibrary}
          >
            <ArrowLeftIcon />
            <span>Library</span>
          </a>
          <p className="scroll-topbar-title">{book.title}</p>
          <div className="scroll-topbar-actions">
            <button
              type="button"
              className={showMarks ? "nav-link nav-link--paper nav-link--active" : "nav-link nav-link--paper"}
              aria-pressed={!showMarks}
              onClick={onToggleShowMarks}
            >
              {showMarks ? <EyeIcon /> : <EyeOffIcon />}
              <span>{showMarks ? "Marks" : "Hidden"}</span>
            </button>
            {canUseBookMode && (
              <button
                type="button"
                className="nav-link nav-link--paper"
                onClick={onSwitchToBook}
              >
                <BookOpenIcon />
                <span>Book</span>
              </button>
            )}
            <span className="nav-divider nav-divider--paper" aria-hidden="true" />
            <AuthControls
              auth={auth}
              returnTo={buildBookPath(book.slug)}
              surface="paper"
              onNavigate={onNavigate}
            />
          </div>
        </div>
      </header>

      <main id="reader-content">
        <article ref={articleRef} className="scroll-article">
          <header className="chapter-opening">
            <h1 className="chapter-opening-title">{chapter.title}</h1>
            <p className="chapter-opening-author">{book.author}</p>
          </header>

          {chapter.paragraphs.map((paragraph) => (
            <ScrollParagraphRow
              key={paragraph.id}
              paragraph={paragraph}
              annotations={annotationsByParagraph.get(paragraph.id) ?? []}
              currentUsername={auth.user?.username ?? null}
              showMarks={showMarks}
              onSelectAnnotationIds={onSelectAnnotationIds}
              onOpenAnnotations={onOpenAnnotations}
            />
          ))}

          <footer className="scroll-colophon">
            <p>
              {book.title}, by {book.author}. Canonical text from{" "}
              <a href={book.source_url} target="_blank" rel="noreferrer">
                {book.source_name}
              </a>
              .
            </p>
            <div className="scroll-colophon-actions">
              <button
                type="button"
                className="ghost-control ghost-control--paper"
                onClick={() => window.scrollTo({ top: 0 })}
              >
                Back to top
              </button>
              <a
                href={buildLibraryPath()}
                className="ghost-control ghost-control--paper"
                onClick={handleBackToLibrary}
              >
                Library
              </a>
            </div>
          </footer>
        </article>
      </main>
    </div>
  );
}
