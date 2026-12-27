import assert from 'node:assert/strict';
import { describe, it, test } from 'node:test';

import type { KnowledgeAskCitation, KnowledgeAskResponse } from '@/lib/types/knowledge';
import {
  MAX_RAG_QUERY_LENGTH,
  mapAskResponseToAssistantMessage,
  resolveClaimCitations,
  validateRagQuery,
} from './rag-chat-helpers';

const SAMPLE_CITATIONS: KnowledgeAskCitation[] = [
  {
    citation_id: 'C1',
    document_id: 'doc-1',
    document_title: 'Refund Policy',
    version_id: 'ver-1',
    chunk_id: 'chunk-1',
    chunk_index: 0,
    heading: 'Refunds',
    section_number: '1.1',
    similarity_score: 0.92,
    excerpt: 'Refunds are processed within 5 business days.',
  },
  {
    citation_id: 'C2',
    document_id: 'doc-2',
    document_title: 'Shipping SLA',
    version_id: 'ver-2',
    chunk_id: 'chunk-2',
    chunk_index: 1,
    heading: 'Returns',
    section_number: '2.3',
    similarity_score: 0.84,
    excerpt: 'Return shipping labels are valid for 14 days.',
  },
];

describe('rag-chat-helpers', () => {
  it('trims a valid query', () => {
    assert.deepEqual(validateRagQuery('  How do refunds work?  '), {
      valid: true,
      query: 'How do refunds work?',
    });
  });

  it('rejects empty queries', () => {
    assert.equal(validateRagQuery('').valid, false);
  });

  it('rejects whitespace-only queries', () => {
    assert.equal(validateRagQuery('   \n\t  ').valid, false);
  });

  it('rejects queries longer than 2,000 characters', () => {
    const res = validateRagQuery('a'.repeat(MAX_RAG_QUERY_LENGTH + 1));
    assert.equal(res.valid, false);
  });

  it('accepts a query exactly 2,000 characters long', () => {
    const exact = 'a'.repeat(MAX_RAG_QUERY_LENGTH);
    assert.deepEqual(validateRagQuery(exact), {
      valid: true,
      query: exact,
    });
  });

  it('maps a successful KnowledgeAskResponse', () => {
    const response: KnowledgeAskResponse = {
      knowledge_base_id: 'kb-1',
      query: 'How do refunds work?',
      claims: [{ text: 'Refunds take 5 business days.', citation_ids: ['C1'] }],
      citations: [SAMPLE_CITATIONS[0]],
      insufficient_evidence: false,
      model: 'gpt-6-luna',
      prompt_tokens: 100,
      completion_tokens: 25,
      total_tokens: 125,
    };
    const msg = mapAskResponseToAssistantMessage(response);
    assert.equal(msg.insufficientEvidence, false);
    assert.equal(msg.claims.length, 1);
    assert.equal(msg.citations[0].document_title, 'Refund Policy');
    assert.equal(msg.totalTokens, 125);
  });

  it('preserves multiple claims and their separate citation IDs', () => {
    const response: KnowledgeAskResponse = {
      knowledge_base_id: 'kb-1',
      query: 'Refunds and shipping?',
      claims: [
        { text: 'Refunds take 5 days.', citation_ids: ['C1'] },
        { text: 'Labels are valid for 14 days.', citation_ids: ['C2'] },
      ],
      citations: SAMPLE_CITATIONS,
      insufficient_evidence: false,
      model: 'gpt-6-luna',
      prompt_tokens: 120,
      completion_tokens: 40,
      total_tokens: 160,
    };
    const msg = mapAskResponseToAssistantMessage(response);
    assert.deepEqual(msg.claims[0].citation_ids, ['C1']);
    assert.deepEqual(msg.claims[1].citation_ids, ['C2']);
  });

  it('resolves citation references correctly', () => {
    const resolved = resolveClaimCitations(
      { text: 'Both apply.', citation_ids: ['C2', 'C1', 'C2'] },
      SAMPLE_CITATIONS
    );
    assert.equal(resolved.length, 2);
    assert.equal(resolved[0].citation_id, 'C2');
    assert.equal(resolved[0].document_title, 'Shipping SLA');
    assert.equal(resolved[1].citation_id, 'C1');
    assert.equal(resolved[1].excerpt, 'Refunds are processed within 5 business days.');
  });

  it('handles unknown citation IDs without fabricating sources', () => {
    const resolved = resolveClaimCitations(
      { text: 'Claim with unknown ID.', citation_ids: ['C99', 'C1'] },
      SAMPLE_CITATIONS
    );
    assert.equal(resolved.length, 1);
    assert.equal(resolved[0].citation_id, 'C1');
  });

  it('preserves insufficient-evidence responses without inventing assistant claims', () => {
    const response: KnowledgeAskResponse = {
      knowledge_base_id: 'kb-1',
      query: 'Unknown topic?',
      claims: [],
      citations: [],
      insufficient_evidence: true,
      model: null,
      prompt_tokens: null,
      completion_tokens: null,
      total_tokens: null,
    };
    const msg = mapAskResponseToAssistantMessage(response);
    assert.equal(msg.insufficientEvidence, true);
    assert.deepEqual(msg.claims, []);
    assert.deepEqual(msg.citations, []);
  });
});

import { formatRagApiError } from "@/components/chat/rag-chat-helpers";

test("formatRagApiError maps HTTP statuses safely", () => {
  assert.ok(formatRagApiError({ status: 401 }).includes("sign in"));
  assert.ok(formatRagApiError({ status: 403 }).includes("permission"));
  assert.ok(formatRagApiError({ status: 404 }).includes("not be found"));
  assert.ok(formatRagApiError({ status: 422 }).includes("rephrase"));
  assert.ok(formatRagApiError({ status: 502 }).includes("temporarily unavailable"));
  assert.ok(formatRagApiError({ status: 503 }).includes("temporarily unavailable"));
  assert.ok(formatRagApiError({ status: 500 }).includes("Unable to get an answer"));
});

test("formatRagApiError maps status 0 and non-HTTP errors to network error", () => {
  assert.ok(formatRagApiError({ status: 0 }).includes("Network error"));
  assert.ok(formatRagApiError(new Error("Failed to fetch")).includes("Network error"));
  assert.ok(formatRagApiError("unknown").includes("Network error"));
});
