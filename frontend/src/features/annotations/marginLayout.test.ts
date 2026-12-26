import { test } from "node:test";
import assert from "node:assert/strict";

import type { AnnotationItem } from "../../lib/api/annotations.ts";
import { clusterAndPlaceNotes } from "./marginLayout.ts";

function makeNote(id: string, username: string, createdAt: string): AnnotationItem {
  return {
    id,
    paragraph_id: "p1",
    start_offset: 0,
    end_offset: 5,
    selected_text: "dull",
    kind: "note",
    body: `Note ${id}`,
    created_at: createdAt,
    updated_at: createdAt,
    author: {
      username,
      display_name: username,
      handwriting_font: null,
      ink_style: null,
    },
  };
}

test("clusterAndPlaceNotes groups same-line notes and preserves separate lower lines", () => {
  const n1 = makeNote("n1", "other", "2026-12-21T10:00:00Z");
  const n2 = makeNote("n2", "roderick", "2026-12-21T09:00:00Z");
  const n3 = makeNote("n3", "other", "2026-12-21T11:00:00Z");

  const clusters = clusterAndPlaceNotes(
    [
      { note: n1, desiredTop: 180 },
      { note: n2, desiredTop: 196 }, // same visual band as n1
      { note: n3, desiredTop: 340 }, // several lines lower
    ],
    {
      currentUsername: "roderick",
      bandThresholdPx: 36,
      estimatedClusterHeightPx: 90,
      minGapPx: 12,
    },
  );

  assert.equal(clusters.length, 2);
  // First cluster sits at line top 180 and prioritizes current user's note n2.
  assert.equal(clusters[0]?.top, 180);
  assert.equal(clusters[0]?.leadNote.id, "n2");
  assert.equal(clusters[0]?.overflowCount, 1);

  // Second cluster sits cleanly at line top 340.
  assert.equal(clusters[1]?.top, 340);
  assert.equal(clusters[1]?.leadNote.id, "n3");
  assert.equal(clusters[1]?.overflowCount, 0);
});

test("clusterAndPlaceNotes resolves collisions and merges overflow when maxHeightPx is reached", () => {
  const n1 = makeNote("n1", "a", "2026-12-21T10:00:00Z");
  const n2 = makeNote("n2", "b", "2026-12-21T11:00:00Z");
  const n3 = makeNote("n3", "c", "2026-12-21T12:00:00Z");

  const clusters = clusterAndPlaceNotes(
    [
      { note: n1, desiredTop: 100 },
      { note: n2, desiredTop: 150 }, // outside band (40px), collides with n1 height (90px) -> pushed to 202
      { note: n3, desiredTop: 260 }, // would exceed maxHeightPx=310 -> merged into second cluster
    ],
    {
      currentUsername: null,
      bandThresholdPx: 40,
      estimatedClusterHeightPx: 90,
      minGapPx: 12,
      maxHeightPx: 310,
    },
  );

  assert.equal(clusters.length, 2);
  assert.equal(clusters[0]?.top, 100);
  assert.equal(clusters[1]?.top, 202);
  assert.equal(clusters[1]?.notes.length, 2);
  assert.equal(clusters[1]?.overflowCount, 1);
});

test("clusterAndPlaceNotes reserves overflowExtraHeightPx when a cluster has multiple notes", () => {
  const n1 = makeNote("n1", "a", "2026-12-21T10:00:00Z");
  const n2 = makeNote("n2", "b", "2026-12-21T11:00:00Z");
  const n3 = makeNote("n3", "c", "2026-12-21T12:00:00Z");

  const clusters = clusterAndPlaceNotes(
    [
      { note: n1, desiredTop: 100 },
      { note: n2, desiredTop: 112 }, // merges into cluster 0 (now has +1 more note button)
      { note: n3, desiredTop: 220 }, // would overlap cluster 0's overflow button without extra height
    ],
    {
      currentUsername: null,
      bandThresholdPx: 40,
      estimatedClusterHeightPx: 120,
      overflowExtraHeightPx: 40,
      minGapPx: 14,
      maxHeightPx: 600,
    },
  );

  assert.equal(clusters.length, 2);
  assert.equal(clusters[0]?.top, 100);
  assert.equal(clusters[0]?.overflowCount, 1);
  // 100 + 120 (card) + 40 (overflow button) + 14 (gap) = 274
  assert.equal(clusters[1]?.top, 274);
});
