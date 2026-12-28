export type ProfileNameValidationResult =
  | { valid: true; full_name: string }
  | { valid: false; error: string };

export function validateProfileFullName(
  raw: string
): ProfileNameValidationResult {
  const trimmed = raw.trim();
  if (trimmed.length === 0) {
    return { valid: false, error: "Full name is required." };
  }
  if (trimmed.length > 255) {
    return {
      valid: false,
      error: "Full name must be 255 characters or fewer.",
    };
  }
  return { valid: true, full_name: trimmed };
}

export function formatProfileApiError(err: unknown): string {
  if (
    typeof err === "object" &&
    err !== null &&
    "status" in err &&
    typeof (err as { status?: unknown }).status === "number"
  ) {
    const status = (err as { status: number }).status;
    if (status === 0) {
      return "Network error while updating your profile. Please try again.";
    }
    switch (status) {
      case 401:
        return "Your session has expired. Please sign in again.";
      case 403:
        return "Your account is not permitted to update this profile.";
      case 422:
        return "Please enter a valid full name.";
      default:
        return "Unable to update your profile right now. Please try again.";
    }
  }
  return "Network error while updating your profile. Please try again.";
}
