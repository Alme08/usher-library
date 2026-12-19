import { test } from "node:test";
import assert from "node:assert/strict";

import type { Paragraph } from "../../lib/api/books.ts";
import {
  clearReadingPosition,
  loadReadingMode,
  loadReadingPosition,
  resolveAnchoredParagraphId,
  saveReadingMode,
  saveReadingPosition,
} from "./readingPosition.ts";
import type { StorageLike } from "./readingPosition.ts";

class MemoryStorage implements StorageLike {
  readonly store = new Map<string, string>();
  getItem(key: string): string | null {
    return this.store.get(key) ?? null;
  }
  setItem(key: string, value: string): void {
    this.store.set(key, value);
  }
  removeItem(key: string): void {
    this.store.delete(key);
  }
}

class ThrowingStorage implements StorageLike {
  getItem(): string | null {
    throw new Error("storage blocked");
  }
  setItem(): void {
    throw new Error("storage blocked");
  }
  removeItem(): void {
    throw new Error("storage blocked");
  }
}

test("reading mode persists valid values and degrades safely on corrupt or blocked storage", () => {
  const storage = new MemoryStorage();
  assert.equal(loadReadingMode(storage), "book");

  saveReadingMode("scroll", storage);
  assert.equal(loadReadingMode(storage), "scroll");

  storage.setItem("usher:reader:mode", "invalid-mode");
  assert.equal(loadReadingMode(storage), "book");

  const blocked = new ThrowingStorage();
  assert.equal(loadReadingMode(blocked), "book");
  assert.doesNotThrow(() => saveReadingMode("scroll", blocked));
});

test("reading position round-trips canonical fields and rejects malformed payloads", () => {
  const storage = new MemoryStorage();
  const slug = "the-fall-of-the-house-of-usher";
  assert.equal(loadReadingPosition(slug, storage), null);

  const saved = {
    bookVersionId: "v1-uuid",
    chapterNumber: 1,
    paragraphId: "p-12",
  };
  saveReadingPosition(slug, saved, storage);
  assert.deepEqual(loadReadingPosition(slug, storage), saved);

  clearReadingPosition(slug, storage);
  assert.equal(loadReadingPosition(slug, storage), null);

  storage.setItem(`usher:reader:position:${slug}`, "{corrupt-json");
  assert.equal(loadReadingPosition(slug, storage), null);

  storage.setItem(
    `usher:reader:position:${slug}`,
    JSON.stringify({ bookVersionId: "v1", chapterNumber: 0, paragraphId: "p-1" }),
  );
  assert.equal(loadReadingPosition(slug, storage), null);

  const blocked = new ThrowingStorage();
  assert.equal(loadReadingPosition(slug, blocked), null);
  assert.doesNotThrow(() => saveReadingPosition(slug, saved, blocked));
  assert.doesNotThrow(() => clearReadingPosition(slug, blocked));
});

test("resolveAnchoredParagraphId discards stale positions from another bookVersionId", () => {
  const paragraphs: Paragraph[] = [
    { id: "p-1", position: 1, text: "First" },
    { id: "p-2", position: 2, text: "Second" },
  ];

  assert.equal(
    resolveAnchoredParagraphId(
      { bookVersionId: "v1", chapterNumber: 1, paragraphId: "p-2" },
      "v1",
      1,
      paragraphs,
    ),
    "p-2",
  );

  // Version changed -> fall back to paragraph 1.
  assert.equal(
    resolveAnchoredParagraphId(
      { bookVersionId: "v1", chapterNumber: 1, paragraphId: "p-2" },
      "v2",
      1,
      paragraphs,
    ),
    "p-1",
  );

  // Paragraph ID missing -> fall back to paragraph 1.
  assert.equal(
    resolveAnchoredParagraphId(
      { bookVersionId: "v1", chapterNumber: 1, paragraphId: "p-99" },
      "v1",
      1,
      paragraphs,
    ),
    "p-1",
  );
});
