/**
 * SupportFlow AI Workspace & Profile Utility Functions.
 *
 * Implements pure, isolated helper logic for:
 * - Deterministic user initials extraction from name or email.
 * - Filtering active workspace memberships.
 * - Resolving the active workspace selection with robust fallbacks.
 */

import type { UserWorkspaceMembershipSummary } from '../types/auth';

/**
 * Extracts 1-2 uppercase letters representing user initials from their full name or email.
 * Falls back to 'U' if neither is provided or valid.
 */
export function getUserInitials(
  name?: string | null,
  email?: string | null
): string {
  if (name && typeof name === 'string' && name.trim()) {
    const parts = name.trim().split(/\s+/).filter(Boolean);
    if (parts.length >= 2) {
      return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
    }
    if (parts.length === 1 && parts[0].length > 0) {
      return parts[0].slice(0, 2).toUpperCase();
    }
  }

  if (email && typeof email === 'string' && email.trim()) {
    const localPart = email.split('@')[0].trim();
    const parts = localPart.split(/[._-]/).filter(Boolean);
    if (parts.length >= 2) {
      return (parts[0][0] + parts[1][0]).toUpperCase();
    }
    if (parts.length === 1 && parts[0].length > 0) {
      return parts[0].slice(0, 2).toUpperCase();
    }
  }

  return 'U';
}

/**
 * Filters workspace memberships to return only active memberships.
 * Rejects memberships with missing, inactive, suspended, or pending statuses.
 */
export function getActiveWorkspaces(
  workspaces?: UserWorkspaceMembershipSummary[] | null
): UserWorkspaceMembershipSummary[] {
  if (!Array.isArray(workspaces)) {
    return [];
  }
  return workspaces.filter(
    (ws) =>
      ws &&
      typeof ws.workspace_id === 'string' &&
      typeof ws.status === 'string' &&
      ws.status.toLowerCase() === 'active'
  );
}

/**
 * Resolves the active workspace from user memberships.
 *
 * Selection behavior:
 * 1. Filters only active memberships.
 * 2. If currentSelectedId matches an active membership, returns that membership.
 * 3. Otherwise, falls back to the first active membership.
 * 4. If no active memberships exist, returns null.
 */
export function resolveActiveWorkspace(
  workspaces?: UserWorkspaceMembershipSummary[] | null,
  currentSelectedId?: string | null
): UserWorkspaceMembershipSummary | null {
  const activeWorkspaces = getActiveWorkspaces(workspaces);
  if (activeWorkspaces.length === 0) {
    return null;
  }

  if (currentSelectedId) {
    const matched = activeWorkspaces.find((ws) => ws.workspace_id === currentSelectedId);
    if (matched) {
      return matched;
    }
  }

  return activeWorkspaces[0];
}
