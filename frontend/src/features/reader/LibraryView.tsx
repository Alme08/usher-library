import { useEffect, useMemo, useState } from "react";
import type { JSX, MouseEvent } from "react";

import { appInfo } from "../../appInfo.ts";
import { AuthControls } from "../auth/AuthControls.tsx";
import type { AuthState } from "../auth/useAuth.ts";
import { BooksApiError, booksApi } from "../../lib/api/books.ts";
import type { BookSummary } from "../../lib/api/books.ts";
import { buildBookPath, buildLibraryPath } from "../../lib/routing.ts";
import { loadReadingPosition } from "./readingPosition.ts";

interface LibraryViewProps {
  readonly auth: AuthState;
  readonly onNavigate: (path: string) => void;
}

type LoadState =
  | { readonly kind: "loading" }
  | { readonly kind: "ready"; readonly books: readonly BookSummary[] }
  | { readonly kind: "error"; readonly message: string };

export function LibraryView({ auth, onNavigate }: LibraryViewProps): JSX.Element {
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [retryToken, setRetryToken] = useState(0);

  useEffect(() => {
    document.title = appInfo.name;
  }, []);

  useEffect(() => {
    const controller = new AbortController();

    async function load(): Promise<void> {
      setState({ kind: "loading" });
      try {
        const books = await booksApi.listBooks({
          bypassCache: retryToken > 0,
          signal: controller.signal,
        });
        if (!controller.signal.aborted) {
          setState({ kind: "ready", books });
        }
      } catch (error: unknown) {
        if (controller.signal.aborted) {
          return;
        }
        const message =
          error instanceof BooksApiError
            ? error.message
            : "Unable to load the library catalog.";
        setState({ kind: "error", message });
      }
    }

    void load();
    return () => controller.abort();
  }, [retryToken]);

  const progressBySlug = useMemo(() => {
    if (state.kind !== "ready") {
      return new Map<string, boolean>();
    }
    const map = new Map<string, boolean>();
    for (const book of state.books) {
      const saved = loadReadingPosition(book.slug);
      map.set(book.slug, saved !== null && saved.bookVersionId === book.active_version.id);
    }
    return map;
  }, [state]);

  function handlePreloadBook(slug: string): void {
    void booksApi.getBook(slug).catch(() => undefined);
    void booksApi.getChapter(slug, 1).catch(() => undefined);
  }

  function handleOpenBook(event: MouseEvent<HTMLAnchorElement>, slug: string): void {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
      return;
    }
    event.preventDefault();
    onNavigate(buildBookPath(slug));
  }

  return (
    <div className="library-room">
      <a href="#library-content" className="skip-link">
        Skip to books
      </a>
      <header className="library-header">
        <div className="library-brand">
          <h1 className="library-wordmark">{appInfo.name}</h1>
          <p className="library-tagline">{appInfo.tagline}</p>
        </div>
        <AuthControls
          auth={auth}
          returnTo={buildLibraryPath()}
          surface="desk"
          onNavigate={onNavigate}
        />
      </header>

      <main id="library-content" className="library-main">
        {state.kind === "loading" && (
          <div className="status-sheet" role="status" aria-live="polite">
            <h1>Opening the reading room</h1>
            <p>Preparing the published edition.</p>
          </div>
        )}

        {state.kind === "error" && (
          <div className="status-sheet" role="alert">
            <h1>Unable to open the library</h1>
            <p>{state.message}</p>
            <div className="status-actions">
              <button
                type="button"
                className="editorial-button"
                onClick={() => setRetryToken((count) => count + 1)}
              >
                Retry
              </button>
            </div>
          </div>
        )}

        {state.kind === "ready" && state.books.length === 0 && (
          <div className="status-sheet">
            <h1>No published editions yet</h1>
            <p>The library shelf is currently empty.</p>
          </div>
        )}

        {state.kind === "ready" && state.books.length > 0 && (
          <ul className="volume-list" aria-label="Published books">
            {state.books.map((book) => {
              const hasProgress = progressBySlug.get(book.slug) ?? false;
              const bookHref = buildBookPath(book.slug);

              return (
                <li key={book.id} className="volume-sheet">
                  <div className="volume-frame">
                    <p className="volume-author">{book.author}</p>
                    <h2 className="volume-title">{book.title}</h2>
                    <hr className="volume-rule" />
                    <p className="volume-provenance">
                      Canonical text from {book.source_name}. Edition {book.active_version.version_number}.
                    </p>
                    <div className="volume-actions">
                      <a
                        href={bookHref}
                        className="editorial-button"
                        onMouseEnter={() => handlePreloadBook(book.slug)}
                        onFocus={() => handlePreloadBook(book.slug)}
                        onClick={(event) => handleOpenBook(event, book.slug)}
                      >
                        {hasProgress ? "Continue reading" : "Open book"}
                      </a>
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </main>
    </div>
  );
}
