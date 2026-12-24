import { useCallback, useEffect, useRef, useState } from "react";
import type { CSSProperties, JSX, MouseEvent } from "react";

import {
  ArrowLeftIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  EyeIcon,
  EyeOffIcon,
  ScrollTextIcon,
} from "../../components/Icons.tsx";
import type { AnnotationItem } from "../../lib/api/annotations.ts";
import type { BookDetail, ChapterDetail } from "../../lib/api/books.ts";
import { buildBookPath, buildLibraryPath } from "../../lib/routing.ts";
import { MarginNotes } from "../annotations/MarginNotes.tsx";
import { computePageWearForFragments } from "../annotations/pageWear.ts";
import { AuthControls } from "../auth/AuthControls.tsx";
import type { AuthState } from "../auth/useAuth.ts";
import { ParagraphBlock } from "./ParagraphBlock.tsx";
import type { BookSpreadPages, PaginationOptions, ReaderPage } from "./pagination.ts";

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

interface LeafTurnState {
  readonly dir: "next" | "prev";
  readonly seq: number;
  readonly fromSpread: BookSpreadPages;
  readonly toSpread: BookSpreadPages;
}

const PROBE_SAMPLE =
  "During the whole of a dull, dark, and soundless day in the autumn of the year";

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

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
  const [leafTurn, setLeafTurn] = useState<LeafTurnState | null>(null);

  const safeIndex = Math.min(Math.max(spreadIndex, 0), Math.max(spreads.length - 1, 0));
  const spread = spreads[safeIndex];
  const hasPrevious = safeIndex > 0;
  const hasNext = safeIndex < spreads.length - 1;

  const navigateSpread = useCallback(
    (nextIndex: number) => {
      if (nextIndex === safeIndex) {
        return;
      }
      const fromSpread = spreads[safeIndex];
      const toSpread = spreads[nextIndex];
      if (fromSpread && toSpread && !prefersReducedMotion()) {
        const dir = nextIndex > safeIndex ? "next" : "prev";
        setLeafTurn((prev) => ({
          dir,
          seq: (prev?.seq ?? 0) + 1,
          fromSpread,
          toSpread,
        }));
      } else {
        setLeafTurn(null);
      }
      onSpreadChange(nextIndex);
    },
    [onSpreadChange, safeIndex, spreads],
  );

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
        navigateSpread(safeIndex - 1);
      } else if (event.key === "ArrowRight" && hasNext) {
        event.preventDefault();
        navigateSpread(safeIndex + 1);
      }
    }

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [hasNext, hasPrevious, navigateSpread, safeIndex]);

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

  // While a physical page leaf is mid-flight, hold the receiving base side on the
  // outgoing page so the turning leaf visibly lands onto it with zero flash.
  const baseLeftPage: ReaderPage =
    leafTurn?.dir === "next" ? leafTurn.fromSpread.left : spread.left;
  const baseRightPage: ReaderPage | null =
    leafTurn?.dir === "prev" ? leafTurn.fromSpread.right : spread.right;

  const pageRangeLabel = spread.right
    ? `Pages ${spread.left.pageNumber}–${spread.right.pageNumber} of ${totalPages}`
    : `Page ${spread.left.pageNumber} of ${totalPages}`;
  const highestVisiblePage = spread.right ? spread.right.pageNumber : spread.left.pageNumber;
  const progressPercent = totalPages > 0 ? Math.round((highestVisiblePage / totalPages) * 100) : 0;

  const versoWear = showMarks
    ? computePageWearForFragments(baseLeftPage.fragments, annotationsByParagraph)
    : 0;
  const rectoWear =
    showMarks && baseRightPage
      ? computePageWearForFragments(baseRightPage.fragments, annotationsByParagraph)
      : 0;

    const LEAF_SEGMENTS = 5;

    function renderLeafFaceContent(
      page: ReaderPage | null,
      side: "verso" | "recto",
      faceRole: "front" | "back",
    ): JSX.Element {
      const wear =
        showMarks && page
          ? computePageWearForFragments(page.fragments, annotationsByParagraph)
          : 0;
      const column = (
        <div className="book-page-column">
          <p className="book-running-head">{side === "verso" ? book.title : book.author}</p>
          {page ? (
            <>
              <div className="book-page-body">
                {page.pageNumber === 1 && (
                  <header className="chapter-opening">
                    <div className="chapter-opening-title">{chapter.title}</div>
                    <p className="chapter-opening-author">{book.author}</p>
                  </header>
                )}
                {page.fragments.map((fragment) => (
                  <ParagraphBlock
                    key={`leaf-${fragment.paragraph.id}:${fragment.startOffset}`}
                    paragraph={fragment.paragraph}
                    startOffset={fragment.startOffset}
                    endOffset={fragment.endOffset}
                    annotations={annotationsByParagraph.get(fragment.paragraph.id)}
                    showMarks={showMarks}
                  />
                ))}
              </div>
              <footer className="book-page-folio">{page.pageNumber}</footer>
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
      );

      return (
        <div className={`book-page book-page--${side} book-page--leaf`} data-wear={wear}>
          {side === "verso" ? (
            <>
              <aside className="book-margin" aria-hidden="true" />
              {column}
            </>
          ) : (
            <>
              {column}
              <aside className="book-margin" aria-hidden="true" />
            </>
          )}
          <div className={`book-leaf-shade book-leaf-shade--${faceRole}`} />
        </div>
      );
    }

    function renderLeafChain(
      segmentIndex: number,
      dir: "next" | "prev",
      frontFace: JSX.Element,
      backFace: JSX.Element,
    ): JSX.Element {
      // Segment 0 is anchored at the spine; segment 4 is the outer fore-edge.
      // On recto faces the spine is slice 0; on verso faces the spine is slice 4.
      const frontSliceIdx = dir === "next" ? segmentIndex : LEAF_SEGMENTS - 1 - segmentIndex;
      const backSliceIdx = dir === "next" ? LEAF_SEGMENTS - 1 - segmentIndex : segmentIndex;
      const isRoot = segmentIndex === 0;
      const frontStyle = { "--slice-idx": frontSliceIdx } as CSSProperties;
      const backStyle = { "--slice-idx": backSliceIdx } as CSSProperties;

      return (
        <div
          className={`leaf-seg leaf-seg--${dir} ${isRoot ? "leaf-seg--root" : "leaf-seg--child"}`}
          onAnimationEnd={
            isRoot
              ? (event) => {
                if (event.target === event.currentTarget) {
                  setLeafTurn(null);
                }
              }
              : undefined
          }
        >
          <div className="leaf-face-flip leaf-face-flip--front">
            <div
              className={
                frontSliceIdx < LEAF_SEGMENTS - 1
                  ? "leaf-slice-clip leaf-slice-clip--seam"
                  : "leaf-slice-clip"
              }
            >
              <div className="leaf-slice-page" style={frontStyle}>
                {frontFace}
              </div>
            </div>
          </div>
          <div className="leaf-face-flip leaf-face-flip--back">
            <div
              className={
                backSliceIdx < LEAF_SEGMENTS - 1
                  ? "leaf-slice-clip leaf-slice-clip--seam"
                  : "leaf-slice-clip"
              }
            >
              <div className="leaf-slice-page" style={backStyle}>
                {backFace}
              </div>
            </div>
          </div>
          {segmentIndex + 1 < LEAF_SEGMENTS
            ? renderLeafChain(segmentIndex + 1, dir, frontFace, backFace)
            : null}
        </div>
      );
    }

    return (
      <div className="book-stage">
        <a href="#reader-content" className="skip-link">
          Skip to text
        </a>
        <header className="book-topbar">
          <a
            href={buildLibraryPath()}
            className="nav-link book-topbar-start"
            onClick={handleBackToLibrary}
          >
            <ArrowLeftIcon />
            <span>Library</span>
          </a>
          <span className="book-topbar-meta">{book.title}</span>
          <div className="book-topbar-actions">
            <button
              type="button"
              className={showMarks ? "nav-link nav-link--active" : "nav-link"}
              aria-pressed={!showMarks}
              onClick={onToggleShowMarks}
            >
              {showMarks ? <EyeIcon /> : <EyeOffIcon />}
              <span>{showMarks ? "Marks" : "Hidden"}</span>
            </button>
            <button
              type="button"
              className="nav-link"
              onClick={onSwitchToScroll}
            >
              <ScrollTextIcon />
              <span>Scroll</span>
            </button>
            <span className="nav-divider" aria-hidden="true" />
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
              aria-label={`Page ${baseLeftPage.pageNumber}`}
            >
              <MarginNotes
                pageRef={versoPageRef}
                fragments={baseLeftPage.fragments}
                annotationsByParagraph={annotationsByParagraph}
                currentUsername={auth.user?.username ?? null}
                showMarks={showMarks}
                pageNumber={baseLeftPage.pageNumber}
                onOpenAnnotations={onOpenAnnotations}
              />
              <div className="book-page-column">
                <p className="book-running-head">{book.title}</p>
                <div ref={bodyRef} className="book-page-body">
                  <span ref={probeRef} className="book-measure-probe" aria-hidden="true">
                    {PROBE_SAMPLE}
                  </span>
                  {baseLeftPage.pageNumber === 1 && (
                    <header className="chapter-opening">
                      <h1 className="chapter-opening-title">{chapter.title}</h1>
                      <p className="chapter-opening-author">{book.author}</p>
                    </header>
                  )}
                  {baseLeftPage.fragments.map((fragment) => (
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
                <footer className="book-page-folio">{baseLeftPage.pageNumber}</footer>
              </div>
            </section>

            <section
              ref={rectoPageRef}
              className="book-page book-page--recto"
              data-wear={rectoWear}
              aria-label={baseRightPage ? `Page ${baseRightPage.pageNumber}` : "Endleaf"}
            >
              <div className="book-page-column">
                <p className="book-running-head">{book.author}</p>
                {baseRightPage ? (
                  <>
                    <div className="book-page-body">
                      {baseRightPage.fragments.map((fragment) => (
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
                    <footer className="book-page-folio">{baseRightPage.pageNumber}</footer>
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
              {baseRightPage ? (
                <MarginNotes
                  pageRef={rectoPageRef}
                  fragments={baseRightPage.fragments}
                  annotationsByParagraph={annotationsByParagraph}
                  currentUsername={auth.user?.username ?? null}
                  showMarks={showMarks}
                  pageNumber={baseRightPage.pageNumber}
                  onOpenAnnotations={onOpenAnnotations}
                />
              ) : (
                <aside className="book-margin" aria-hidden="true" />
              )}
            </section>

                {leafTurn && (() => {
                  const frontFace =
                    leafTurn.dir === "next"
                      ? renderLeafFaceContent(leafTurn.fromSpread.right, "recto", "front")
                      : renderLeafFaceContent(leafTurn.fromSpread.left, "verso", "front");
                  const backFace =
                    leafTurn.dir === "next"
                      ? renderLeafFaceContent(leafTurn.toSpread.left, "verso", "back")
                      : renderLeafFaceContent(leafTurn.toSpread.right, "recto", "back");

                  return (
              <div
                key={leafTurn.seq}
                className={`book-leaf-stage book-leaf-stage--${leafTurn.dir}`}
                aria-hidden="true"
              >
                <div
                  className={`book-leaf-shadow book-leaf-shadow--under-${leafTurn.dir}`}
                />
                <div
                  className={`book-leaf-shadow book-leaf-shadow--over-${leafTurn.dir}`}
                />
                {renderLeafChain(0, leafTurn.dir, frontFace, backFace)}
              </div>
            );
          })()}
          </div>
        </main>

        <nav className="book-bottombar" aria-label="Book page navigation">
          <button
            type="button"
            className="nav-link book-nav-prev"
            onClick={() => navigateSpread(safeIndex - 1)}
            disabled={!hasPrevious}
          >
            <ChevronLeftIcon />
            <span>Previous</span>
          </button>

          <div className="book-progress">
            <span className="book-progress-label" aria-live="polite">
              {pageRangeLabel}
            </span>
            <div className="book-progress-track" aria-hidden="true">
              <div
                className="book-progress-fill"
                style={{ transform: `scaleX(${progressPercent / 100})` }}
              />
            </div>
          </div>

          <button
            type="button"
            className="nav-link book-nav-next"
            onClick={() => navigateSpread(safeIndex + 1)}
            disabled={!hasNext}
          >
            <span>Next</span>
            <ChevronRightIcon />
          </button>
        </nav>
      </div>
    );
  }
