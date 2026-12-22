import { test } from "node:test";
import assert from "node:assert/strict";

import { ProfileApiError, createProfileApiClient } from "./profile.ts";
import type { ReaderProfile, StyleCatalog } from "./profile.ts";

const sampleCatalog: StyleCatalog = {
  handwriting_fonts: [
    {
      id: "11111111-1111-1111-1111-111111111111",
      slug: "editorial-italic",
      display_name: "Editorial Italic",
      asset_path: "/styles/handwriting/editorial-italic",
    },
  ],
  ink_styles: [
    {
      id: "22222222-2222-2222-2222-222222222222",
      slug: "iron-gall",
      display_name: "Iron Gall",
      asset_path: "/styles/ink/iron-gall",
    },
  ],
  paper_textures: [
    {
      id: "33333333-3333-3333-3333-333333333333",
      slug: "warm-rag",
      display_name: "Warm Rag",
      asset_path: "/styles/paper/warm-rag",
    },
  ],
};

const sampleProfile: ReaderProfile = {
  id: "44444444-4444-4444-4444-444444444444",
  username: "roderick",
  display_name: "Roderick Usher",
  role: "READER",
  status: "active",
  handwriting_font: sampleCatalog.handwriting_fonts[0] ?? null,
  ink_style: sampleCatalog.ink_styles[0] ?? null,
  paper_texture: sampleCatalog.paper_textures[0] ?? null,
  created_at: "2026-12-21T12:00:00Z",
  updated_at: "2026-12-21T12:00:00Z",
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

test("getStyles fetches /api/v1/styles and caches the active catalog in memory", async () => {
  let calls = 0;
  const client = createProfileApiClient({
    fetchFn: async (input) => {
      calls += 1;
      assert.equal(String(input), "/api/v1/styles");
      return jsonResponse(sampleCatalog, 200);
    },
  });

  const first = await client.getStyles();
  const second = await client.getStyles();
  assert.deepEqual(first, sampleCatalog);
  assert.deepEqual(second, sampleCatalog);
  assert.equal(calls, 1);

  await client.getStyles({ bypassCache: true });
  assert.equal(calls, 2);
});

test("getMyProfile sends same-origin credentials and returns ReaderProfile", async () => {
  let capturedInit: RequestInit | undefined;
  const client = createProfileApiClient({
    fetchFn: async (input, init) => {
      assert.equal(String(input), "/api/v1/users/me");
      capturedInit = init;
      return jsonResponse(sampleProfile, 200);
    },
  });

  const profile = await client.getMyProfile();
  assert.equal(capturedInit?.credentials, "same-origin");
  assert.equal(profile.username, "roderick");
  assert.equal(profile.paper_texture?.slug, "warm-rag");
});

test("updateMyProfile sends PATCH with X-CSRF-Token and surfaces 409/422 errors", async () => {
  let capturedInit: RequestInit | undefined;
  const client = createProfileApiClient({
    fetchFn: async (input, init) => {
      assert.equal(String(input), "/api/v1/users/me");
      capturedInit = init;
      return jsonResponse(
        { ...sampleProfile, display_name: "Roderick of Usher" },
        200,
      );
    },
  });

  const updated = await client.updateMyProfile(
    { display_name: "Roderick of Usher", paper_texture_id: null },
    "csrf-secret-value",
  );
  assert.equal(capturedInit?.method, "PATCH");
  assert.equal(capturedInit?.credentials, "same-origin");
  const headers = capturedInit?.headers as Record<string, string>;
  assert.equal(headers["X-CSRF-Token"], "csrf-secret-value");
  assert.equal(
    capturedInit?.body,
    JSON.stringify({ display_name: "Roderick of Usher", paper_texture_id: null }),
  );
  assert.equal(updated.display_name, "Roderick of Usher");

  const conflictClient = createProfileApiClient({
    fetchFn: async () =>
      jsonResponse(
        { error: { code: "username_taken", message: "That username is already taken." } },
        409,
      ),
  });

  await assert.rejects(
    () => conflictClient.updateMyProfile({ username: "madeline" }, "csrf-secret-value"),
    (error: unknown) =>
      error instanceof ProfileApiError &&
      error.status === 409 &&
      error.code === "username_taken",
  );
});
