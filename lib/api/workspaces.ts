import { apiClient } from './client';

export interface WorkspaceDetails {
  id: string;
  name: string;
  slug: string;
  created_at?: string;
  updated_at?: string;
}

export interface WorkspaceUpdateRequest {
  name?: string;
  slug?: string;
}

export async function getWorkspace(
  workspaceId: string,
  options?: { signal?: AbortSignal }
): Promise<WorkspaceDetails> {
  return apiClient<WorkspaceDetails>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}`,
    {
      method: 'GET',
      signal: options?.signal,
    }
  );
}

export async function updateWorkspace(
  workspaceId: string,
  payload: WorkspaceUpdateRequest,
  options?: { signal?: AbortSignal }
): Promise<WorkspaceDetails> {
  return apiClient<WorkspaceDetails>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}`,
    {
      method: 'PATCH',
      body: payload,
      signal: options?.signal,
    }
  );
}
