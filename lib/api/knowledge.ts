/**
 * Typed Knowledge Base, Document Upload, Semantic Search, RAG Ask, and Publishing API client.
 * Reuses apiClient from ./client to preserve auth, CSRF, and refresh mutex behavior.
 */

import { apiClient } from './client';
import type {
  KnowledgeAskRequest,
  KnowledgeAskResponse,
  KnowledgeBaseListResponse,
  KnowledgeDocumentDetail,
  KnowledgeDocumentListResponse,
  KnowledgeDocumentPublishRequest,
  KnowledgeDocumentTransitionRequest,
  KnowledgeDocumentTransitionResponse,
  KnowledgeDocumentUploadRequest,
  KnowledgeDocumentUploadResponse,
  KnowledgeSearchRequest,
  KnowledgeSearchResponse,
} from '../types/knowledge';

function buildWorkspaceKbBase(workspaceId: string, kbId?: string): string {
  const ws = encodeURIComponent(workspaceId);
  if (!kbId) {
    return `/api/v1/workspaces/${ws}/knowledge-bases`;
  }
  return `/api/v1/workspaces/${ws}/knowledge-bases/${encodeURIComponent(kbId)}`;
}

export async function listKnowledgeBases(
  workspaceId: string,
  options?: { signal?: AbortSignal }
): Promise<KnowledgeBaseListResponse> {
  return apiClient<KnowledgeBaseListResponse>(buildWorkspaceKbBase(workspaceId), {
    method: 'GET',
    signal: options?.signal,
  });
}

export async function listKnowledgeDocuments(
  workspaceId: string,
  kbId: string,
  params?: { limit?: number; offset?: number; signal?: AbortSignal }
): Promise<KnowledgeDocumentListResponse> {
  const searchParams = new URLSearchParams();
  if (params?.limit !== undefined) {
    searchParams.set('limit', String(params.limit));
  }
  if (params?.offset !== undefined) {
    searchParams.set('offset', String(params.offset));
  }
  const qs = searchParams.toString();
  const base = `${buildWorkspaceKbBase(workspaceId, kbId)}/documents`;
  return apiClient<KnowledgeDocumentListResponse>(qs ? `${base}?${qs}` : base, {
    method: 'GET',
    signal: params?.signal,
  });
}

export async function getKnowledgeDocument(
  workspaceId: string,
  kbId: string,
  documentId: string,
  options?: { signal?: AbortSignal }
): Promise<KnowledgeDocumentDetail> {
  const path = `${buildWorkspaceKbBase(workspaceId, kbId)}/documents/${encodeURIComponent(documentId)}`;
  return apiClient<KnowledgeDocumentDetail>(path, {
    method: 'GET',
    signal: options?.signal,
  });
}

export async function uploadKnowledgeDocument(
  workspaceId: string,
  kbId: string,
  payload: KnowledgeDocumentUploadRequest
): Promise<KnowledgeDocumentUploadResponse> {
  const formData = new FormData();
  formData.append('file', payload.file);
  formData.append('title', payload.title);
  formData.append('category', payload.category);
  formData.append('slug', payload.slug);
  formData.append('version_label', payload.version_label);
  if (payload.summary !== undefined) {
    formData.append('summary', payload.summary);
  }
  if (payload.tags !== undefined) {
    formData.append('tags', payload.tags);
  }
  if (payload.change_summary !== undefined) {
    formData.append('change_summary', payload.change_summary);
  }

  return apiClient<KnowledgeDocumentUploadResponse>(
    `${buildWorkspaceKbBase(workspaceId, kbId)}/documents`,
    {
      method: 'POST',
      body: formData,
    }
  );
}

export async function searchKnowledgeBase(
  workspaceId: string,
  kbId: string,
  payload: KnowledgeSearchRequest
): Promise<KnowledgeSearchResponse> {
  return apiClient<KnowledgeSearchResponse>(
    `${buildWorkspaceKbBase(workspaceId, kbId)}/search`,
    {
      method: 'POST',
      body: payload,
    }
  );
}

export async function askKnowledgeBase(
  workspaceId: string,
  kbId: string,
  payload: KnowledgeAskRequest,
  options?: { signal?: AbortSignal }
): Promise<KnowledgeAskResponse> {
  return apiClient<KnowledgeAskResponse>(
    `${buildWorkspaceKbBase(workspaceId, kbId)}/ask`,
    {
      method: 'POST',
      body: payload,
      signal: options?.signal,
    }
  );
}

export async function publishKnowledgeDocument(
  workspaceId: string,
  kbId: string,
  documentId: string,
  payload: KnowledgeDocumentPublishRequest
): Promise<KnowledgeDocumentTransitionResponse> {
  const path = `${buildWorkspaceKbBase(workspaceId, kbId)}/documents/${encodeURIComponent(documentId)}/publish`;
  return apiClient<KnowledgeDocumentTransitionResponse>(path, {
    method: 'POST',
    body: payload,
  });
}

export async function unpublishKnowledgeDocument(
  workspaceId: string,
  kbId: string,
  documentId: string,
  payload: KnowledgeDocumentTransitionRequest
): Promise<KnowledgeDocumentTransitionResponse> {
  const path = `${buildWorkspaceKbBase(workspaceId, kbId)}/documents/${encodeURIComponent(documentId)}/unpublish`;
  return apiClient<KnowledgeDocumentTransitionResponse>(path, {
    method: 'POST',
    body: payload,
  });
}

export async function archiveKnowledgeDocument(
  workspaceId: string,
  kbId: string,
  documentId: string,
  payload: KnowledgeDocumentTransitionRequest
): Promise<KnowledgeDocumentTransitionResponse> {
  const path = `${buildWorkspaceKbBase(workspaceId, kbId)}/documents/${encodeURIComponent(documentId)}/archive`;
  return apiClient<KnowledgeDocumentTransitionResponse>(path, {
    method: 'POST',
    body: payload,
  });
}

export async function returnKnowledgeDocumentToDraft(
  workspaceId: string,
  kbId: string,
  documentId: string,
  payload: KnowledgeDocumentTransitionRequest
): Promise<KnowledgeDocumentTransitionResponse> {
  const path = `${buildWorkspaceKbBase(workspaceId, kbId)}/documents/${encodeURIComponent(documentId)}/return-to-draft`;
  return apiClient<KnowledgeDocumentTransitionResponse>(path, {
    method: 'POST',
    body: payload,
  });
}