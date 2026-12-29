import assert from "node:assert/strict";
import { test } from "node:test";

import {
  canEditWorkspaceSettings,
  formatWorkspaceApiError,
  isWorkspaceSaveCurrent,
  validateWorkspaceSettingsInput,
} from "./workspace-settings-helpers";

test("canEditWorkspaceSettings allows only owner and admin", () => {
  assert.equal(canEditWorkspaceSettings("owner"), true);
  assert.equal(canEditWorkspaceSettings("admin"), true);
  assert.equal(canEditWorkspaceSettings("agent"), false);
  assert.equal(canEditWorkspaceSettings("viewer"), false);
  assert.equal(canEditWorkspaceSettings(null), false);
  assert.equal(canEditWorkspaceSettings(undefined), false);
});

test("validateWorkspaceSettingsInput accepts valid name and slug", () => {
  const res = validateWorkspaceSettingsInput("  Acme Support  ", "  Acme-Support ");
  assert.deepEqual(res, {
    valid: true,
    name: "Acme Support",
    slug: "acme-support",
  });
});

test("validateWorkspaceSettingsInput rejects blank name or invalid slug", () => {
  const blankName = validateWorkspaceSettingsInput("   ", "acme");
  assert.equal(blankName.valid, false);

  const badSlug = validateWorkspaceSettingsInput("Acme", "acme support!");
  assert.equal(badSlug.valid, false);
});

test("formatWorkspaceApiError maps 403, 409, 422 and network errors safely", () => {
  assert.ok(formatWorkspaceApiError({ status: 403 }).includes("permission"));
  assert.ok(formatWorkspaceApiError({ status: 409 }).includes("already in use"));
  assert.ok(formatWorkspaceApiError({ status: 422 }).includes("valid"));
  assert.ok(formatWorkspaceApiError({ status: 0 }).includes("Network error"));
  assert.ok(formatWorkspaceApiError(new Error("boom")).includes("Network error"));
});

test("workspace-scoped save guard rejects stale generation or workspace mismatch", () => {
  assert.equal(
    isWorkspaceSaveCurrent({
      aborted: false,
      saveGen: 1,
      currentGen: 1,
      targetWorkspaceId: "ws-a",
      activeWorkspaceId: "ws-a",
    }),
    true
  );
  assert.equal(
    isWorkspaceSaveCurrent({
      aborted: true,
      saveGen: 1,
      currentGen: 1,
      targetWorkspaceId: "ws-a",
      activeWorkspaceId: "ws-a",
    }),
    false
  );
  assert.equal(
    isWorkspaceSaveCurrent({
      aborted: false,
      saveGen: 1,
      currentGen: 2,
      targetWorkspaceId: "ws-a",
      activeWorkspaceId: "ws-a",
    }),
    false
  );
  assert.equal(
    isWorkspaceSaveCurrent({
      aborted: false,
      saveGen: 1,
      currentGen: 1,
      targetWorkspaceId: "ws-a",
      activeWorkspaceId: "ws-b",
    }),
    false
  );
  assert.equal(
    isWorkspaceSaveCurrent({
      aborted: false,
      saveGen: 1,
      currentGen: 1,
      targetWorkspaceId: "ws-a",
      activeWorkspaceId: null,
    }),
    false
  );
});
