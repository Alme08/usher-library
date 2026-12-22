import { test } from "node:test";
import assert from "node:assert/strict";

import { AnnotationsApiError, createAnnotationsApiClient } from "./annotations.ts";
import type { AnnotationItem } from "./annotations.ts";

const sampleAnnotation: AnnotationItem = {
  id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
  paragraph_id: "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
  start_offset: 0,
  end_offset: 6,
  selected_text: "During",
  kind: "note",
  body: "Sets the melancholic tone immediately.",
  created_at: "2026-12-21T14:00:00Z",
  updated_at: "2026-12-21T14:00:00Z",
  author: {
    username: "roderick",
    display_name: "Roderick Usher",
    handwriting_font: {
      id: "11111111-1111-1111-1111-111111111111",
      slug: "quill-script",
      display_name: "Quill Script",
      asset_path: "/styles/handwriting/quill-script",
    },
    ink_style: {
      id: "22222222-2222-2222-2222-222222222222",
      slug: "oxblood",
      display_name: "Oxblood",
      asset_path: "/styles/ink/oxblood",
    },
  },
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

test("listChapterAnnotations builds URL cleanly and returns annotations", async () => {
  let capturedUrl = "";
  const client = createAnnotationsApiClient({
    fetchFn: async (input) => {
      capturedUrl = String(input);
      return jsonResponse({ annotations: [sampleAnnotation] }, 200);
    },
  });

  const list = await client.listChapterAnnotations("the-fall-of-the-house-of-usher", 1);
  assert.equal(
    capturedUrl,
    "/api/v1/books/the-fall-of-the-house-of-usher/chapters/1/annotations",
  );
  assert.equal(list.length, 1);
  assert.equal(list[0]?.id, sampleAnnotation.id);
});

test("createAnnotation, updateAnnotation, and deleteAnnotation send CSRF headers", async () => {
  const calls: Array<{ url: string; method?: string; csrf?: string; body?: string }> = [];
  const client = createAnnotationsApiClient({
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
      return jsonResponse(sampleAnnotation, init?.method === "POST" ? 201 : 200);
    },
  });

  await client.createAnnotation(
    {
      paragraph_id: sampleAnnotation.paragraph_id,
      start_offset: 0,
      end_offset: 6,
      kind: "highlight",
    },
    "csrf-123",
  );
  await client.updateAnnotation(sampleAnnotation.id, "Edited note.", "csrf-123");
  await client.deleteAnnotation(sampleAnnotation.id, "csrf-123");

  assert.equal(calls.length, 3);
  assert.equal(calls[0]?.method, "POST");
  assert.equal(calls[0]?.csrf, "csrf-123");
  assert.equal(calls[1]?.method, "PATCH");
  assert.equal(calls[1]?.body, JSON.stringify({ body: "Edited note." }));
  assert.equal(calls[2]?.method, "DELETE");
  assert.equal(calls[2]?.csrf, "csrf-123");
});

test("createAnnotation surfaces 409 duplicate conflict as AnnotationsApiError", async () => {
  const client = createAnnotationsApiClient({
    fetchFn: async () =>
      jsonResponse(
        {
          error: {
            code: "annotation_already_exists",
            message: "You already have an active annotation on this exact passage.",
          },
        },
        409,
      ),
  });

  await assert.rejects(
    () =>
      client.createAnnotation(
        {
          paragraph_id: sampleAnnotation.paragraph_id,
          start_offset: 0,
          end_offset: 6,
          kind: "highlight",
        },
        "csrf-123",
      ),
    (err: unknown) =>
      err instanceof AnnotationsApiError &&
      err.status === 409 &&
      err.code === "annotation_already_exists",
  );
});
