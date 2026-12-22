import { useEffect, useRef } from "react";
import type { JSX, MouseEvent } from "react";

import type { BookDetail, ChapterDetail } from "../../lib/api/books.ts";
import { buildBookPath, buildLibraryPath } from "../../lib/routing.ts";
import { AuthControls } from "../auth/AuthControls.tsx";
import type { AuthState } from "../auth/useAuth.ts";
import { ParagraphBlock } from "./ParagraphBlock.tsx";

interface ScrollReaderProps {
  readonly book: BookDetail;
  readonly chapter: ChapterDetail;
  readonly initialParagraphId: string | null;
  readonly canUseBookMode: boolean;
  readonly auth: AuthState;
  readonly onVisibleParagraphChange: (paragraphId: string) => void;
  readonly onSwitchToBook: () => void;
  readonly onNavigate: (path: string) => void;
}

export function ScrollReader({
  book,
  chapter,
  initialParagraphId,
  canUseBookMode,
  auth,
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
            className="ghost-control ghost-control--paper"
            onClick={handleBackToLibrary}
          >
            Library
          </a>
          <p className="scroll-topbar-title">{book.title}</p>
          <div className="scroll-topbar-actions">
            {canUseBookMode && (
              <button
                type="button"
                className="ghost-control ghost-control--paper"
                onClick={onSwitchToBook}
              >
                Book mode
              </button>
            )}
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
            <ParagraphBlock key={paragraph.id} paragraph={paragraph} />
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
