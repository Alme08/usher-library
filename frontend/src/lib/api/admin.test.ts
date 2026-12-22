import { test } from "node:test";
import assert from "node:assert/strict";

import { AdminApiError, createAdminApiClient } from "./admin.ts";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

test("adminApi sends X-CSRF-Token on moderation mutations and parses 409 guardrail errors", async () => {
  const calls: Array<{ url: string; method?: string; csrf?: string; body?: string }> = [];
  const client = createAdminApiClient({
    fetchFn: async (input, init) => {
      const headers = (init?.headers ?? {}) as Record<string, string>;
      calls.push({
        url: String(input),
        method: init?.method,
        csrf: headers["X-CSRF-Token"],
        body: typeof init?.body === "string" ? init.body : undefined,
      });
      if (String(input).includes("/status")) {
        return jsonResponse(
          {
            error: {
              code: "moderation_guardrail",
              message: "Administrators cannot suspend their own account.",
            },
          },
          409,
        );
      }
      if (init?.method === "DELETE") {
        return jsonResponse({ status: "deleted" }, 200);
      }
      return jsonResponse({ items: [], total: 0, limit: 25, offset: 0 }, 200);
    },
  });

  await client.listComments({ status: "hidden", limit: 10, offset: 5 });
  await client.setCommentModeration("cmt-1", "hidden", "csrf-123", "Off-topic");
  await client.deleteAnnotation("ann-1", "csrf-123", "Spam");

  assert.equal(calls[0]?.url, "/api/v1/admin/comments?status=hidden&limit=10&offset=5");
  assert.equal(calls[1]?.method, "PATCH");
  assert.equal(calls[1]?.csrf, "csrf-123");
  assert.equal(
    calls[1]?.body,
    JSON.stringify({ moderation_status: "hidden", reason: "Off-topic" }),
  );
  assert.equal(calls[2]?.method, "DELETE");
  assert.equal(calls[2]?.csrf, "csrf-123");

  await assert.rejects(
    () => client.setUserStatus("u-self", "suspended", "csrf-123"),
    (err: unknown) =>
      err instanceof AdminApiError &&
      err.status === 409 &&
      err.code === "moderation_guardrail",
  );
});
