import { test } from "node:test";
import assert from "node:assert/strict";

import { CommentsApiError, createCommentsApiClient } from "./comments.ts";
import type { CommentItem } from "./comments.ts";

const sampleComment: CommentItem = {
  id: "22222222-2222-2222-2222-222222222222",
  annotation_id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
  body: "Agreed — it foreshadows the fissure.",
  created_at: "2026-12-22T10:05:00Z",
  updated_at: "2026-12-22T10:05:00Z",
  author: {
    username: "madeline",
    display_name: "Madeline Usher",
    ink_style: {
      id: "ink-1",
      slug: "prussian-blue",
      display_name: "Prussian Blue",
      asset_path: "/styles/ink/prussian-blue",
    },
  },
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

test("listComments returns flat visible comments in order", async () => {
  const client = createCommentsApiClient({
    fetchFn: async (input) => {
      assert.equal(
        String(input),
        "/api/v1/annotations/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa/comments",
      );
      return jsonResponse({ comments: [sampleComment] }, 200);
    },
  });

  const comments = await client.listComments("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa");
  assert.equal(comments.length, 1);
  assert.equal(comments[0]?.body, sampleComment.body);
});

test("createComment, updateComment, and deleteComment send X-CSRF-Token and handle 422", async () => {
  const calls: Array<{ url: string; method?: string; csrf?: string; body?: string }> = [];
  const client = createCommentsApiClient({
    fetchFn: async (input, init) => {
      const headers = (init?.headers ?? {}) as Record<string, string>;
      calls.push({
        url: String(input),
        method: init?.method,
        csrf: headers["X-CSRF-Token"],
        body: typeof init?.body === "string" ? init.body : undefined,
      });
      if (init?.method === "DELETE") {
        return jsonResponse({ status: "deleted" }, 200);
      }
      return jsonResponse(sampleComment, init?.method === "POST" ? 201 : 200);
    },
  });

  await client.createComment(sampleComment.annotation_id, "A comment", "csrf-tok");
  await client.updateComment(sampleComment.id, "Updated comment", "csrf-tok");
  await client.deleteComment(sampleComment.id, "csrf-tok");

  assert.equal(calls.length, 3);
  assert.equal(calls[0]?.method, "POST");
  assert.equal(calls[0]?.csrf, "csrf-tok");
  assert.equal(calls[0]?.body, JSON.stringify({ body: "A comment" }));
  assert.equal(calls[1]?.method, "PATCH");
  assert.equal(calls[2]?.method, "DELETE");

  const failingClient = createCommentsApiClient({
    fetchFn: async () =>
      jsonResponse(
        { error: { code: "validation_error", message: "Comment body cannot be empty." } },
        422,
      ),
  });

  await assert.rejects(
    () => failingClient.createComment(sampleComment.annotation_id, "   ", "csrf-tok"),
    (err: unknown) =>
      err instanceof CommentsApiError && err.status === 422 && err.code === "validation_error",
  );
});
