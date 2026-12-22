import { useEffect, useRef } from "react";
import type { JSX, MouseEvent } from "react";

import type { AnnotationItem } from "../../lib/api/annotations.ts";
import type { BookDetail, ChapterDetail } from "../../lib/api/books.ts";
import { buildBookPath, buildLibraryPath } from "../../lib/routing.ts";
import { MarginNotes } from "../annotations/MarginNotes.tsx";
import { computePageWearForFragments } from "../annotations/pageWear.ts";
import { AuthControls } from "../auth/AuthControls.tsx";
import type { AuthState } from "../auth/useAuth.ts";
import { ParagraphBlock } from "./ParagraphBlock.tsx";
import type { BookSpreadPages, PaginationOptions } from "./pagination.ts";

interface BookSpreadProps {
  readonly book: BookDetail;
  readonly chapter: ChapterDetail;
  readonly spreads: readonly BookSpreadPages[];
  readonly totalPages: number;
  readonly spreadIndex: number;
  readonly auth: AuthState;
  readonly annotationsByParagraph: ReadonlyMap<string, readonly AnnotationItem[]>;
  readonly showMarks: boolean;
  readonly onToggleShowMarks: () => void;
  readonly onSelectAnnotationIds: (annotationIds: readonly string[], title: string) => void;
  readonly onOpenAnnotations: (annotations: readonly AnnotationItem[], title: string) => void;
  readonly onSpreadChange: (nextIndex: number) => void;
  readonly onMetricsChange: (metrics: Required<PaginationOptions>) => void;
  readonly onSwitchToScroll: () => void;
  readonly onNavigate: (path: string) => void;
}

const PROBE_SAMPLE =
  "During the whole of a dull, dark, and soundless day in the autumn of the year";

export function BookSpread({
  book,
  chapter,
  spreads,
  totalPages,
  spreadIndex,
  auth,
  annotationsByParagraph,
  showMarks,
  onToggleShowMarks,
  onSelectAnnotationIds,
  onOpenAnnotations,
  onSpreadChange,
  onMetricsChange,
  onSwitchToScroll,
  onNavigate,
}: BookSpreadProps): JSX.Element {
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const probeRef = useRef<HTMLSpanElement | null>(null);
  const versoPageRef = useRef<HTMLElement | null>(null);
  const rectoPageRef = useRef<HTMLElement | null>(null);
  const lastMetricsRef = useRef<Required<PaginationOptions> | null>(null);

  const safeIndex = Math.min(Math.max(spreadIndex, 0), Math.max(spreads.length - 1, 0));
  const spread = spreads[safeIndex];
  const hasPrevious = safeIndex > 0;
  const hasNext = safeIndex < spreads.length - 1;

  // Measure the real rendered page body and font metrics so every page fits
  // inside the viewport without inner scrollbars or clipped lines.
  useEffect(() => {
    const bodyEl = bodyRef.current;
    const probeEl = probeRef.current;
    if (!bodyEl || !probeEl) {
      return;
    }

    function measure(): void {
      if (!bodyEl || !probeEl) return;
      const bodyWidth = bodyEl.clientWidth;
      const bodyHeight = bodyEl.clientHeight;
      if (bodyWidth < 80 || bodyHeight < 120) return;

      const styles = window.getComputedStyle(probeEl);
      const fontSize = Number.parseFloat(styles.fontSize) || 18;
      const rawLineHeight = Number.parseFloat(styles.lineHeight);
      const lineHeight = Number.isFinite(rawLineHeight) ? rawLineHeight : fontSize * 1.66;

      const probeWidth = probeEl.getBoundingClientRect().width;
      const avgCharWidth =
        probeWidth > 0 ? probeWidth / PROBE_SAMPLE.length : fontSize * 0.45;

      // Apply conservative horizontal and vertical safety margins so variable serif
      // glyphs and first-line indents never clip or trigger inner scrollbars.
      const charsPerLine = Math.max(22, Math.floor((bodyWidth * 0.86) / avgCharWidth));
      const maxLinesPerPage = Math.max(6, Math.floor((bodyHeight - 24) / lineHeight));
      const firstPageReservedLines = Math.max(3, Math.ceil(125 / lineHeight));

      const prev = lastMetricsRef.current;
      if (
        prev &&
        prev.charsPerLine === charsPerLine &&
        prev.maxLinesPerPage === maxLinesPerPage &&
        prev.firstPageReservedLines === firstPageReservedLines
      ) {
        return;
      }

      const next: Required<PaginationOptions> = {
        charsPerLine,
        maxLinesPerPage,
        firstPageReservedLines,
      };
      lastMetricsRef.current = next;
      onMetricsChange(next);
    }

    measure();

    const observer =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => measure()) : null;
    observer?.observe(bodyEl);

    let cancelled = false;
    if (document.fonts && typeof document.fonts.ready?.then === "function") {
      void document.fonts.ready.then(() => {
        if (!cancelled) {
          measure();
        }
      });
    }

    return () => {
      cancelled = true;
      observer?.disconnect();
    };
  }, [onMetricsChange]);

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent): void {
      if (event.altKey || event.ctrlKey || event.metaKey) {
        return;
      }
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (event.key === "ArrowLeft" && hasPrevious) {
        event.preventDefault();
        onSpreadChange(safeIndex - 1);
      } else if (event.key === "ArrowRight" && hasNext) {
        event.preventDefault();
        onSpreadChange(safeIndex + 1);
      }
    }

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [hasNext, hasPrevious, onSpreadChange, safeIndex]);

  function handleBackToLibrary(event: MouseEvent<HTMLAnchorElement>): void {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
      return;
    }
    event.preventDefault();
    onNavigate(buildLibraryPath());
  }

  if (!spread) {
    return (
      <div className="status-panel">
        <div className="status-sheet">
          <h1>Empty chapter</h1>
          <p>This chapter contains no readable paragraphs.</p>
        </div>
      </div>
    );
  }

  const pageRangeLabel = spread.right
    ? `Pages ${spread.left.pageNumber}–${spread.right.pageNumber} of ${totalPages}`
    : `Page ${spread.left.pageNumber} of ${totalPages}`;
  const highestVisiblePage = spread.right ? spread.right.pageNumber : spread.left.pageNumber;
  const progressPercent = totalPages > 0 ? Math.round((highestVisiblePage / totalPages) * 100) : 0;
  const versoWear = showMarks
    ? computePageWearForFragments(spread.left.fragments, annotationsByParagraph)
    : 0;
  const rectoWear =
    showMarks && spread.right
      ? computePageWearForFragments(spread.right.fragments, annotationsByParagraph)
      : 0;

  return (
    <div className="book-stage">
      <a href="#reader-content" className="skip-link">
        Skip to text
      </a>
      <header className="book-topbar">
        <a
          href={buildLibraryPath()}
          className="ghost-control book-topbar-start"
          onClick={handleBackToLibrary}
        >
          Library
        </a>
        <span className="book-topbar-meta">{book.title}</span>
        <div className="book-topbar-actions">
          <button
            type="button"
            className="ghost-control"
            aria-pressed={!showMarks}
            onClick={onToggleShowMarks}
          >
            {showMarks ? "Hide marks" : "Show marks"}
          </button>
          <button
            type="button"
            className="ghost-control"
            onClick={onSwitchToScroll}
          >
            Scroll mode
          </button>
          <AuthControls
            auth={auth}
            returnTo={buildBookPath(book.slug)}
            surface="desk"
            onNavigate={onNavigate}
          />
        </div>
      </header>

      <main id="reader-content" className="book-spread-wrap">
        {spread.left.pageNumber > 1 && <h1 className="visually-hidden">{book.title}</h1>}
        <div
          className="book-spread"
          data-paper-texture={auth.paperTextureSlug}
          role="region"
          aria-label={`${book.title}, ${pageRangeLabel}`}
        >
          <section
            ref={versoPageRef}
            className="book-page book-page--verso"
            data-wear={versoWear}
            aria-label={`Page ${spread.left.pageNumber}`}
          >
            <MarginNotes
              pageRef={versoPageRef}
              fragments={spread.left.fragments}
              annotationsByParagraph={annotationsByParagraph}
              currentUsername={auth.user?.username ?? null}
              showMarks={showMarks}
              pageNumber={spread.left.pageNumber}
              onOpenAnnotations={onOpenAnnotations}
            />
            <div className="book-page-column">
              <p className="book-running-head">{book.title}</p>
              <div ref={bodyRef} className="book-page-body">
                <span ref={probeRef} className="book-measure-probe" aria-hidden="true">
                  {PROBE_SAMPLE}
                </span>
                {spread.left.pageNumber === 1 && (
                  <header className="chapter-opening">
                    <h1 className="chapter-opening-title">{chapter.title}</h1>
                    <p className="chapter-opening-author">{book.author}</p>
                  </header>
                )}
                {spread.left.fragments.map((fragment) => (
                  <ParagraphBlock
                    key={`${fragment.paragraph.id}:${fragment.startOffset}`}
                    paragraph={fragment.paragraph}
                    startOffset={fragment.startOffset}
                    endOffset={fragment.endOffset}
                    annotations={annotationsByParagraph.get(fragment.paragraph.id)}
                    showMarks={showMarks}
                    onSelectAnnotationIds={onSelectAnnotationIds}
                  />
                ))}
              </div>
              <footer className="book-page-folio">{spread.left.pageNumber}</footer>
            </div>
          </section>

          <section
            ref={rectoPageRef}
            className="book-page book-page--recto"
            data-wear={rectoWear}
            aria-label={spread.right ? `Page ${spread.right.pageNumber}` : "Endleaf"}
          >
            <div className="book-page-column">
              <p className="book-running-head">{book.author}</p>
              {spread.right ? (
                <>
                  <div className="book-page-body">
                    {spread.right.fragments.map((fragment) => (
                      <ParagraphBlock
                        key={`${fragment.paragraph.id}:${fragment.startOffset}`}
                        paragraph={fragment.paragraph}
                        startOffset={fragment.startOffset}
                        endOffset={fragment.endOffset}
                        annotations={annotationsByParagraph.get(fragment.paragraph.id)}
                        showMarks={showMarks}
                        onSelectAnnotationIds={onSelectAnnotationIds}
                      />
                    ))}
                  </div>
                  <footer className="book-page-folio">{spread.right.pageNumber}</footer>
                </>
              ) : (
                <div className="book-endleaf">
                  <p className="book-endleaf-fin">End of text</p>
                  <p className="book-endleaf-colophon">
                    {book.title}, by {book.author}. Source text via {book.source_name}.
                  </p>
                </div>
              )}
            </div>
            {spread.right ? (
              <MarginNotes
                pageRef={rectoPageRef}
                fragments={spread.right.fragments}
                annotationsByParagraph={annotationsByParagraph}
                currentUsername={auth.user?.username ?? null}
                showMarks={showMarks}
                pageNumber={spread.right.pageNumber}
                onOpenAnnotations={onOpenAnnotations}
              />
            ) : (
              <aside className="book-margin" aria-hidden="true" />
            )}
          </section>
        </div>
      </main>

      <nav className="book-bottombar" aria-label="Book page navigation">
        <button
          type="button"
          className="ghost-control book-nav-prev"
          onClick={() => onSpreadChange(safeIndex - 1)}
          disabled={!hasPrevious}
        >
          Previous
        </button>

        <div className="book-progress">
          <span className="book-progress-label" aria-live="polite">
            {pageRangeLabel}
          </span>
          <div className="book-progress-track" aria-hidden="true">
            <div
              className="book-progress-fill"
              style={{ width: `${progressPercent}%` }}
            />
          </div>
        </div>

        <button
          type="button"
          className="ghost-control book-nav-next"
          onClick={() => onSpreadChange(safeIndex + 1)}
          disabled={!hasNext}
        >
          Next
        </button>
      </nav>
    </div>
  );
}
