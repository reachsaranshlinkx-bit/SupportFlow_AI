import { apiClient } from "./client";
import type { WorkspaceAnalyticsResponse } from "@/lib/types/analytics";

export async function getWorkspaceAnalytics(
  workspaceId: string,
  params?: {
    startDate?: string;
    endDate?: string;
    signal?: AbortSignal;
  }
): Promise<WorkspaceAnalyticsResponse> {
  const search = new URLSearchParams();
  if (params?.startDate) search.set("start_date", params.startDate);
  if (params?.endDate) search.set("end_date", params.endDate);
  const qs = search.toString();
  const endpoint = `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/analytics${
    qs ? `?${qs}` : ""
  }`;

  return apiClient<WorkspaceAnalyticsResponse>(endpoint, {
    method: "GET",
    signal: params?.signal,
  });
}
