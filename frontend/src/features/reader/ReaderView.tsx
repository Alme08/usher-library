import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { JSX, MouseEvent } from "react";

import { appInfo } from "../../appInfo.ts";
import type { AnnotationItem } from "../../lib/api/annotations.ts";
import { BooksApiError, booksApi } from "../../lib/api/books.ts";
import type { BookDetail, ChapterDetail } from "../../lib/api/books.ts";
import { buildBookPath, buildLibraryPath } from "../../lib/routing.ts";
import { AnnotationDrawer } from "../annotations/AnnotationDrawer.tsx";
import { AnnotationToolbar } from "../annotations/AnnotationToolbar.tsx";
import { useChapterAnnotations } from "../annotations/useChapterAnnotations.ts";
import type { AuthState } from "../auth/useAuth.ts";
import { BookSpread } from "./BookSpread.tsx";
import { ScrollReader } from "./ScrollReader.tsx";
import {
  findSpreadIndexForParagraph,
  getAnchorForSpread,
  groupPagesIntoSpreads,
  paginateParagraphs,
} from "./pagination.ts";
import type { ReaderPage } from "./pagination.ts";
import {
  loadReadingMode,
  loadReadingPosition,
  resolveAnchoredParagraphId,
  saveReadingMode,
  saveReadingPosition,
} from "./readingPosition.ts";
import type { ReadingMode } from "./readingPosition.ts";

interface ReaderViewProps {
  readonly slug: string;
  readonly auth: AuthState;
  readonly onNavigate: (path: string) => void;
}

type ReaderLoadState =
  | { readonly kind: "loading" }
  | { readonly kind: "not_found"; readonly message: string }
  | { readonly kind: "error"; readonly message: string }
  | {
      readonly kind: "ready";
      readonly book: BookDetail;
      readonly chapter: ChapterDetail;
    };

const DESKTOP_MEDIA_QUERY = "(min-width: 1024px)";

function readIsDesktop(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return true;
  }
  return window.matchMedia(DESKTOP_MEDIA_QUERY).matches;
}

export function ReaderView({ slug, auth, onNavigate }: ReaderViewProps): JSX.Element {
  const [state, setState] = useState<ReaderLoadState>({ kind: "loading" });
  const [retryToken, setRetryToken] = useState(0);
  const [isDesktop, setIsDesktop] = useState<boolean>(readIsDesktop);
  const [preferredMode, setPreferredMode] = useState<ReadingMode>(() => loadReadingMode());
  const [anchorParagraphId, setAnchorParagraphId] = useState<string | null>(null);
  const [anchorOffset, setAnchorOffset] = useState<number>(0);
  const scrollAnchorRef = useRef<string | null>(null);
  const [drawerState, setDrawerState] = useState<{
    readonly title: string;
    readonly annotationIds: readonly string[];
  } | null>(null);
  const [measuredPages, setMeasuredPages] = useState<{
    readonly chapterId: string;
    readonly pages: readonly ReaderPage[];
  } | null>(null);

  const handlePagesMeasured = useCallback((chapterId: string, nextPages: readonly ReaderPage[]) => {
    setMeasuredPages({ chapterId, pages: nextPages });
  }, []);

  useEffect(() => {
    if (state.kind === "ready") {
      document.title = `${state.book.title} — ${appInfo.name}`;
    } else if (state.kind === "not_found") {
      document.title = `Book not found — ${appInfo.name}`;
    } else {
      document.title = appInfo.name;
    }
  }, [state]);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return;
    }
    const media = window.matchMedia(DESKTOP_MEDIA_QUERY);
    const update = (): void => setIsDesktop(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  useEffect(() => {
    const controller = new AbortController();

    async function load(): Promise<void> {
      setState({ kind: "loading" });
      try {
        const bypassCache = retryToken > 0;
        const book = await booksApi.getBook(slug, { bypassCache, signal: controller.signal });
        const firstChapter = book.chapters[0];
        if (!firstChapter) {
          throw new BooksApiError("This edition contains no chapters yet.", {
            status: 404,
            code: "chapter_not_found",
          });
        }
        const chapter = await booksApi.getChapter(slug, firstChapter.chapter_number, {
          bypassCache,
          signal: controller.signal,
        });
        if (controller.signal.aborted) {
          return;
        }
        const saved = loadReadingPosition(slug);
        const resolvedId = resolveAnchoredParagraphId(
          saved,
          chapter.book_version_id,
          chapter.chapter_number,
          chapter.paragraphs,
        );
        setAnchorParagraphId(resolvedId);
        setAnchorOffset(0);
        scrollAnchorRef.current = resolvedId;
        setState({ kind: "ready", book, chapter });
      } catch (error: unknown) {
        if (controller.signal.aborted) {
          return;
        }
        if (error instanceof BooksApiError && error.status === 404) {
          setState({ kind: "not_found", message: error.message });
          return;
        }
        const message =
          error instanceof BooksApiError
            ? error.message
            : "Unable to load this book right now.";
        setState({ kind: "error", message });
      }
    }

    void load();
    return () => controller.abort();
  }, [retryToken, slug]);

  const effectiveMode: ReadingMode = isDesktop ? preferredMode : "scroll";

  // Skip Book Mode pagination while Scroll Mode is active (especially on mobile).
  // Prefer exact DOM-measured pages once BookSpread measures the live viewport,
  // falling back to the pure heuristic paginator on first paint.
  const pages = useMemo(() => {
    if (state.kind !== "ready" || effectiveMode !== "book") {
      return [];
    }
    if (measuredPages && measuredPages.chapterId === state.chapter.id) {
      return measuredPages.pages;
    }
    return paginateParagraphs(state.chapter.paragraphs);
  }, [effectiveMode, measuredPages, state]);

  const spreads = useMemo(() => groupPagesIntoSpreads(pages), [pages]);

  const activeSpreadIndex = useMemo(() => {
    if (effectiveMode !== "book" || !anchorParagraphId) {
      return 0;
    }
    return findSpreadIndexForParagraph(spreads, anchorParagraphId, anchorOffset);
  }, [anchorOffset, anchorParagraphId, effectiveMode, spreads]);

  const activeBookVersionId = state.kind === "ready" ? state.chapter.book_version_id : null;
  const activeChapterNumber = state.kind === "ready" ? state.chapter.chapter_number : null;

  const chapterAnnotations = useChapterAnnotations(
    state.kind === "ready" ? state.book.slug : null,
    activeChapterNumber,
  );

  const openDrawerByIds = useCallback((annotationIds: readonly string[], title: string) => {
    if (annotationIds.length === 0) {
      return;
    }
    setDrawerState({ title, annotationIds });
  }, []);

  const openDrawerWithItems = useCallback(
    (items: readonly AnnotationItem[], title: string) => {
      openDrawerByIds(
        items.map((item) => item.id),
        title,
      );
    },
    [openDrawerByIds],
  );

  const drawerAnnotations = useMemo(() => {
    if (!drawerState) {
      return [];
    }
    const idSet = new Set(drawerState.annotationIds);
    return chapterAnnotations.annotations.filter((item) => idSet.has(item.id));
  }, [chapterAnnotations.annotations, drawerState]);

  const persistBookPosition = useCallback(
    (paragraphId: string, offset: number) => {
      if (!activeBookVersionId || activeChapterNumber === null) {
        return;
      }
      setAnchorParagraphId(paragraphId);
      setAnchorOffset(offset);
      scrollAnchorRef.current = paragraphId;
      saveReadingPosition(slug, {
        bookVersionId: activeBookVersionId,
        chapterNumber: activeChapterNumber,
        paragraphId,
      });
    },
    [activeBookVersionId, activeChapterNumber, slug],
  );

  // Persist Scroll Mode progress via ref without triggering React re-renders on scroll.
  const handleScrollParagraphChange = useCallback(
    (paragraphId: string) => {
      if (!activeBookVersionId || activeChapterNumber === null) {
        return;
      }
      if (scrollAnchorRef.current === paragraphId) {
        return;
      }
      scrollAnchorRef.current = paragraphId;
      saveReadingPosition(slug, {
        bookVersionId: activeBookVersionId,
        chapterNumber: activeChapterNumber,
        paragraphId,
      });
    },
    [activeBookVersionId, activeChapterNumber, slug],
  );

  const handleSpreadChange = useCallback(
    (nextIndex: number) => {
      const clamped = Math.min(Math.max(nextIndex, 0), Math.max(spreads.length - 1, 0));
      const nextAnchor = getAnchorForSpread(spreads[clamped]);
      if (nextAnchor) {
        persistBookPosition(nextAnchor.paragraphId, nextAnchor.offset);
      }
    },
    [persistBookPosition, spreads],
  );

  const handleModeChange = useCallback((nextMode: ReadingMode) => {
    if (nextMode === "book" && scrollAnchorRef.current) {
      setAnchorParagraphId(scrollAnchorRef.current);
      setAnchorOffset(0);
    }
    setPreferredMode(nextMode);
    saveReadingMode(nextMode);
  }, []);

  function handleLibraryLink(event: MouseEvent<HTMLAnchorElement>): void {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
      return;
    }
    event.preventDefault();
    onNavigate(buildLibraryPath());
  }

  if (state.kind === "loading") {
    return (
      <div className="status-panel">
        <div className="status-sheet" role="status" aria-live="polite">
          <h1>Opening book</h1>
          <p>Loading the canonical edition.</p>
        </div>
      </div>
    );
  }

  if (state.kind === "not_found") {
    return (
      <div className="status-panel">
        <div className="status-sheet">
          <h1>Book not found</h1>
          <p>{state.message}</p>
          <div className="status-actions">
            <a
              href={buildLibraryPath()}
              className="editorial-button"
              onClick={handleLibraryLink}
            >
              Return to library
            </a>
          </div>
        </div>
      </div>
    );
  }

  if (state.kind === "error") {
    return (
      <div className="status-panel">
        <div className="status-sheet" role="alert">
          <h1>Unable to load this book</h1>
          <p>{state.message}</p>
          <div className="status-actions">
            <button
              type="button"
              className="editorial-button"
              onClick={() => setRetryToken((count) => count + 1)}
            >
              Retry
            </button>
            <a
              href={buildLibraryPath()}
              className="ghost-control ghost-control--paper"
              onClick={handleLibraryLink}
            >
              Library
            </a>
          </div>
        </div>
      </div>
    );
  }

  const bookPath = buildBookPath(state.book.slug);

  return (
    <>
      {effectiveMode === "book" ? (
        <BookSpread
          book={state.book}
          chapter={state.chapter}
          spreads={spreads}
          totalPages={pages.length}
          spreadIndex={activeSpreadIndex}
          auth={auth}
          annotationsByParagraph={chapterAnnotations.annotationsByParagraph}
          showMarks={chapterAnnotations.showMarks}
          onToggleShowMarks={chapterAnnotations.toggleShowMarks}
          onSelectAnnotationIds={openDrawerByIds}
          onOpenAnnotations={openDrawerWithItems}
          onSpreadChange={handleSpreadChange}
          onPagesMeasured={handlePagesMeasured}
          onSwitchToScroll={() => handleModeChange("scroll")}
          onNavigate={onNavigate}
        />
      ) : (
        <ScrollReader
          key={`${state.chapter.id}:scroll`}
          book={state.book}
          chapter={state.chapter}
          initialParagraphId={anchorParagraphId}
          canUseBookMode={isDesktop}
          auth={auth}
          annotationsByParagraph={chapterAnnotations.annotationsByParagraph}
          showMarks={chapterAnnotations.showMarks}
          onToggleShowMarks={chapterAnnotations.toggleShowMarks}
          onSelectAnnotationIds={openDrawerByIds}
          onOpenAnnotations={openDrawerWithItems}
          onVisibleParagraphChange={handleScrollParagraphChange}
          onSwitchToBook={() => handleModeChange("book")}
          onNavigate={onNavigate}
        />
      )}

      <AnnotationToolbar
        auth={auth}
        returnTo={bookPath}
        onCreateHighlight={chapterAnnotations.createHighlight}
        onCreateNote={chapterAnnotations.createNote}
      />

      {drawerState && (
        <AnnotationDrawer
          title={drawerState.title}
          annotations={drawerAnnotations}
          auth={auth}
          returnTo={bookPath}
          onClose={() => setDrawerState(null)}
          onUpdateNote={chapterAnnotations.updateNote}
          onDeleteAnnotation={chapterAnnotations.deleteAnnotation}
          onCommentCountChange={chapterAnnotations.setAnnotationCommentCount}
        />
      )}
    </>
  );
}
