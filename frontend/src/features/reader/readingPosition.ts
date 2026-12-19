/**
 * Safe browser persistence for non-sensitive reader preferences and canonical
 * Reading Position (`bookVersionId`, `chapterNumber`, `paragraphId`).
 *
 * Visual page numbers and scroll pixels are never persisted so resizing the
 * viewport or switching between Book Mode and Scroll Mode stays anchored to
 * the canonical text. All storage calls degrade gracefully when storage is
 * unavailable or contains malformed data.
 */

import type { Paragraph } from "../../lib/api/books.ts";

export type ReadingMode = "book" | "scroll";

export interface ReadingPosition {
  readonly bookVersionId: string;
  readonly chapterNumber: number;
  readonly paragraphId: string;
}

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

const MODE_STORAGE_KEY = "usher:reader:mode";
const POSITION_KEY_PREFIX = "usher:reader:position:";

function resolveStorage(explicit?: StorageLike | null): StorageLike | null {
  if (explicit !== undefined) {
    return explicit;
  }
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      return window.localStorage;
    }
  } catch {
    return null;
  }
  return null;
}

function positionKey(slug: string): string {
  return `${POSITION_KEY_PREFIX}${slug}`;
}

export function loadReadingMode(storage?: StorageLike | null): ReadingMode {
  const target = resolveStorage(storage);
  if (!target) {
    return "book";
  }
  try {
    const raw = target.getItem(MODE_STORAGE_KEY);
    return raw === "scroll" ? "scroll" : "book";
  } catch {
    return "book";
  }
}

export function saveReadingMode(mode: ReadingMode, storage?: StorageLike | null): void {
  const target = resolveStorage(storage);
  if (!target) {
    return;
  }
  try {
    target.setItem(MODE_STORAGE_KEY, mode);
  } catch {
    // Ignore quota or privacy-mode storage errors.
  }
}

export function loadReadingPosition(
  slug: string,
  storage?: StorageLike | null,
): ReadingPosition | null {
  const target = resolveStorage(storage);
  if (!target) {
    return null;
  }
  try {
    const raw = target.getItem(positionKey(slug));
    if (!raw) {
      return null;
    }
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") {
      return null;
    }
    const candidate = parsed as Record<string, unknown>;
    const { bookVersionId, chapterNumber, paragraphId } = candidate;
    if (
      typeof bookVersionId !== "string" ||
      bookVersionId.length === 0 ||
      typeof chapterNumber !== "number" ||
      !Number.isInteger(chapterNumber) ||
      chapterNumber < 1 ||
      typeof paragraphId !== "string" ||
      paragraphId.length === 0
    ) {
      return null;
    }
    return { bookVersionId, chapterNumber, paragraphId };
  } catch {
    return null;
  }
}

export function saveReadingPosition(
  slug: string,
  position: ReadingPosition,
  storage?: StorageLike | null,
): void {
  const target = resolveStorage(storage);
  if (!target) {
    return;
  }
  try {
    target.setItem(positionKey(slug), JSON.stringify(position));
  } catch {
    // Ignore quota or privacy-mode storage errors.
  }
}

export function clearReadingPosition(slug: string, storage?: StorageLike | null): void {
  const target = resolveStorage(storage);
  if (!target) {
    return;
  }
  try {
    target.removeItem(positionKey(slug));
  } catch {
    // Ignore storage removal errors.
  }
}

export function resolveAnchoredParagraphId(
  saved: ReadingPosition | null,
  bookVersionId: string,
  chapterNumber: number,
  paragraphs: readonly Paragraph[],
): string | null {
  if (paragraphs.length === 0) {
    return null;
  }
  if (
    saved !== null &&
    saved.bookVersionId === bookVersionId &&
    saved.chapterNumber === chapterNumber &&
    paragraphs.some((p) => p.id === saved.paragraphId)
  ) {
    return saved.paragraphId;
  }
  return paragraphs[0]?.id ?? null;
}
