import { test } from "node:test";
import assert from "node:assert/strict";

import type { AnnotationItem } from "../../lib/api/annotations.ts";
import type { PageFragment } from "../reader/pagination.ts";
import { buildTextSegments, computeDensityLevel, selectPageMarginNotes } from "./segments.ts";

function makeAnn(
  id: string,
  start: number,
  end: number,
  options?: {
    kind?: "highlight" | "note";
    username?: string;
    inkSlug?: string;
    createdAt?: string;
    paragraphId?: string;
  },
): AnnotationItem {
  return {
    id,
    paragraph_id: options?.paragraphId ?? "p1",
    start_offset: start,
    end_offset: end,
    selected_text: "sample",
    kind: options?.kind ?? "highlight",
    body: options?.kind === "note" ? "A note" : null,
    created_at: options?.createdAt ?? "2026-12-21T12:00:00Z",
    updated_at: options?.createdAt ?? "2026-12-21T12:00:00Z",
    author: {
      username: options?.username ?? "reader",
      display_name: "Reader",
      handwriting_font: null,
      ink_style: options?.inkSlug
        ? {
            id: "ink-1",
            slug: options.inkSlug,
            display_name: options.inkSlug,
            asset_path: `/styles/ink/${options.inkSlug}`,
          }
        : null,
    },
  };
}

test("buildTextSegments preserves canonical text 1:1 and computes density by distinct readers", () => {
  const text = "During the whole of a dull, dark, and soundless day.";
  const annotations = [
    makeAnn("a1", 22, 32, { kind: "highlight", username: "roderick", inkSlug: "oxblood" }),
    makeAnn("a2", 28, 47, { kind: "note", username: "madeline", inkSlug: "prussian-blue" }),
  ];

  const segments = buildTextSegments(text, 0, annotations);
  assert.equal(segments.map((s) => s.text).join(""), text);
  assert.equal(segments.length, 5);

  assert.equal(segments[0]?.densityLevel, 0);
  assert.equal(segments[0]?.uniqueReaderCount, 0);

  assert.equal(segments[1]?.text, "dull, ");
  assert.equal(segments[1]?.densityLevel, 1);
  assert.equal(segments[1]?.uniqueReaderCount, 1);
  assert.equal(segments[1]?.primaryInkSlug, "oxblood");
  assert.equal(segments[1]?.hasNote, false);

  assert.equal(segments[2]?.text, "dark");
  assert.equal(segments[2]?.count, 2);
  assert.equal(segments[2]?.uniqueReaderCount, 2);
  assert.equal(segments[2]?.densityLevel, 2);
  assert.equal(segments[2]?.primaryInkSlug, null);
  assert.equal(segments[2]?.hasNote, true);

  assert.equal(segments[3]?.text, ", and soundless");
  assert.equal(segments[3]?.primaryInkSlug, "prussian-blue");
  assert.equal(segments[3]?.hasNote, true);
});

test("buildTextSegments prevents self-overlap from inflating collective density beyond level 1", () => {
  const text = "During the whole of a dull, dark, and soundless day.";
  const annotations = [
    makeAnn("a1", 0, 20, { username: "roderick" }),
    makeAnn("a2", 5, 25, { username: "roderick" }),
    makeAnn("a3", 10, 30, { username: "roderick" }),
  ];

  const segments = buildTextSegments(text, 0, annotations);
  const overlap = segments.find((s) => s.count === 3);
  assert.ok(overlap);
  assert.equal(overlap.uniqueReaderCount, 1);
  assert.equal(overlap.densityLevel, 1);
});

test("buildTextSegments clips cleanly to a Book Mode paragraph slice with non-zero startOffset", () => {
  const full = "0123456789abcdefghij";
  const slice = full.slice(10, 20);
  const ann = makeAnn("a1", 5, 15, { kind: "note", inkSlug: "forest-gall" });

  const segments = buildTextSegments(slice, 10, [ann]);
  assert.equal(segments.map((s) => s.text).join(""), slice);
  assert.equal(segments.length, 2);
  assert.equal(segments[0]?.startOffset, 10);
  assert.equal(segments[0]?.endOffset, 15);
  assert.equal(segments[0]?.text, "abcde");
  assert.equal(segments[0]?.primaryInkSlug, "forest-gall");
  assert.equal(segments[1]?.densityLevel, 0);
});

test("computeDensityLevel maps unique reader counts to 3 collective tiers", () => {
  assert.equal(computeDensityLevel(0), 0);
  assert.equal(computeDensityLevel(1), 1);
  assert.equal(computeDensityLevel(2), 2);
  assert.equal(computeDensityLevel(3), 2);
  assert.equal(computeDensityLevel(4), 3);
  assert.equal(computeDensityLevel(25), 3);
});

test("selectPageMarginNotes prioritizes current reader notes then recency and caps at 2", () => {
  const fragments: PageFragment[] = [
    {
      paragraph: { id: "p1", position: 1, text: "Hello world from Usher." },
      startOffset: 0,
      endOffset: 23,
    },
  ];
  const byP = new Map<string, readonly AnnotationItem[]>([
    [
      "p1",
      [
        makeAnn("h1", 0, 5, { kind: "highlight" }),
        makeAnn("n-old", 0, 5, {
          kind: "note",
          username: "other1",
          createdAt: "2026-12-20T10:00:00Z",
        }),
        makeAnn("n-new", 6, 11, {
          kind: "note",
          username: "other2",
          createdAt: "2026-12-21T15:00:00Z",
        }),
        makeAnn("n-mine", 12, 16, {
          kind: "note",
          username: "roderick",
          createdAt: "2026-12-19T08:00:00Z",
        }),
      ],
    ],
  ]);

  const result = selectPageMarginNotes(fragments, byP, "roderick", 2);
  assert.deepEqual(
    result.visibleNotes.map((n) => n.id),
    ["n-mine", "n-new"],
  );
  assert.equal(result.overflowCount, 1);
  assert.equal(result.allPageNotes.length, 3);
});
