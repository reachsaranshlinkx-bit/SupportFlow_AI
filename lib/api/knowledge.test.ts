import assert from 'node:assert/strict';
import { afterEach, describe, it } from 'node:test';

import { ApiError } from './client';
import {
  archiveKnowledgeDocument,
  askKnowledgeBase,
  getKnowledgeDocument,
  listKnowledgeBases,
  listKnowledgeDocuments,
  publishKnowledgeDocument,
  returnKnowledgeDocumentToDraft,
  searchKnowledgeBase,
  unpublishKnowledgeDocument,
  uploadKnowledgeDocument,
} from './knowledge';

const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
});

function mockFetchJson(status: number, data: unknown) {
  const calls: Array<{ url: string; init: RequestInit }> = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), init: init ?? {} });
    return new Response(JSON.stringify(data), {
      status,
      headers: { 'Content-Type': 'application/json' },
    });
  }) as typeof fetch;
  return calls;
}

describe('knowledge API client', () => {
  const wsId = 'ws-123';
  const kbId = 'kb-456';
  const docId = 'doc-789';

  it('lists knowledge bases with GET', async () => {
    const calls = mockFetchJson(200, { items: [] });
    const res = await listKnowledgeBases(wsId);
    assert.deepEqual(res, { items: [] });
    assert.equal(calls.length, 1);
    assert.ok(calls[0].url.endsWith('/api/v1/workspaces/ws-123/knowledge-bases'));
    assert.equal(calls[0].init.method, 'GET');
  });

  it('serializes pagination query params for listKnowledgeDocuments', async () => {
    const calls = mockFetchJson(200, { items: [], total: 0 });
    await listKnowledgeDocuments(wsId, kbId, { limit: 25, offset: 50 });
    assert.ok(
      calls[0].url.endsWith(
        '/api/v1/workspaces/ws-123/knowledge-bases/kb-456/documents?limit=25&offset=50'
      )
    );
    assert.equal(calls[0].init.method, 'GET');
  });

  it('fetches document details with GET', async () => {
    const calls = mockFetchJson(200, { id: docId });
    await getKnowledgeDocument(wsId, kbId, docId);
    assert.ok(
      calls[0].url.endsWith(
        '/api/v1/workspaces/ws-123/knowledge-bases/kb-456/documents/doc-789'
      )
    );
    assert.equal(calls[0].init.method, 'GET');
  });

  it('uploads document using FormData without manual Content-Type', async () => {
    const calls = mockFetchJson(201, { document_id: docId });
    const file = new File(['hello'], 'guide.txt', { type: 'text/plain' });

    await uploadKnowledgeDocument(wsId, kbId, {
      file,
      title: 'Guide',
      slug: 'guide',
      category: 'general',
      version_label: 'v1',
      tags: 'a,b',
    });

    assert.equal(calls[0].init.method, 'POST');
    assert.ok(calls[0].init.body instanceof FormData);

    const formData = calls[0].init.body as FormData;

    assert.equal(formData.get('title'), 'Guide');
    assert.equal(formData.get('slug'), 'guide');
    assert.equal(formData.get('category'), 'general');
    assert.equal(formData.get('version_label'), 'v1');
    assert.equal(formData.get('tags'), 'a,b');

    const headers = new Headers(calls[0].init.headers);
    assert.equal(headers.has('Content-Type'), false);
  });

  it('posts semantic search and RAG ask payloads', async () => {
    const searchCalls = mockFetchJson(200, {
      knowledge_base_id: kbId,
      query: 'refunds',
      citations: [],
    });
    await searchKnowledgeBase(wsId, kbId, { query: 'refunds', top_k: 5 });
    assert.ok(
      searchCalls[0].url.endsWith(
        '/api/v1/workspaces/ws-123/knowledge-bases/kb-456/search'
      )
    );
    assert.equal(
      searchCalls[0].init.body,
      JSON.stringify({ query: 'refunds', top_k: 5 })
    );

    const askCalls = mockFetchJson(200, {
      knowledge_base_id: kbId,
      query: 'refunds?',
      claims: [],
      citations: [],
      insufficient_evidence: true,
    });
    const controller = new AbortController();
    await askKnowledgeBase(
      wsId,
      kbId,
      { query: 'refunds?' },
      { signal: controller.signal }
    );
    assert.ok(
      askCalls[0].url.endsWith('/api/v1/workspaces/ws-123/knowledge-bases/kb-456/ask')
    );
    assert.equal(askCalls[0].init.signal, controller.signal);
  });

  it('posts publishing lifecycle transitions', async () => {
    const pubCalls = mockFetchJson(200, { status: 'published', revision: 2 });
    await publishKnowledgeDocument(wsId, kbId, docId, {
      expected_version_id: 'ver-1',
      expected_revision: 1,
    });
    assert.ok(pubCalls[0].url.endsWith('/documents/doc-789/publish'));

    const unpubCalls = mockFetchJson(200, { status: 'draft', revision: 3 });
    await unpublishKnowledgeDocument(wsId, kbId, docId, { expected_revision: 2 });
    assert.ok(unpubCalls[0].url.endsWith('/documents/doc-789/unpublish'));

    const archCalls = mockFetchJson(200, { status: 'archived', revision: 4 });
    await archiveKnowledgeDocument(wsId, kbId, docId, { expected_revision: 3 });
    assert.ok(archCalls[0].url.endsWith('/documents/doc-789/archive'));

    const retCalls = mockFetchJson(200, { status: 'draft', revision: 5 });
    await returnKnowledgeDocumentToDraft(wsId, kbId, docId, {
      expected_revision: 4,
    });
    assert.ok(retCalls[0].url.endsWith('/documents/doc-789/return-to-draft'));
  });

  it('propagates ApiError on HTTP failure', async () => {
    mockFetchJson(409, { detail: 'Revision conflict' });
    await assert.rejects(
      () =>
        publishKnowledgeDocument(wsId, kbId, docId, {
          expected_version_id: 'ver-1',
          expected_revision: 1,
        }),
      (err: unknown) =>
        err instanceof ApiError &&
        err.status === 409 &&
        err.message === 'Revision conflict'
    );
  });
});
