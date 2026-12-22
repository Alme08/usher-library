import { test } from "node:test";
import assert from "node:assert/strict";

import { normalizeSliceSelection } from "./selection.ts";

test("normalizeSliceSelection trims edge whitespace and preserves canonical UTF-16 offsets", () => {
  const slice = "  dull, dark, and soundless  ";
  const result = normalizeSliceSelection(slice, 20, 0, slice.length);
  assert.deepEqual(result, {
    startOffset: 22,
    endOffset: 47,
    selectedText: "dull, dark, and soundless",
  });
});

test("normalizeSliceSelection handles reversed bounds and astral UTF-16 pairs", () => {
  const slice = "Hi 😀 Usher";
  // "😀" occupies local UTF-16 [3, 5).
  const result = normalizeSliceSelection(slice, 10, 5, 3);
  assert.deepEqual(result, {
    startOffset: 13,
    endOffset: 15,
    selectedText: "😀",
  });
});

test("normalizeSliceSelection returns null for empty or whitespace-only ranges", () => {
  assert.equal(normalizeSliceSelection("   \n  ", 0, 0, 6), null);
  assert.equal(normalizeSliceSelection("Usher", 0, 2, 2), null);
});
