import { test } from "node:test";
import assert from "node:assert/strict";

import type { AnnotationItem } from "../../lib/api/annotations.ts";
import type { PageFragment } from "../reader/pagination.ts";
import {
  computePageWearForFragments,
  computePageWearLevel,
  computeParagraphCollectiveState,
  formatCollectiveSummary,
  summarizeAnnotationsActivity,
} from "./pageWear.ts";

function makeAnn(
  id: string,
  username: string,
  options?: {
    paragraphId?: string;
    start?: number;
    end?: number;
    commentCount?: number;
  },
): AnnotationItem {
  return {
    id,
    paragraph_id: options?.paragraphId ?? "p1",
    start_offset: options?.start ?? 0,
    end_offset: options?.end ?? 10,
    selected_text: "sample",
    kind: "highlight",
    body: null,
    created_at: "2026-12-22T10:00:00Z",
    updated_at: "2026-12-22T10:00:00Z",
    comment_count: options?.commentCount ?? 0,
    author: {
      username,
      display_name: username,
      handwriting_font: null,
      ink_style: null,
    },
  };
}

test("computePageWearLevel caps single-reader activity at level 1 and scales across distinct readers", () => {
  assert.equal(
    computePageWearLevel({ uniqueReaders: 0, annotationCount: 0, commentCount: 0 }),
    0,
  );
  assert.equal(
    computePageWearLevel({ uniqueReaders: 1, annotationCount: 1, commentCount: 0 }),
    1,
  );
  // Anti-gaming: one reader creating many annotations and comments cannot age a page beyond level 1.
  assert.equal(
    computePageWearLevel({ uniqueReaders: 1, annotationCount: 12, commentCount: 25 }),
    1,
  );
  // Two distinct readers reach level 2 once combined activity crosses threshold, capped at 2.
  assert.equal(
    computePageWearLevel({ uniqueReaders: 2, annotationCount: 2, commentCount: 0 }),
    2,
  );
  assert.equal(
    computePageWearLevel({ uniqueReaders: 2, annotationCount: 10, commentCount: 10 }),
    2,
  );
  // Three distinct readers with light marks stay at level 2 until discussion/marks accumulate to level 3.
  assert.equal(
    computePageWearLevel({ uniqueReaders: 3, annotationCount: 3, commentCount: 0 }),
    2,
  );
  assert.equal(
    computePageWearLevel({ uniqueReaders: 3, annotationCount: 3, commentCount: 2 }),
    3,
  );
  assert.equal(
    computePageWearLevel({ uniqueReaders: 4, annotationCount: 4, commentCount: 0 }),
    3,
  );
});

test("computePageWearForFragments counts only intersecting annotations once per page", () => {
  const fragments: PageFragment[] = [
    {
      paragraph: { id: "p1", position: 1, text: "0123456789abcdefghij" },
      startOffset: 0,
      endOffset: 10,
    },
    {
      paragraph: { id: "p2", position: 2, text: "Second paragraph on page." },
      startOffset: 0,
      endOffset: 25,
    },
  ];
  const byP = new Map<string, readonly AnnotationItem[]>([
    [
      "p1",
      [
        makeAnn("a1", "roderick", { paragraphId: "p1", start: 0, end: 5, commentCount: 2 }),
        // Outside this page's slice [0, 10)
        makeAnn("a-other-page", "narrator", { paragraphId: "p1", start: 12, end: 18 }),
      ],
    ],
    [
      "p2",
      [
        makeAnn("a2", "madeline", { paragraphId: "p2", start: 0, end: 8, commentCount: 1 }),
        makeAnn("a3", "edgar", { paragraphId: "p2", start: 9, end: 20, commentCount: 0 }),
      ],
    ],
  ]);

  // 3 distinct readers intersecting this page, 3 annotations + 3 comments -> score 9 -> level 3
  assert.equal(computePageWearForFragments(fragments, byP), 3);

  const singleFragmentOnly: PageFragment[] = [fragments[0]!];
  // Only a1 intersects [0, 10) -> 1 reader -> level 1
  assert.equal(computePageWearForFragments(singleFragmentOnly, byP), 1);
});

test("summarizeAnnotationsActivity, computeParagraphCollectiveState, and formatCollectiveSummary deduplicate cleanly", () => {
  const a1 = makeAnn("a1", "roderick", { commentCount: 2 });
  const a2 = makeAnn("a2", "roderick", { commentCount: 1 });
  const a3 = makeAnn("a3", "madeline", { commentCount: 0 });

  const metrics = summarizeAnnotationsActivity([a1, a1, a2, a3]);
  assert.deepEqual(metrics, {
    uniqueReaders: 2,
    annotationCount: 3,
    commentCount: 3,
  });

  const state = computeParagraphCollectiveState([a1, a2, a3]);
  assert.equal(state.wearLevel, 2);
  assert.equal(state.uniqueReaders, 2);

  assert.equal(formatCollectiveSummary([]), null);
  assert.equal(formatCollectiveSummary([a1]), "1 mark · 1 reader");
  assert.equal(formatCollectiveSummary([a1, a2, a3]), "3 marks · 2 readers");
});
