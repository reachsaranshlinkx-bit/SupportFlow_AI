/**
 * TypeScript contracts for SupportFlow AI Knowledge Base, Search, RAG, and Publishing APIs.
 * Mirrors backend/app/schemas/knowledge.py.
 */

export type KnowledgeDocumentStatus =
  | 'draft'
  | 'under_review'
  | 'published'
  | 'archived';

export type KnowledgeProcessingStatus =
  | 'pending'
  | 'extracting'
  | 'chunking'
  | 'embedding'
  | 'indexed'
  | 'failed';

export type KnowledgeSourceType = 'editor' | 'upload' | 'import';

export interface KnowledgeBase {
  id: string;
  workspace_id: string;
  name: string;
  slug: string;
  description: string | null;
  is_default: boolean;
  created_at: string;
  updated_at: string;
}

export interface KnowledgeBaseListResponse {
  items: KnowledgeBase[];
}

export interface KnowledgeDocumentVersion {
  id: string;
  document_id: string;
  workspace_id: string;
  version_number: number;
  version_label: string;
  source_type: KnowledgeSourceType;
  processing_status: KnowledgeProcessingStatus;
  mime_type: string | null;
  size_bytes: number | null;
  original_filename: string | null;
  created_at: string;
}

export interface KnowledgeDocumentUploadRequest {
  file: File;
  title: string;
  slug: string;
  category: string;
  version_label: string;
  summary?: string;
  tags?: string;
  change_summary?: string;
}

export interface KnowledgeDocumentUploadResponse {
  document_id: string;
  knowledge_base_id: string;
  workspace_id: string;
  display_id: string;
  title: string;
  slug: string;
  category: string;
  status: KnowledgeDocumentStatus;
  tags: string[];
  summary: string | null;
  created_at: string;
  version: KnowledgeDocumentVersion;
}

export interface KnowledgeDocumentSummary {
  id: string;
  knowledge_base_id: string;
  workspace_id: string;
  display_id: string;
  title: string;
  slug: string;
  category: string;
  status: KnowledgeDocumentStatus;
  tags: string[];
  summary: string | null;
  current_version_id: string | null;
  processing_status: KnowledgeProcessingStatus | null;
  created_at: string;
  updated_at: string;
}

export interface KnowledgeDocumentListResponse {
  items: KnowledgeDocumentSummary[];
  total: number;
}

export interface KnowledgeDocumentDetail {
  id: string;
  knowledge_base_id: string;
  workspace_id: string;
  display_id: string;
  title: string;
  slug: string;
  category: string;
  status: KnowledgeDocumentStatus;
  tags: string[];
  summary: string | null;
  created_at: string;
  updated_at: string;
  revision: number;
  published_version_id: string | null;
  published_at: string | null;
  published_by_user_id: string | null;
  current_version: KnowledgeDocumentVersion | null;
}

export interface KnowledgeSearchRequest {
  query: string;
  top_k?: number | null;
}

export interface KnowledgeSearchCitation {
  document_id: string;
  document_title: string;
  version_id: string;
  chunk_id: string;
  chunk_index: number;
  heading: string | null;
  section_number: string | null;
  similarity_score: number;
  excerpt: string;
}

export interface KnowledgeSearchResponse {
  knowledge_base_id: string;
  query: string;
  citations: KnowledgeSearchCitation[];
}

export interface KnowledgeAskRequest {
  query: string;
  top_k?: number | null;
}

export interface KnowledgeAskClaim {
  text: string;
  citation_ids: string[];
}

export interface KnowledgeAskCitation {
  citation_id: string;
  document_id: string;
  document_title: string;
  version_id: string;
  chunk_id: string;
  chunk_index: number;
  heading: string | null;
  section_number: string | null;
  similarity_score: number;
  excerpt: string;
}

export interface KnowledgeAskResponse {
  knowledge_base_id: string;
  query: string;
  claims: KnowledgeAskClaim[];
  citations: KnowledgeAskCitation[];
  insufficient_evidence: boolean;
  model: string | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
}

export interface KnowledgeDocumentPublishRequest {
  expected_version_id: string;
  expected_revision: number;
}

export interface KnowledgeDocumentTransitionRequest {
  expected_revision: number;
}

export interface KnowledgeDocumentTransitionResponse {
  document_id: string;
  workspace_id: string;
  knowledge_base_id: string;
  status: KnowledgeDocumentStatus;
  current_version_id: string | null;
  published_version_id: string | null;
  revision: number;
  idempotent: boolean;
}
