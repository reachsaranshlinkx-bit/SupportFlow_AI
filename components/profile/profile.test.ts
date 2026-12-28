import assert from "node:assert/strict";
import { test } from "node:test";

import {
  formatProfileApiError,
  validateProfileFullName,
} from "./profile-helpers";

test("validateProfileFullName trims valid names and rejects blank/oversized names", () => {
  assert.deepEqual(validateProfileFullName("  Jane Doe  "), {
    valid: true,
    full_name: "Jane Doe",
  });
  assert.equal(validateProfileFullName("   ").valid, false);
  assert.equal(validateProfileFullName("a".repeat(256)).valid, false);
});

test("formatProfileApiError maps 401, 403, 422 and network errors safely", () => {
  assert.ok(formatProfileApiError({ status: 401 }).includes("sign in"));
  assert.ok(formatProfileApiError({ status: 403 }).includes("permitted"));
  assert.ok(formatProfileApiError({ status: 422 }).includes("valid full name"));
  assert.ok(formatProfileApiError({ status: 0 }).includes("Network error"));
  assert.ok(formatProfileApiError(new Error("boom")).includes("Network error"));
});
