import { test } from "node:test";
import assert from "node:assert/strict";

import { collectBreakOffsets, skipLeadingWhitespace } from "./domPagination.ts";

test("collectBreakOffsets returns exact UTF-16 word boundaries without trailing whitespace", () => {
  const text = "During the whole of a dull, dark, and soundless day";
  const offsets = collectBreakOffsets(text, 0, false);

  assert.equal(offsets[0], "During".length);
  assert.equal(offsets[offsets.length - 1], text.length);

  for (const offset of offsets) {
    const slice = text.slice(0, offset);
    assert.equal(slice, slice.trimEnd());
    if (offset < text.length) {
      assert.match(text[offset] ?? "", /\s/);
    }
  }
});

test("collectBreakOffsets prefers newline boundaries for multi-line verse blocks", () => {
  const verse = "I.\nIn the greenest of our valleys\nBy good angels tenanted,";
  const offsets = collectBreakOffsets(verse, 0, true);

  assert.deepEqual(
    offsets.map((end) => verse.slice(0, end)),
    [
      "I.",
      "I.\nIn the greenest of our valleys",
      "I.\nIn the greenest of our valleys\nBy good angels tenanted,",
    ],
  );
});

test("skipLeadingWhitespace advances cleanly across spaces and line breaks", () => {
  const text = "word1   \n\tword2";
  assert.equal(skipLeadingWhitespace(text, 5), text.indexOf("word2"));
});
