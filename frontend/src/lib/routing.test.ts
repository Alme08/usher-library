import { test } from "node:test";
import assert from "node:assert/strict";

import {
  buildAdminPath,
  buildBookPath,
  buildLibraryPath,
  buildProfilePath,
  parseRoute,
} from "./routing.ts";

test("parseRoute matches root path as library", () => {
  assert.deepEqual(parseRoute("/"), { kind: "library" });
  assert.deepEqual(parseRoute(""), { kind: "library" });
});

test("parseRoute matches /books/:slug with trailing slash and percent-encoding", () => {
  assert.deepEqual(parseRoute("/books/the-fall-of-the-house-of-usher"), {
    kind: "book",
    slug: "the-fall-of-the-house-of-usher",
  });
  assert.deepEqual(parseRoute("/books/the-fall-of-the-house-of-usher/"), {
    kind: "book",
    slug: "the-fall-of-the-house-of-usher",
  });
  assert.deepEqual(parseRoute("/books/a%20book"), {
    kind: "book",
    slug: "a book",
  });
});

test("parseRoute returns not_found for unknown or malformed paths", () => {
  assert.deepEqual(parseRoute("/books"), { kind: "not_found", pathname: "/books" });
  assert.deepEqual(parseRoute("/books/usher/chapters/1"), {
    kind: "not_found",
    pathname: "/books/usher/chapters/1",
  });
  assert.deepEqual(parseRoute("/unknown"), { kind: "not_found", pathname: "/unknown" });
  assert.deepEqual(parseRoute("/books/%E0%A4%A"), {
    kind: "not_found",
    pathname: "/books/%E0%A4%A",
  });
});

test("parseRoute matches /profile and /admin with optional trailing slash", () => {
  assert.deepEqual(parseRoute("/profile"), { kind: "profile" });
  assert.deepEqual(parseRoute("/profile/"), { kind: "profile" });
  assert.deepEqual(parseRoute("/admin"), { kind: "admin" });
  assert.deepEqual(parseRoute("/admin/"), { kind: "admin" });
});

test("path builders produce clean URLs", () => {
  assert.equal(buildLibraryPath(), "/");
  assert.equal(buildProfilePath(), "/profile");
  assert.equal(buildAdminPath(), "/admin");
  assert.equal(
    buildBookPath("the-fall-of-the-house-of-usher"),
    "/books/the-fall-of-the-house-of-usher",
  );
  assert.equal(buildBookPath("slug with space"), "/books/slug%20with%20space");
});
