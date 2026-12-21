import { test } from "node:test";
import assert from "node:assert/strict";

import { AuthApiError, buildLoginUrl, createAuthApiClient } from "./auth.ts";
import type { AuthUser } from "./auth.ts";

const sampleUser: AuthUser = {
  id: "11111111-1111-1111-1111-111111111111",
  username: "roderick",
  display_name: "Roderick Usher",
  role: "READER",
  status: "active",
  csrf_token: "csrf-token-value",
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

test("getCurrentUser returns AuthUser on 200 and sends same-origin credentials", async () => {
  let capturedInit: RequestInit | undefined;
  let capturedUrl = "";

  const fakeFetch: typeof fetch = async (input, init) => {
    capturedUrl = String(input);
    capturedInit = init;
    return jsonResponse(sampleUser, 200);
  };

  const client = createAuthApiClient({ fetchFn: fakeFetch });
  const user = await client.getCurrentUser();

  assert.equal(capturedUrl, "/auth/me");
  assert.equal(capturedInit?.credentials, "same-origin");
  assert.deepEqual(user, sampleUser);
});

test("getCurrentUser returns null cleanly on 401 anonymous response", async () => {
  const fakeFetch: typeof fetch = async () =>
    jsonResponse({ error: { code: "unauthenticated", message: "Authentication is required." } }, 401);

  const client = createAuthApiClient({ fetchFn: fakeFetch });
  const user = await client.getCurrentUser();
  assert.equal(user, null);
});

test("getCurrentUser throws AuthApiError on 503 and network errors", async () => {
  const unavailableClient = createAuthApiClient({
    fetchFn: async () =>
      jsonResponse(
        { error: { code: "service_unavailable", message: "Auth temporarily unavailable." } },
        503,
      ),
  });

  await assert.rejects(
    () => unavailableClient.getCurrentUser(),
    (error: unknown) =>
      error instanceof AuthApiError &&
      error.status === 503 &&
      error.code === "service_unavailable",
  );

  const offlineClient = createAuthApiClient({
    fetchFn: async () => {
      throw new TypeError("fetch failed");
    },
  });

  await assert.rejects(
    () => offlineClient.getCurrentUser(),
    (error: unknown) =>
      error instanceof AuthApiError &&
      error.status === null &&
      error.code === "network_error",
  );
});

test("logout sends POST /auth/logout with X-CSRF-Token header and same-origin credentials", async () => {
  let capturedUrl = "";
  let capturedInit: RequestInit | undefined;

  const fakeFetch: typeof fetch = async (input, init) => {
    capturedUrl = String(input);
    capturedInit = init;
    return jsonResponse(
      {
        status: "logged_out",
        logout_url: "http://localhost:8080/realms/usher-library/protocol/openid-connect/logout",
      },
      200,
    );
  };

  const client = createAuthApiClient({ fetchFn: fakeFetch });
  const result = await client.logout("csrf-token-value");

  assert.equal(capturedUrl, "/auth/logout");
  assert.equal(capturedInit?.method, "POST");
  assert.equal(capturedInit?.credentials, "same-origin");
  const headers = capturedInit?.headers as Record<string, string>;
  assert.equal(headers["X-CSRF-Token"], "csrf-token-value");
  assert.equal(result.status, "logged_out");
  assert.ok(result.logout_url?.includes("/logout"));
});

test("buildLoginUrl encodes safe relative paths and ignores external URLs", () => {
  assert.equal(buildLoginUrl(), "/auth/login");
  assert.equal(
    buildLoginUrl("/books/the-fall-of-the-house-of-usher"),
    "/auth/login?return_to=%2Fbooks%2Fthe-fall-of-the-house-of-usher",
  );
  assert.equal(buildLoginUrl("https://evil.example/phish"), "/auth/login");
  assert.equal(buildLoginUrl("//evil.example/phish"), "/auth/login");
  assert.equal(buildLoginUrl("/\\evil.example"), "/auth/login");
});
