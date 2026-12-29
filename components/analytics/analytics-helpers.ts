export type AnalyticsRangePreset = "7d" | "30d" | "90d";

export function computeAnalyticsDateRange(
  preset: AnalyticsRangePreset,
  today: Date = new Date()
): { startDate: string; endDate: string } {
  const end = new Date(
    Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate())
  );
  const daysBack = preset === "7d" ? 6 : preset === "30d" ? 29 : 89;
  const start = new Date(end.getTime() - daysBack * 86_400_000);
  return {
    startDate: start.toISOString().slice(0, 10),
    endDate: end.toISOString().slice(0, 10),
  };
}

export function formatResponseDuration(seconds: number | null): string {
  if (seconds === null || !Number.isFinite(seconds) || seconds < 0) {
    return "—";
  }
  const rounded = Math.round(seconds);
  if (rounded < 60) {
    return `${rounded}s`;
  }
  const mins = Math.floor(rounded / 60);
  const rem = rounded % 60;
  return rem > 0 ? `${mins}m ${rem}s` : `${mins}m`;
}

export function formatAnalyticsApiError(err: unknown): string {
  if (
    typeof err === "object" &&
    err !== null &&
    "status" in err &&
    typeof (err as { status?: unknown }).status === "number"
  ) {
    const status = (err as { status: number }).status;
    if (status === 0) {
      return "Network error while loading analytics. Please try again.";
    }
    switch (status) {
      case 401:
        return "Your session has expired. Please sign in again.";
      case 403:
        return "You do not have permission to view workspace analytics.";
      case 422:
        return "Invalid analytics date range.";
      default:
        return "Unable to load analytics right now. Please try again.";
    }
  }
  return "Network error while loading analytics. Please try again.";
}
