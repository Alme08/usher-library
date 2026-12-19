/**
 * Typed HTTP client for the public `/api/v1/books` reading surface.
 *
 * Uses relative `/api/v1/...` paths so development (Vite proxy) and production
 * (Caddy reverse proxy) behave identically under same-origin semantics.
 * Immutable published responses are cached in memory for the current session;
 * failures are never cached so explicit user retries always reach the server.
 */

export interface VersionSummary {
  readonly id: string;
  readonly version_number: number;
  readonly content_hash: string;
  readonly published_at: string;
}

export interface BookSummary {
  readonly id: string;
  readonly slug: string;
  readonly title: string;
  readonly author: string;
  readonly source_name: string;
  readonly source_url: string;
  readonly license: string;
  readonly active_version: VersionSummary;
}

export interface BookListResponse {
  readonly books: readonly BookSummary[];
}

export interface ChapterSummary {
  readonly id: string;
  readonly chapter_number: number;
  readonly title: string;
  readonly position: number;
  readonly paragraph_count: number;
}

export interface BookDetail extends BookSummary {
  readonly chapters: readonly ChapterSummary[];
}

export interface Paragraph {
  readonly id: string;
  readonly position: number;
  readonly text: string;
}

export interface ChapterDetail {
  readonly book_slug: string;
  readonly book_version_id: string;
  readonly id: string;
  readonly chapter_number: number;
  readonly title: string;
  readonly position: number;
  readonly paragraphs: readonly Paragraph[];
}

interface ApiErrorPayload {
  readonly error?: {
    readonly code?: unknown;
    readonly message?: unknown;
  };
}

export class BooksApiError extends Error {
  readonly status: number | null;
  readonly code: string;

  constructor(message: string, options: { status: number | null; code: string }) {
    super(message);
    this.name = "BooksApiError";
    this.status = options.status;
    this.code = options.code;
  }
}

export interface RequestOptions {
  readonly bypassCache?: boolean;
  readonly signal?: AbortSignal;
}

export interface BooksApiClient {
  listBooks(options?: RequestOptions): Promise<readonly BookSummary[]>;
  getBook(slug: string, options?: RequestOptions): Promise<BookDetail>;
  getChapter(
    slug: string,
    chapterNumber: number,
    options?: RequestOptions,
  ): Promise<ChapterDetail>;
  clearCache(): void;
}

function isAbortError(error: unknown): boolean {
  return (
    (error instanceof DOMException && error.name === "AbortError") ||
    (error instanceof Error && error.name === "AbortError")
  );
}

async function parseErrorEnvelope(response: Response): Promise<BooksApiError> {
  let code = response.status === 404 ? "not_found" : "http_error";
  let message = `Request failed with status ${response.status}.`;

  try {
    const body = (await response.json()) as ApiErrorPayload;
    if (body && typeof body === "object" && body.error && typeof body.error === "object") {
      if (typeof body.error.code === "string" && body.error.code.length > 0) {
        code = body.error.code;
      }
      if (typeof body.error.message === "string" && body.error.message.length > 0) {
        message = body.error.message;
      }
    }
  } catch {
    // Non-JSON error bodies (e.g. proxy gateway errors) fall back to status defaults.
  }

  return new BooksApiError(message, { status: response.status, code });
}

export function createBooksApiClient(options?: {
  fetchFn?: typeof fetch;
  baseUrl?: string;
}): BooksApiClient {
  const fetchImpl = options?.fetchFn ?? ((...args: Parameters<typeof fetch>) => fetch(...args));
  const baseUrl = (options?.baseUrl ?? "").replace(/\/$/, "");

  let catalogCache: readonly BookSummary[] | null = null;
  const bookCache = new Map<string, BookDetail>();
  const chapterCache = new Map<string, ChapterDetail>();

  async function requestJson<T>(path: string, signal?: AbortSignal): Promise<T> {
    let response: Response;
    try {
      response = await fetchImpl(`${baseUrl}${path}`, {
        method: "GET",
        headers: { Accept: "application/json" },
        signal,
      });
    } catch (error: unknown) {
      if (isAbortError(error)) {
        throw error;
      }
      throw new BooksApiError("Unable to reach the reading service. Check your connection.", {
        status: null,
        code: "network_error",
      });
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }

    try {
      return (await response.json()) as T;
    } catch {
      throw new BooksApiError("Received an unreadable response from the reading service.", {
        status: response.status,
        code: "invalid_response",
      });
    }
  }

  return {
    async listBooks(reqOptions?: RequestOptions): Promise<readonly BookSummary[]> {
      if (!reqOptions?.bypassCache && catalogCache !== null) {
        return catalogCache;
      }
      const data = await requestJson<BookListResponse>("/api/v1/books", reqOptions?.signal);
      catalogCache = data.books;
      return data.books;
    },

    async getBook(slug: string, reqOptions?: RequestOptions): Promise<BookDetail> {
      if (!reqOptions?.bypassCache) {
        const cached = bookCache.get(slug);
        if (cached !== undefined) {
          return cached;
        }
      }
      const encoded = encodeURIComponent(slug);
      const detail = await requestJson<BookDetail>(
        `/api/v1/books/${encoded}`,
        reqOptions?.signal,
      );
      bookCache.set(slug, detail);
      return detail;
    },

    async getChapter(
      slug: string,
      chapterNumber: number,
      reqOptions?: RequestOptions,
    ): Promise<ChapterDetail> {
      const key = `${slug}:${chapterNumber}`;
      if (!reqOptions?.bypassCache) {
        const cached = chapterCache.get(key);
        if (cached !== undefined) {
          return cached;
        }
      }
      const encoded = encodeURIComponent(slug);
      const chapter = await requestJson<ChapterDetail>(
        `/api/v1/books/${encoded}/chapters/${chapterNumber}`,
        reqOptions?.signal,
      );
      chapterCache.set(key, chapter);
      return chapter;
    },

    clearCache(): void {
      catalogCache = null;
      bookCache.clear();
      chapterCache.clear();
    },
  };
}

export const booksApi: BooksApiClient = createBooksApiClient();
