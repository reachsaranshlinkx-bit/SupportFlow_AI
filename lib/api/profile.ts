import { apiClient } from "./client";

export interface UserProfileUpdateRequest {
  full_name: string;
}

export async function updateMyProfile(
  payload: UserProfileUpdateRequest,
  options?: { signal?: AbortSignal }
) {
  return apiClient("/api/v1/auth/me", {
    method: "PATCH",
    body: payload,
    signal: options?.signal,
  });
}
