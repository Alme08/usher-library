import { test } from "node:test";
import assert from "node:assert/strict";

import type { Paragraph } from "../../lib/api/books.ts";
import {
  estimateTextLines,
  findSpreadIndexForParagraph,
  getAnchorForSpread,
  getAnchorParagraphId,
  groupPagesIntoSpreads,
  paginateParagraphs,
} from "./pagination.ts";

function makeParagraph(position: number, text: string): Paragraph {
  return {
    id: `p-${position}`,
    position,
    text,
  };
}

test("paginateParagraphs keeps short paragraphs intact and preserves canonical order", () => {
  const paragraphs = [
    makeParagraph(1, "Short epigraph.\nSecond line.\nDE BERANGER."),
    makeParagraph(2, "First prose paragraph with several words to fill a few lines."),
    makeParagraph(3, "Second prose paragraph with enough words to follow cleanly."),
  ];

  const pages = paginateParagraphs(paragraphs, { maxLinesPerPage: 16, charsPerLine: 48 });
  assert.ok(pages.length >= 1);
  assert.deepEqual(
    pages.map((p) => p.pageNumber),
    pages.map((_, idx) => idx + 1),
  );

  const fragments = pages.flatMap((page) => page.fragments);
  assert.equal(fragments.length, 3);
  for (let i = 0; i < paragraphs.length; i += 1) {
    const frag = fragments[i];
    const para = paragraphs[i];
    assert.ok(frag && para);
    assert.equal(frag.paragraph.id, para.id);
    assert.equal(frag.startOffset, 0);
    assert.equal(frag.endOffset, para.text.length);
  }
});

test("paginateParagraphs slices oversized paragraphs on word boundaries with exact UTF-16 offsets", () => {
  const words = Array.from({ length: 180 }, (_, idx) => `melancholy${idx}`).join(" ");
  const longParagraph = makeParagraph(2, words);
  const paragraphs = [
    makeParagraph(1, "Epigraph line one\nEpigraph line two\nDE BERANGER."),
    longParagraph,
    makeParagraph(3, "Closing short paragraph."),
  ];

  const pages = paginateParagraphs(paragraphs, {
    maxLinesPerPage: 12,
    charsPerLine: 44,
    firstPageReservedLines: 3,
  });

  assert.ok(pages.length >= 3);

  // Every fragment for longParagraph must be a valid UTF-16 slice on word boundaries
  // and rejoining them with single spaces must reproduce the exact original text.
  const longSlices = pages
    .flatMap((page) => page.fragments)
    .filter((frag) => frag.paragraph.id === longParagraph.id);

  assert.ok(longSlices.length >= 2, "expected long paragraph to flow across multiple pages");
  assert.equal(longSlices[0]?.startOffset, 0);
  assert.equal(longSlices[longSlices.length - 1]?.endOffset, longParagraph.text.length);

  for (let i = 0; i < longSlices.length; i += 1) {
    const frag = longSlices[i]!;
    const sliceText = frag.paragraph.text.slice(frag.startOffset, frag.endOffset);
    assert.ok(sliceText.length > 0);
    assert.equal(sliceText, sliceText.trim(), "slice should not start or end with whitespace");
    if (i > 0) {
      const prev = longSlices[i - 1]!;
      assert.ok(frag.startOffset > prev.endOffset, "slices must strictly advance");
      const gap = frag.paragraph.text.slice(prev.endOffset, frag.startOffset);
      assert.match(gap, /^\s+$/, "only whitespace may sit between split fragments");
    }
  }
});

test("paginateParagraphs splits long verse blocks cleanly on newline boundaries", () => {
  const verse = makeParagraph(
    10,
    Array.from({ length: 16 }, (_, i) => `Verse line number ${i + 1},`).join("\n"),
  );
  const pages = paginateParagraphs([verse], { maxLinesPerPage: 10, charsPerLine: 48 });

  assert.ok(pages.length >= 2);
  const fragments = pages.flatMap((p) => p.fragments);
  for (const frag of fragments) {
    const slice = frag.paragraph.text.slice(frag.startOffset, frag.endOffset);
    assert.ok(!slice.startsWith("\n") && !slice.endsWith("\n"));
    assert.ok(slice.includes("Verse line number"));
  }
});

test("estimateTextLines accounts for explicit verse line breaks and wrapping", () => {
  const verse = "Line 1\nLine 2\nLine 3\nLine 4\nLine 5\nLine 6\nLine 7\nLine 8";
  const prose = "Short prose.";

  assert.ok(estimateTextLines(verse, 50) >= 8);
  assert.equal(estimateTextLines(prose, 50), 1);
});

test("groupPagesIntoSpreads pairs pages and resolves anchor paragraph IDs across split paragraphs", () => {
  const paragraphs = [
    makeParagraph(1, "word ".repeat(140).trim()),
    makeParagraph(2, "second ".repeat(140).trim()),
  ];

  const pages = paginateParagraphs(paragraphs, { maxLinesPerPage: 12, charsPerLine: 45 });
  assert.ok(pages.length >= 3);

  const spreads = groupPagesIntoSpreads(pages);
  assert.ok(spreads.length >= 2);
  assert.equal(spreads[0]?.left.pageNumber, 1);
  assert.equal(spreads[0]?.right?.pageNumber, 2);

  assert.equal(findSpreadIndexForParagraph(spreads, "p-1"), 0);
  assert.ok(findSpreadIndexForParagraph(spreads, "p-2") >= 0);
  assert.equal(findSpreadIndexForParagraph(spreads, "missing"), 0);

  assert.equal(getAnchorParagraphId(spreads[0]), "p-1");
  assert.equal(getAnchorParagraphId(undefined), null);
});

test("findSpreadIndexForParagraph navigates cleanly across spreads within one split paragraph", () => {
  const hugeParagraph = makeParagraph(
    1,
    Array.from({ length: 420 }, (_, i) => `gloomy${i}`).join(" "),
  );
  const pages = paginateParagraphs([hugeParagraph], {
    maxLinesPerPage: 10,
    charsPerLine: 44,
    firstPageReservedLines: 2,
  });
  const spreads = groupPagesIntoSpreads(pages);
  assert.ok(spreads.length >= 3, "expected single paragraph to span at least 3 spreads");

  for (const spread of spreads) {
    const anchor = getAnchorForSpread(spread);
    assert.ok(anchor);
    assert.equal(
      findSpreadIndexForParagraph(spreads, anchor.paragraphId, anchor.offset),
      spread.spreadIndex,
    );
  }
});

test("paginateParagraphs splits medium prose paragraphs to fill remaining page space", () => {
  const first = makeParagraph(
    1,
    Array.from({ length: 65 }, (_, i) => `autumn${i}`).join(" "),
  );
  const second = makeParagraph(
    2,
    Array.from({ length: 55 }, (_, i) => `gloom${i}`).join(" "),
  );

  // With maxLinesPerPage=16 and charsPerLine=48, first takes ~10 lines leaving ~5+ lines,
  // and second takes ~8 lines (<= maxLines). Prose should split across page 1 and 2
  // instead of dumping the remaining 5+ lines blank.
  const pages = paginateParagraphs([first, second], {
    maxLinesPerPage: 16,
    charsPerLine: 48,
    firstPageReservedLines: 0,
  });

  assert.equal(pages.length, 2);
  const page1Ids = pages[0]!.fragments.map((f) => f.paragraph.id);
  const page2Ids = pages[1]!.fragments.map((f) => f.paragraph.id);
  assert.deepEqual(page1Ids, ["p-1", "p-2"]);
  assert.deepEqual(page2Ids, ["p-2"]);

  // Widow control: page 2 should carry more than a lone 1-word / 1-line remainder.
  const p2OnPage2 = pages[1]!.fragments[0]!;
  const trailingText = p2OnPage2.paragraph.text.slice(p2OnPage2.startOffset, p2OnPage2.endOffset);
  assert.ok(estimateTextLines(trailingText, 48) >= 2);
});

test("paginateParagraphs packs consecutive short verse stanzas onto one page when they fit", () => {
  const stanza1 = makeParagraph(
    10,
    "I.\nIn the greenest of our valleys\nBy good angels tenanted,\nOnce a fair and stately palace—\nRadiant palace—reared its head.\nIn the monarch Thought's dominion—\nIt stood there!\nNever seraph spread a pinion\nOver fabric half so fair.",
  );
  const stanza2 = makeParagraph(
    11,
    "II.\nBanners yellow, glorious, golden,\nOn its roof did float and flow;\n(This—all this—was in the olden\nTime long ago)\nAnd every gentle air that dallied,\nIn that sweet day,\nAlong the ramparts plumed and pallid,\nA winged odour went away.",
  );

  const pages = paginateParagraphs([stanza1, stanza2], {
    maxLinesPerPage: 19,
    charsPerLine: 55,
    firstPageReservedLines: 0,
  });

  assert.equal(pages.length, 1);
  assert.equal(pages[0]!.fragments.length, 2);
});

test("paginateParagraphs handles empty paragraph list", () => {
  assert.deepEqual(paginateParagraphs([]), []);
  assert.deepEqual(groupPagesIntoSpreads([]), []);
});
