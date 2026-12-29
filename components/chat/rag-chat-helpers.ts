/**
 * Pure helper functions for stateless RAG chat validation, response mapping,
 * and claim-level citation resolution.
 */

import type {
  KnowledgeAskCitation,
  KnowledgeAskClaim,
  KnowledgeAskResponse,
} from '@/lib/types/knowledge';

export const MAX_RAG_QUERY_LENGTH = 2000;

export type RagQueryValidationResult =
  | { valid: true; query: string }
  | { valid: false; error: string };

export interface RagAssistantMessage {
  query: string;
  claims: KnowledgeAskClaim[];
  citations: KnowledgeAskCitation[];
  insufficientEvidence: boolean;
  model: string | null;
  totalTokens: number | null;
}

/**
 * Trim and validate a user question against the backend's 1..2000 char contract.
 * Never silently truncates input.
 */
export function validateRagQuery(raw: string): RagQueryValidationResult {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { valid: false, error: 'Please enter a question.' };
  }
  if (trimmed.length > MAX_RAG_QUERY_LENGTH) {
    return {
      valid: false,
      error: `Question must be ${MAX_RAG_QUERY_LENGTH} characters or fewer.`,
    };
  }
  return { valid: true, query: trimmed };
}

/**
 * Resolve a single claim's citation_ids against the citations returned in the
 * same KnowledgeAskResponse. Unknown IDs are ignored; no sources are fabricated.
 */
export function resolveClaimCitations(
  claim: KnowledgeAskClaim,
  citations: readonly KnowledgeAskCitation[]
): KnowledgeAskCitation[] {
  const byId = new Map<string, KnowledgeAskCitation>();
  for (const c of citations) {
    byId.set(c.citation_id, c);
  }

  const resolved: KnowledgeAskCitation[] = [];
  const seen = new Set<string>();
  for (const cid of claim.citation_ids) {
    if (seen.has(cid)) continue;
    const match = byId.get(cid);
    if (match) {
      seen.add(cid);
      resolved.push(match);
    }
  }
  return resolved;
}

/**
 * Map a KnowledgeAskResponse into a frontend-friendly assistant message.
 * Never fabricates claims when insufficient_evidence is true or claims are empty.
 */
export function mapAskResponseToAssistantMessage(
  response: KnowledgeAskResponse
): RagAssistantMessage {
  return {
    query: response.query,
    claims: response.insufficient_evidence ? [] : [...response.claims],
    citations: response.insufficient_evidence ? [] : [...response.citations],
    insufficientEvidence: response.insufficient_evidence,
    model: response.model,
    totalTokens: response.total_tokens,
  };
}

/**
 * Map API and network errors into safe, user-facing messages without leaking
 * backend internals or raw stack traces.
 */
export function formatRagApiError(err: unknown): string {
  if (
    typeof err === "object" &&
    err !== null &&
    "status" in err &&
    typeof (err as { status?: unknown }).status === "number"
  ) {
    const status = (err as { status: number }).status;
    if (status === 0) {
      return "Network error while contacting the knowledge base. Please check your connection and try again.";
    }
    switch (status) {
      case 401:
        return "Your session has expired. Please sign in again to continue.";
      case 403:
        return "You do not have permission to query this knowledge base.";
      case 404:
        return "The selected knowledge base could not be found.";
      case 422:
        return "Your question could not be processed. Please rephrase and try again.";
      case 502:
      case 503:
        return "The AI assistant is temporarily unavailable. Please try again in a moment.";
      default:
        return "Unable to get an answer right now. Please try again.";
    }
  }

  return "Network error while contacting the knowledge base. Please check your connection and try again.";
}
