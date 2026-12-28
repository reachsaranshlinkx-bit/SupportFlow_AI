export type WorkspaceValidationResult =
  | { valid: true; name: string; slug: string }
  | { valid: false; error: string };

const SLUG_RE = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;

export function canEditWorkspaceSettings(
  role: string | null | undefined
): boolean {
  return role === "owner" || role === "admin";
}

export function validateWorkspaceSettingsInput(
  rawName: string,
  rawSlug: string
): WorkspaceValidationResult {
  const name = rawName.trim();
  const slug = rawSlug.trim().toLowerCase();

  if (name.length === 0) {
    return { valid: false, error: "Workspace name is required." };
  }
  if (name.length > 120) {
    return {
      valid: false,
      error: "Workspace name must be 120 characters or fewer.",
    };
  }
  if (slug.length === 0) {
    return { valid: false, error: "Workspace slug is required." };
  }
  if (slug.length > 80 || !SLUG_RE.test(slug)) {
    return {
      valid: false,
      error:
        "Workspace slug must contain only lowercase letters, numbers, and hyphens.",
    };
  }

  return { valid: true, name, slug };
}

export function formatWorkspaceApiError(err: unknown): string {
  if (
    typeof err === "object" &&
    err !== null &&
    "status" in err &&
    typeof (err as { status?: unknown }).status === "number"
  ) {
    const status = (err as { status: number }).status;
    if (status === 0) {
      return "Network error while contacting workspace settings. Please try again.";
    }
    switch (status) {
      case 401:
        return "Your session has expired. Please sign in again.";
      case 403:
        return "You do not have permission to access or update workspace settings.";
      case 404:
        return "The selected workspace could not be found.";
      case 409:
        return "That workspace slug is already in use. Please choose another.";
      case 422:
        return "Please enter a valid workspace name and slug.";
      default:
        return "Unable to update workspace settings right now. Please try again.";
    }
  }

  return "Network error while contacting workspace settings. Please try again.";
}

export function isWorkspaceSaveCurrent(params: {
  aborted: boolean;
  saveGen: number;
  currentGen: number;
  targetWorkspaceId: string;
  activeWorkspaceId: string | null;
}): boolean {
  return (
    !params.aborted &&
    params.saveGen === params.currentGen &&
    params.targetWorkspaceId === params.activeWorkspaceId
  );
}
