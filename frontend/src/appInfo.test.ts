/**
 * Tests for the copy constants of the provisional page.
 *
 * These tests run with native `node --test` without a DOM environment
 * and verify the copy contract exported by `appInfo.ts` (non-empty
 * English ASCII printable text).
 */

import { test } from "node:test";
import assert from "node:assert/strict";

import { appInfo } from "./appInfo.ts";

/** ASCII printable range, space (0x20) through tilde (0x7E). */
const ASCII_PRINTABLE = /^[\x20-\x7E]+$/;

test("appInfo is an object with the required keys", () => {
  assert.equal(typeof appInfo, "object");
  assert.notEqual(appInfo, null);
  assert.ok("name" in appInfo, "appInfo must expose a 'name' field");
  assert.ok("tagline" in appInfo, "appInfo must expose a 'tagline' field");
});

test("appInfo.name is a non-empty ASCII printable string", () => {
  const { name } = appInfo;
  assert.equal(typeof name, "string");
  assert.ok(name.length > 0, "name must not be empty");
  assert.match(name, ASCII_PRINTABLE, "name must be ASCII printable English copy");
});

test("appInfo.tagline is a non-empty ASCII printable string", () => {
  const { tagline } = appInfo;
  assert.equal(typeof tagline, "string");
  assert.ok(tagline.length > 0, "tagline must not be empty");
  assert.match(tagline, ASCII_PRINTABLE, "tagline must be ASCII printable English copy");
});
