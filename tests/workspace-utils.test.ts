/**
 * SupportFlow AI Workspace Utilities & Profile Test Suite.
 *
 * Runs on Node.js native test runner (node:test + node:assert).
 *
 * Verifies all Milestone 5 utility specifications:
 * 1. Deterministic initials extraction from multi-word names, single names, and whitespace.
 * 2. Initials fallback from email addresses (multi-part and single-part local names).
 * 3. Graceful fallback when name and email are empty, null, or undefined.
 * 4. Active workspace filtering (including case insensitivity).
 * 5. Strict exclusion of suspended, pending, invited, archived, and malformed memberships.
 * 6. Resolving a selected active workspace by ID.
 * 7. Falling back to the first active workspace when selection is omitted.
 * 8. Falling back to the first active workspace when selected ID is unknown or inactive.
 * 9. Returning null when no active workspace exists (empty array, null, or all inactive).
 * 10. Workspace selection rejection logic for unknown or inactive IDs.
 */

import { test, describe } from 'node:test';
import assert from 'node:assert/strict';

import {
  getUserInitials,
  getActiveWorkspaces,
  resolveActiveWorkspace,
} from '../lib/auth/workspace-utils';
import type { UserWorkspaceMembershipSummary } from '../lib/types/auth';

// ---------------------------------------------------------------------------
// Test Fixtures
// ---------------------------------------------------------------------------

const sampleActiveWs1: UserWorkspaceMembershipSummary = {
  workspace_id: 'ws-active-1',
  workspace_name: 'Acme Operations',
  workspace_slug: 'acme-ops',
  role: 'owner',
  status: 'active',
};

const sampleActiveWs2: UserWorkspaceMembershipSummary = {
  workspace_id: 'ws-active-2',
  workspace_name: 'Beta Global',
  workspace_slug: 'beta-global',
  role: 'agent',
  status: 'active',
};

const sampleActiveWsUppercase: UserWorkspaceMembershipSummary = {
  workspace_id: 'ws-active-upper',
  workspace_name: 'Upper Corp',
  workspace_slug: 'upper-corp',
  role: 'admin',
  status: 'ACTIVE',
};

const sampleSuspendedWs: UserWorkspaceMembershipSummary = {
  workspace_id: 'ws-suspended-1',
  workspace_name: 'Suspended Labs',
  workspace_slug: 'suspended-labs',
  role: 'member',
  status: 'suspended',
};

const samplePendingWs: UserWorkspaceMembershipSummary = {
  workspace_id: 'ws-pending-1',
  workspace_name: 'Pending Ventures',
  workspace_slug: 'pending-ventures',
  role: 'viewer',
  status: 'pending',
};

const sampleInvitedWs: UserWorkspaceMembershipSummary = {
  workspace_id: 'ws-invited-1',
  workspace_name: 'Invited Partners',
  workspace_slug: 'invited-partners',
  role: 'guest',
  status: 'invited',
};

const sampleArchivedWs: UserWorkspaceMembershipSummary = {
  workspace_id: 'ws-archived-1',
  workspace_name: 'Archived Holdings',
  workspace_slug: 'archived-holdings',
  role: 'member',
  status: 'archived',
};

// ---------------------------------------------------------------------------
// 1. User Initials Extraction
// ---------------------------------------------------------------------------

describe('1. getUserInitials Extraction', () => {
  test('extracts first and last initials from multi-word names', () => {
    assert.equal(getUserInitials('Sarah Connor'), 'SC');
    assert.equal(getUserInitials('Alex Rivera'), 'AR');
    assert.equal(getUserInitials('John Fitzgerald Kennedy'), 'JK');
    assert.equal(getUserInitials('  Ada   Lovelace  '), 'AL');
  });

  test('extracts up to 2 characters from single-word names', () => {
    assert.equal(getUserInitials('Alex'), 'AL');
    assert.equal(getUserInitials('Cher'), 'CH');
    assert.equal(getUserInitials('A'), 'A');
    assert.equal(getUserInitials('  Admin  '), 'AD');
  });

  test('falls back to email when name is null, undefined, or whitespace', () => {
    // Multi-part email local names split by dot, underscore, or hyphen
    assert.equal(getUserInitials(null, 'john.doe@example.com'), 'JD');
    assert.equal(getUserInitials(undefined, 'jane_smith@supportflow.ai'), 'JS');
    assert.equal(getUserInitials('', 'bob-builder@example.com'), 'BB');
    assert.equal(getUserInitials('   ', 'alice.wonderland@domain.org'), 'AW');

    // Single-part email local names
    assert.equal(getUserInitials(null, 'alex@supportflow.ai'), 'AL');
    assert.equal(getUserInitials(null, 'c@supportflow.ai'), 'C');
  });

  test('returns default fallback "U" when neither valid name nor email is provided', () => {
    assert.equal(getUserInitials(null, null), 'U');
    assert.equal(getUserInitials(undefined, undefined), 'U');
    assert.equal(getUserInitials('', ''), 'U');
    assert.equal(getUserInitials('   ', '   '), 'U');
  });
});

// ---------------------------------------------------------------------------
// 2. Active Workspace Filtering
// ---------------------------------------------------------------------------

describe('2. getActiveWorkspaces Filtering', () => {
  test('returns empty array when input is null, undefined, or non-array', () => {
    assert.deepEqual(getActiveWorkspaces(null), []);
    assert.deepEqual(getActiveWorkspaces(undefined), []);
    assert.deepEqual(getActiveWorkspaces([]), []);
    assert.deepEqual(getActiveWorkspaces({} as unknown as UserWorkspaceMembershipSummary[]), []);
  });

  test('retains active memberships and matches case-insensitively', () => {
    const list = [sampleActiveWs1, sampleActiveWsUppercase, sampleActiveWs2];
    const result = getActiveWorkspaces(list);
    assert.equal(result.length, 3);
    assert.equal(result[0].workspace_id, 'ws-active-1');
    assert.equal(result[1].workspace_id, 'ws-active-upper');
    assert.equal(result[2].workspace_id, 'ws-active-2');
  });

  test('excludes suspended, pending, invited, and archived memberships', () => {
    const list = [
      sampleActiveWs1,
      sampleSuspendedWs,
      samplePendingWs,
      sampleInvitedWs,
      sampleArchivedWs,
      sampleActiveWs2,
    ];

    const result = getActiveWorkspaces(list);
    assert.equal(result.length, 2);
    assert.deepEqual(result.map((w) => w.workspace_id), ['ws-active-1', 'ws-active-2']);
  });

  test('excludes malformed or corrupted membership objects', () => {
    const corruptedList = [
      sampleActiveWs1,
      null as unknown as UserWorkspaceMembershipSummary,
      { workspace_id: 'bad-1', status: null } as unknown as UserWorkspaceMembershipSummary,
      { workspace_id: null, status: 'active' } as unknown as UserWorkspaceMembershipSummary,
      sampleActiveWs2,
    ];

    const result = getActiveWorkspaces(corruptedList);
    assert.equal(result.length, 2);
    assert.deepEqual(result.map((w) => w.workspace_id), ['ws-active-1', 'ws-active-2']);
  });
});

// ---------------------------------------------------------------------------
// 3. Active Workspace Resolution
// ---------------------------------------------------------------------------

describe('3. resolveActiveWorkspace Resolution', () => {
  test('returns null when workspaces list is empty, null, or undefined', () => {
    assert.equal(resolveActiveWorkspace(null), null);
    assert.equal(resolveActiveWorkspace(undefined), null);
    assert.equal(resolveActiveWorkspace([]), null);
  });

  test('returns null when all workspace memberships are non-active', () => {
    const inactiveOnly = [sampleSuspendedWs, samplePendingWs, sampleArchivedWs];
    assert.equal(resolveActiveWorkspace(inactiveOnly), null);
    assert.equal(resolveActiveWorkspace(inactiveOnly, 'ws-suspended-1'), null);
  });

  test('resolves the explicitly selected active workspace by ID', () => {
    const list = [sampleActiveWs1, sampleActiveWs2];
    const resolved = resolveActiveWorkspace(list, 'ws-active-2');
    assert.ok(resolved);
    assert.equal(resolved?.workspace_id, 'ws-active-2');
    assert.equal(resolved?.workspace_name, 'Beta Global');
  });

  test('falls back to the first active workspace when currentSelectedId is omitted', () => {
    const list = [sampleActiveWs1, sampleActiveWs2];
    const resolved = resolveActiveWorkspace(list, null);
    assert.ok(resolved);
    assert.equal(resolved?.workspace_id, 'ws-active-1');
  });

  test('falls back to the first active workspace when selected ID is unknown', () => {
    const list = [sampleActiveWs1, sampleActiveWs2];
    const resolved = resolveActiveWorkspace(list, 'ws-unknown-999');
    assert.ok(resolved);
    assert.equal(resolved?.workspace_id, 'ws-active-1');
  });

  test('falls back to first active workspace when selected ID belongs to a suspended/inactive workspace', () => {
    const mixed = [sampleSuspendedWs, sampleActiveWs1, samplePendingWs, sampleActiveWs2];
    const resolved = resolveActiveWorkspace(mixed, 'ws-suspended-1');
    assert.ok(resolved);
    assert.equal(resolved?.workspace_id, 'ws-active-1');
  });

  test('first active fallback ignores preceding inactive items in the list', () => {
    const mixed = [samplePendingWs, sampleSuspendedWs, sampleActiveWs2, sampleActiveWs1];
    const resolved = resolveActiveWorkspace(mixed);
    assert.ok(resolved);
    assert.equal(resolved?.workspace_id, 'ws-active-2');
  });
});

// ---------------------------------------------------------------------------
// 4. Workspace Selection Validation Logic
// ---------------------------------------------------------------------------

describe('4. Workspace Selection Validation Logic', () => {
  function createWorkspaceSelector(workspaces: UserWorkspaceMembershipSummary[]) {
    let selectedId: string | null = null;

    const selectWorkspace = (workspaceId: string): boolean => {
      const activeWorkspaces = getActiveWorkspaces(workspaces);
      const target = activeWorkspaces.find((ws) => ws.workspace_id === workspaceId);
      if (target) {
        selectedId = target.workspace_id;
        return true;
      }
      return false;
    };

    const getActive = () => resolveActiveWorkspace(workspaces, selectedId);

    return { selectWorkspace, getActive, getSelectedId: () => selectedId };
  }

  test('selectWorkspace returns true and updates selection for valid active workspace', () => {
    const selector = createWorkspaceSelector([sampleActiveWs1, sampleActiveWs2]);

    assert.equal(selector.getActive()?.workspace_id, 'ws-active-1');

    const result = selector.selectWorkspace('ws-active-2');
    assert.equal(result, true);
    assert.equal(selector.getSelectedId(), 'ws-active-2');
    assert.equal(selector.getActive()?.workspace_id, 'ws-active-2');
  });

  test('selectWorkspace returns false and does not change selection for unknown ID', () => {
    const selector = createWorkspaceSelector([sampleActiveWs1, sampleActiveWs2]);

    const result = selector.selectWorkspace('ws-nonexistent');
    assert.equal(result, false);
    assert.equal(selector.getSelectedId(), null);
    assert.equal(selector.getActive()?.workspace_id, 'ws-active-1');
  });

  test('selectWorkspace returns false and rejects selection of suspended or pending workspaces', () => {
    const selector = createWorkspaceSelector([sampleActiveWs1, sampleSuspendedWs, samplePendingWs]);

    const suspendedResult = selector.selectWorkspace('ws-suspended-1');
    assert.equal(suspendedResult, false);
    assert.equal(selector.getSelectedId(), null);
    assert.equal(selector.getActive()?.workspace_id, 'ws-active-1');

    const pendingResult = selector.selectWorkspace('ws-pending-1');
    assert.equal(pendingResult, false);
    assert.equal(selector.getSelectedId(), null);
    assert.equal(selector.getActive()?.workspace_id, 'ws-active-1');
  });

  test('re-evaluates selection fallback if previously selected workspace is no longer active', () => {
    let currentWorkspaces = [sampleActiveWs1, sampleActiveWs2];
    const selectedId = 'ws-active-2';

    // Currently selected ws-active-2 is active
    assert.equal(resolveActiveWorkspace(currentWorkspaces, selectedId)?.workspace_id, 'ws-active-2');

    // Simulate workspace ws-active-2 being suspended in updated user profile
    currentWorkspaces = [
      sampleActiveWs1,
      { ...sampleActiveWs2, status: 'suspended' },
    ];

    // Fallback automatically resolves to the remaining active workspace
    assert.equal(resolveActiveWorkspace(currentWorkspaces, selectedId)?.workspace_id, 'ws-active-1');
  });
});
