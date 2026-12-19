import { test } from "node:test";
import assert from "node:assert/strict";

import { BooksApiError, createBooksApiClient } from "./books.ts";
import type { BookDetail, BookSummary, ChapterDetail } from "./books.ts";

const sampleBook: BookSummary = {
  id: "11111111-1111-1111-1111-111111111111",
  slug: "the-fall-of-the-house-of-usher",
  title: "The Fall of the House of Usher",
  author: "Edgar Allan Poe",
  source_name: "Project Gutenberg",
  source_url: "https://www.gutenberg.org/ebooks/932",
  license: "Public Domain",
  active_version: {
    id: "22222222-2222-2222-2222-222222222222",
    version_number: 1,
    content_hash: "a".repeat(64),
    published_at: "2026-12-13T20:00:00Z",
  },
};

const sampleBookDetail: BookDetail = {
  ...sampleBook,
  chapters: [
    {
      id: "33333333-3333-3333-3333-333333333333",
      chapter_number: 1,
      title: "The Fall of the House of Usher",
      position: 1,
      paragraph_count: 2,
    },
  ],
};

const sampleChapter: ChapterDetail = {
  book_slug: sampleBook.slug,
  book_version_id: sampleBook.active_version.id,
  id: "33333333-3333-3333-3333-333333333333",
  chapter_number: 1,
  title: "The Fall of the House of Usher",
  position: 1,
  paragraphs: [
    { id: "44444444-4444-4444-4444-444444444444", position: 1, text: "Epigraph\nDE BERANGER." },
    { id: "55555555-5555-5555-5555-555555555555", position: 2, text: "During the whole of a dull day." },
  ],
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

test("listBooks, getBook, and getChapter fetch relative /api/v1 URLs and cache in memory", async () => {
  const calls: string[] = [];
  const fakeFetch: typeof fetch = async (input) => {
    const url = String(input);
    calls.push(url);
    if (url === "/api/v1/books") return jsonResponse({ books: [sampleBook] });
    if (url === `/api/v1/books/${sampleBook.slug}`) return jsonResponse(sampleBookDetail);
    if (url === `/api/v1/books/${sampleBook.slug}/chapters/1`) return jsonResponse(sampleChapter);
    return jsonResponse({ error: { code: "not_found", message: "Missing" } }, 404);
  };

  const client = createBooksApiClient({ fetchFn: fakeFetch });

  const books = await client.listBooks();
  assert.equal(books.length, 1);
  assert.equal(books[0]?.slug, sampleBook.slug);

  // Second call hits in-memory cache.
  const cachedBooks = await client.listBooks();
  assert.equal(cachedBooks.length, 1);
  assert.deepEqual(calls, ["/api/v1/books"]);

  const detail = await client.getBook(sampleBook.slug);
  assert.equal(detail.chapters[0]?.paragraph_count, 2);
  await client.getBook(sampleBook.slug);

  const chapter = await client.getChapter(sampleBook.slug, 1);
  assert.equal(chapter.paragraphs.length, 2);
  await client.getChapter(sampleBook.slug, 1);

  assert.deepEqual(calls, [
    "/api/v1/books",
    `/api/v1/books/${sampleBook.slug}`,
    `/api/v1/books/${sampleBook.slug}/chapters/1`,
  ]);

  // bypassCache forces a fresh fetch.
  await client.listBooks({ bypassCache: true });
  assert.equal(calls.length, 4);
});

test("structured 404 and 503 error envelopes surface as BooksApiError and are not cached", async () => {
  let attempts = 0;
  const fakeFetch: typeof fetch = async () => {
    attempts += 1;
    if (attempts === 1) {
      return jsonResponse(
        { error: { code: "book_not_found", message: "Book 'missing' was not found." } },
        404,
      );
    }
    return jsonResponse(
      {
        error: {
          code: "service_unavailable",
          message: "The reading service is temporarily unavailable.",
        },
      },
      503,
    );
  };

  const client = createBooksApiClient({ fetchFn: fakeFetch });

  await assert.rejects(
    () => client.getBook("missing"),
    (err: unknown) => {
      assert.ok(err instanceof BooksApiError);
      assert.equal(err.status, 404);
      assert.equal(err.code, "book_not_found");
      return true;
    },
  );

  await assert.rejects(
    () => client.getBook("missing"),
    (err: unknown) => {
      assert.ok(err instanceof BooksApiError);
      assert.equal(err.status, 503);
      assert.equal(err.code, "service_unavailable");
      return true;
    },
  );
  assert.equal(attempts, 2);
});

test("network errors wrap cleanly while AbortError passes through unchanged", async () => {
  const failingClient = createBooksApiClient({
    fetchFn: async () => {
      throw new TypeError("Failed to fetch");
    },
  });

  await assert.rejects(
    () => failingClient.listBooks(),
    (err: unknown) => {
      assert.ok(err instanceof BooksApiError);
      assert.equal(err.status, null);
      assert.equal(err.code, "network_error");
      return true;
    },
  );

  const abortError = new DOMException("Aborted", "AbortError");
  const abortingClient = createBooksApiClient({
    fetchFn: async () => {
      throw abortError;
    },
  });

  await assert.rejects(
    () => abortingClient.listBooks(),
    (err: unknown) => err === abortError,
  );
});
