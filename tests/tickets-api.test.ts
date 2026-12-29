/**
 * SupportFlow AI Ticket API Client Unit Tests.
 *
 * Runs on Node.js native test runner (node:test + node:assert).
 *
 * Validates:
 * 1. All six API client functions: listTickets, getTicket, getTicketMessages, createTicket, updateTicket, createTicketMessage.
 * 2. Proper endpoint path construction and workspace/ticket UUID URI encoding.
 * 3. Query parameter serialization using URLSearchParams (filters, pagination).
 * 4. Correct HTTP methods (GET, POST, PATCH).
 * 5. Request body JSON serialization and headers (Content-Type).
 * 6. Public vs. internal message visibility handling.
 * 7. In-memory access token attachment via Authorization: Bearer.
 * 8. Mutating method double-submit X-CSRF-Token injection via document.cookie.
 * 9. Handling of null associations (order: null, assigned_agent: null).
 * 10. Structured HTTP error parsing (ApiError status and detail preservation).
 * 11. Network failure propagation as status 0 ApiError.
 */

import { test, describe, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';

import { CSRF_COOKIE_NAME } from '../lib/api/csrf';
import { clearAccessToken, setAccessToken } from '../lib/api/token';
import { ApiError, _resetRefreshMutexForTesting } from '../lib/api/client';
import {
  createTicket,
  createTicketMessage,
  getTicket,
  getTicketMessages,
  listTickets,
  updateTicket,
} from '../lib/api/tickets';
import type {
  TicketCreateRequest,
  TicketDetailResponse,
  TicketListResponse,
  TicketMessageCreateRequest,
  TicketMessageListResponse,
  TicketMessageResponse,
  TicketResponse,
  TicketUpdateRequest,
} from '../lib/types/tickets';

const originalFetch = globalThis.fetch;

class MockCookieStore {
  private cookieStr = '';

  get cookie(): string {
    return this.cookieStr;
  }

  set cookie(val: string) {
    if (!val) {
      this.cookieStr = '';
      return;
    }
    const parts = val.split(';');
    const mainPair = parts[0].trim();
    if (mainPair.includes('=')) {
      const [key] = mainPair.split('=');
      const existing = this.cookieStr ? this.cookieStr.split(';').map((s) => s.trim()) : [];
      const filtered = existing.filter((c) => !c.startsWith(`${key}=`));
      filtered.push(mainPair);
      this.cookieStr = filtered.join('; ');
    }
  }

  clear(): void {
    this.cookieStr = '';
  }
}

const mockDoc = new MockCookieStore();

const TEST_WORKSPACE_ID = '42662193-fe0c-497c-8f0e-d63f5e11216c';
const TEST_TICKET_ID = '9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d';
const TEST_CUSTOMER_ID = 'ea5f44ed-24df-4cbc-97da-1be67a71e35c';
const TEST_ORDER_ID = '550e8400-e29b-41d4-a716-446655440000';
const TEST_AGENT_ID = '770e8400-e29b-41d4-a716-446655440001';

const sampleTicketResponse: TicketResponse = {
  id: TEST_TICKET_ID,
  display_id: 'TKT-1001',
  customer_id: TEST_CUSTOMER_ID,
  order_id: TEST_ORDER_ID,
  assigned_agent_id: TEST_AGENT_ID,
  subject: 'Damaged ceramic coffee dripper',
  status: 'open',
  priority: 'high',
  category: 'damaged_item',
  channel: 'email',
  sla_deadline: '2026-11-26T18:00:00Z',
  sla_remaining_minutes: 240,
  created_at: '2026-11-26T14:00:00Z',
  updated_at: '2026-11-26T14:00:00Z',
  customer: {
    id: TEST_CUSTOMER_ID,
    full_name: 'Marcus Vance',
    email: 'marcus.vance@example.com',
    tier: 'standard',
    lifetime_orders: 3,
    lifetime_spend_minor: 14950,
    currency: 'USD',
    phone: '+15551234567',
  },
  order: {
    id: TEST_ORDER_ID,
    order_number: 'ORD-2026-4412',
    status: 'delivered',
    order_date: '2026-11-20T10:00:00Z',
    delivered_date: '2026-11-24T16:00:00Z',
    currency: 'USD',
    total_minor: 4850,
    tracking_number: 'TRK-9876543210',
    carrier: 'fedex',
    items: [
      {
        id: '660e8400-e29b-41d4-a716-446655440002',
        sku: 'DRIP-CERAMIC-WHT',
        title: 'Ceramic Pour-Over Coffee Dripper - White',
        variant: 'White / 02 Size',
        quantity: 1,
        unit_price_minor: 4850,
        return_eligible: true,
        image_url: null,
      },
    ],
  },
  assigned_agent: {
    id: TEST_AGENT_ID,
    email: 'agent@supportflow.ai',
    full_name: 'Agent Sarah',
  },
};

const sampleTicketDetailResponse: TicketDetailResponse = {
  ...sampleTicketResponse,
  messages: [
    {
      id: '110e8400-e29b-41d4-a716-446655440010',
      ticket_id: TEST_TICKET_ID,
      author_type: 'customer',
      author_name: 'Marcus Vance',
      author_avatar: null,
      visibility: 'public',
      content: 'The box was dented and the dripper is cracked.',
      created_at: '2026-11-26T14:00:00Z',
    },
    {
      id: '110e8400-e29b-41d4-a716-446655440011',
      ticket_id: TEST_TICKET_ID,
      author_type: 'agent',
      author_name: 'Agent Sarah',
      author_avatar: null,
      visibility: 'internal',
      content: 'Checked photo, clear transit damage. Replacement authorized under carrier warranty.',
      created_at: '2026-11-26T14:15:00Z',
    },
  ],
};

describe('SupportFlow AI Ticket API Client', () => {
  beforeEach(() => {
    clearAccessToken();
    _resetRefreshMutexForTesting();
    (globalThis as unknown as { document: unknown }).document = mockDoc;
    mockDoc.clear();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    mockDoc.clear();
    clearAccessToken();
  });

  describe('1. listTickets', () => {
    test('calls GET /api/v1/workspaces/{workspace_id}/tickets with default parameters', async () => {
      let capturedUrl = '';
      let capturedOptions: RequestInit | undefined;

      globalThis.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
        capturedUrl = String(url);
        capturedOptions = init;
        const body: TicketListResponse = {
          items: [sampleTicketResponse],
          total: 1,
          limit: 50,
          offset: 0,
        };
        return new Response(JSON.stringify(body), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch;

      const result = await listTickets(TEST_WORKSPACE_ID);

      assert.equal(
        capturedUrl,
        `http://localhost:8001/api/v1/workspaces/${TEST_WORKSPACE_ID}/tickets`
      );
      assert.equal(capturedOptions?.method, 'GET');
      assert.equal(capturedOptions?.credentials, 'include');
      assert.equal(result.total, 1);
      assert.equal(result.items.length, 1);
      assert.equal(result.items[0].display_id, 'TKT-1001');
      assert.equal(result.items[0].customer?.full_name, 'Marcus Vance');
    });

    test('serializes all multi-attribute filter and pagination query parameters correctly', async () => {
      let capturedUrl = '';

      globalThis.fetch = (async (url: string | URL | Request) => {
        capturedUrl = String(url);
        const body: TicketListResponse = {
          items: [],
          total: 0,
          limit: 25,
          offset: 50,
        };
        return new Response(JSON.stringify(body), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch;

      await listTickets(TEST_WORKSPACE_ID, {
        status: 'open',
        priority: 'urgent',
        category: 'delivery_delay',
        channel: 'chat',
        customer_id: TEST_CUSTOMER_ID,
        assigned_agent_id: TEST_AGENT_ID,
        search: 'Tracking inquiry',
        limit: 25,
        offset: 50,
      });

      const parsed = new URL(capturedUrl);
      assert.equal(
        parsed.pathname,
        `/api/v1/workspaces/${TEST_WORKSPACE_ID}/tickets`
      );
      assert.equal(parsed.searchParams.get('status'), 'open');
      assert.equal(parsed.searchParams.get('priority'), 'urgent');
      assert.equal(parsed.searchParams.get('category'), 'delivery_delay');
      assert.equal(parsed.searchParams.get('channel'), 'chat');
      assert.equal(parsed.searchParams.get('customer_id'), TEST_CUSTOMER_ID);
      assert.equal(parsed.searchParams.get('assigned_agent_id'), TEST_AGENT_ID);
      assert.equal(parsed.searchParams.get('search'), 'Tracking inquiry');
      assert.equal(parsed.searchParams.get('limit'), '25');
      assert.equal(parsed.searchParams.get('offset'), '50');
    });

    test('attaches Authorization Bearer header when access token exists', async () => {
      setAccessToken('test.jwt.access_token');
      let capturedHeaders: Headers | undefined;

      globalThis.fetch = (async (_url: string | URL | Request, init?: RequestInit) => {
        capturedHeaders = new Headers(init?.headers);
        return new Response(
          JSON.stringify({ items: [], total: 0, limit: 50, offset: 0 }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }) as typeof fetch;

      await listTickets(TEST_WORKSPACE_ID);

      assert.ok(capturedHeaders);
      assert.equal(capturedHeaders.get('Authorization'), 'Bearer test.jwt.access_token');
    });

    test('encodes workspace UUID path segment safely', async () => {
      let capturedUrl = '';
      globalThis.fetch = (async (url: string | URL | Request) => {
        capturedUrl = String(url);
        return new Response(
          JSON.stringify({ items: [], total: 0, limit: 50, offset: 0 }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }) as typeof fetch;

      await listTickets('special id with spaces & chars');
      assert.ok(capturedUrl.includes('special%20id%20with%20spaces%20%26%20chars'));
    });
  });

  describe('2. getTicket', () => {
    test('calls GET /api/v1/workspaces/{workspace_id}/tickets/{ticket_id} and returns TicketDetailResponse', async () => {
      let capturedUrl = '';
      let capturedMethod = '';

      globalThis.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
        capturedUrl = String(url);
        capturedMethod = init?.method || 'GET';
        return new Response(JSON.stringify(sampleTicketDetailResponse), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch;

      const detail = await getTicket(TEST_WORKSPACE_ID, TEST_TICKET_ID);

      assert.equal(
        capturedUrl,
        `http://localhost:8001/api/v1/workspaces/${TEST_WORKSPACE_ID}/tickets/${TEST_TICKET_ID}`
      );
      assert.equal(capturedMethod, 'GET');
      assert.equal(detail.id, TEST_TICKET_ID);
      assert.equal(detail.display_id, 'TKT-1001');
      assert.equal(detail.messages.length, 2);
      assert.equal(detail.messages[0].visibility, 'public');
      assert.equal(detail.messages[1].visibility, 'internal');
      assert.equal(detail.customer?.email, 'marcus.vance@example.com');
      assert.equal(detail.order?.order_number, 'ORD-2026-4412');
      assert.equal(detail.order?.items[0].sku, 'DRIP-CERAMIC-WHT');
    });

    test('safely handles null order and agent associations without throwing', async () => {
      const ticketWithoutAssociations: TicketDetailResponse = {
        ...sampleTicketDetailResponse,
        order_id: null,
        assigned_agent_id: null,
        order: null,
        assigned_agent: null,
      };

      globalThis.fetch = (async () => {
        return new Response(JSON.stringify(ticketWithoutAssociations), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch;

      const result = await getTicket(TEST_WORKSPACE_ID, TEST_TICKET_ID);
      assert.equal(result.order_id, null);
      assert.equal(result.order, null);
      assert.equal(result.assigned_agent_id, null);
      assert.equal(result.assigned_agent, null);
      assert.ok(result.customer !== null);
    });
  });

  describe('3. getTicketMessages', () => {
    test('calls GET /api/v1/workspaces/{workspace_id}/tickets/{ticket_id}/messages with pagination', async () => {
      let capturedUrl = '';
      let capturedMethod = '';

      globalThis.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
        capturedUrl = String(url);
        capturedMethod = init?.method || 'GET';
        const body: TicketMessageListResponse = {
          items: sampleTicketDetailResponse.messages,
          total: 2,
          limit: 10,
          offset: 0,
        };
        return new Response(JSON.stringify(body), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch;

      const result = await getTicketMessages(TEST_WORKSPACE_ID, TEST_TICKET_ID, {
        limit: 10,
        offset: 0,
      });

      const parsed = new URL(capturedUrl);
      assert.equal(
        parsed.pathname,
        `/api/v1/workspaces/${TEST_WORKSPACE_ID}/tickets/${TEST_TICKET_ID}/messages`
      );
      assert.equal(parsed.searchParams.get('limit'), '10');
      assert.equal(parsed.searchParams.get('offset'), '0');
      assert.equal(capturedMethod, 'GET');
      assert.equal(result.total, 2);
      assert.equal(result.items.length, 2);
    });

    test('forwards AbortSignal to fetch', async () => {
      const controller = new AbortController();
      let capturedSignal: AbortSignal | null | undefined;

      globalThis.fetch = (async (_url: string | URL | Request, init?: RequestInit) => {
        capturedSignal = init?.signal;
        return new Response(
          JSON.stringify({
            items: [],
            total: 0,
            limit: 50,
            offset: 0,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }) as typeof fetch;

      await getTicketMessages(TEST_WORKSPACE_ID, TEST_TICKET_ID, {
        signal: controller.signal,
      });

      assert.equal(capturedSignal, controller.signal);
    });
  });

  describe('4. createTicket', () => {
    test('dispatches POST /api/v1/workspaces/{workspace_id}/tickets with CSRF and serialized body', async () => {
      mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_token_secret; path=/`;
      let capturedUrl = '';
      let capturedMethod = '';
      let capturedHeaders: Headers | undefined;
      let capturedBody = '';

      globalThis.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
        capturedUrl = String(url);
        capturedMethod = init?.method || '';
        capturedHeaders = new Headers(init?.headers);
        capturedBody = String(init?.body || '');
        return new Response(JSON.stringify(sampleTicketResponse), {
          status: 201,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch;

      const payload: TicketCreateRequest = {
        customer_id: TEST_CUSTOMER_ID,
        order_id: TEST_ORDER_ID,
        subject: 'Damaged ceramic coffee dripper',
        priority: 'high',
        category: 'damaged_item',
        channel: 'email',
        sla_deadline: '2026-11-26T18:00:00Z',
      };

      const created = await createTicket(TEST_WORKSPACE_ID, payload);

      assert.equal(
        capturedUrl,
        `http://localhost:8001/api/v1/workspaces/${TEST_WORKSPACE_ID}/tickets`
      );
      assert.equal(capturedMethod, 'POST');
      assert.ok(capturedHeaders);
      assert.equal(capturedHeaders.get('Content-Type'), 'application/json');
      assert.equal(capturedHeaders.get('X-CSRF-Token'), 'csrf_token_secret');

      const parsedBody = JSON.parse(capturedBody);
      assert.deepEqual(parsedBody, payload);
      assert.equal(created.display_id, 'TKT-1001');
      assert.equal(created.customer?.full_name, 'Marcus Vance');
      assert.equal(created.order?.order_number, 'ORD-2026-4412');
    });
  });

  describe('5. updateTicket', () => {
    test('dispatches PATCH /api/v1/workspaces/{workspace_id}/tickets/{ticket_id} with partial update and CSRF', async () => {
      mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_patch_valid; path=/`;
      let capturedUrl = '';
      let capturedMethod = '';
      let capturedHeaders: Headers | undefined;
      let capturedBody = '';

      const updatedTicket: TicketResponse = {
        ...sampleTicketResponse,
        status: 'resolved',
        priority: 'urgent',
      };

      globalThis.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
        capturedUrl = String(url);
        capturedMethod = init?.method || '';
        capturedHeaders = new Headers(init?.headers);
        capturedBody = String(init?.body || '');
        return new Response(JSON.stringify(updatedTicket), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch;

      const payload: TicketUpdateRequest = {
        status: 'resolved',
        priority: 'urgent',
      };

      const result = await updateTicket(TEST_WORKSPACE_ID, TEST_TICKET_ID, payload);

      assert.equal(
        capturedUrl,
        `http://localhost:8001/api/v1/workspaces/${TEST_WORKSPACE_ID}/tickets/${TEST_TICKET_ID}`
      );
      assert.equal(capturedMethod, 'PATCH');
      assert.ok(capturedHeaders);
      assert.equal(capturedHeaders.get('X-CSRF-Token'), 'csrf_patch_valid');
      assert.equal(capturedHeaders.get('Content-Type'), 'application/json');

      const parsedBody = JSON.parse(capturedBody);
      assert.deepEqual(parsedBody, { status: 'resolved', priority: 'urgent' });
      assert.equal(result.status, 'resolved');
      assert.equal(result.priority, 'urgent');
    });

    test('supports passing explicit null to clear order and agent associations', async () => {
      mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_null_test; path=/`;
      let capturedBody = '';

      globalThis.fetch = (async (_url: string | URL | Request, init?: RequestInit) => {
        capturedBody = String(init?.body || '');
        const disassociatedTicket: TicketResponse = {
          ...sampleTicketResponse,
          order_id: null,
          assigned_agent_id: null,
          order: null,
          assigned_agent: null,
        };
        return new Response(JSON.stringify(disassociatedTicket), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch;

      const payload: TicketUpdateRequest = {
        order_id: null,
        assigned_agent_id: null,
      };

      const result = await updateTicket(TEST_WORKSPACE_ID, TEST_TICKET_ID, payload);

      const parsed = JSON.parse(capturedBody);
      assert.equal(parsed.order_id, null);
      assert.equal(parsed.assigned_agent_id, null);
      assert.equal(result.order, null);
      assert.equal(result.assigned_agent, null);
    });
  });

  describe('6. createTicketMessage', () => {
    test('dispatches POST /api/v1/workspaces/{workspace_id}/tickets/{ticket_id}/messages for public note', async () => {
      mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_msg_token; path=/`;
      let capturedUrl = '';
      let capturedMethod = '';
      let capturedBody = '';

      const newMsgResponse: TicketMessageResponse = {
        id: '220e8400-e29b-41d4-a716-446655440020',
        ticket_id: TEST_TICKET_ID,
        author_type: 'agent',
        author_name: 'Agent Sarah',
        author_avatar: null,
        visibility: 'public',
        content: 'Your replacement order has been dispatched via FedEx.',
        created_at: '2026-11-26T15:00:00Z',
      };

      globalThis.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
        capturedUrl = String(url);
        capturedMethod = init?.method || '';
        capturedBody = String(init?.body || '');
        return new Response(JSON.stringify(newMsgResponse), {
          status: 201,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch;

      const payload: TicketMessageCreateRequest = {
        content: 'Your replacement order has been dispatched via FedEx.',
        visibility: 'public',
      };

      const result = await createTicketMessage(TEST_WORKSPACE_ID, TEST_TICKET_ID, payload);

      assert.equal(
        capturedUrl,
        `http://localhost:8001/api/v1/workspaces/${TEST_WORKSPACE_ID}/tickets/${TEST_TICKET_ID}/messages`
      );
      assert.equal(capturedMethod, 'POST');
      assert.deepEqual(JSON.parse(capturedBody), payload);
      assert.equal(result.visibility, 'public');
      assert.equal(result.author_type, 'agent');
    });

    test('supports creating internal staff note with visibility: internal', async () => {
      mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_msg_token; path=/`;
      let capturedBody = '';

      const internalMsgResponse: TicketMessageResponse = {
        id: '220e8400-e29b-41d4-a716-446655440021',
        ticket_id: TEST_TICKET_ID,
        author_type: 'agent',
        author_name: 'Agent Sarah',
        author_avatar: null,
        visibility: 'internal',
        content: 'Internal note: carrier claim filed under tracking #9876543210.',
        created_at: '2026-11-26T15:05:00Z',
      };

      globalThis.fetch = (async (_url: string | URL | Request, init?: RequestInit) => {
        capturedBody = String(init?.body || '');
        return new Response(JSON.stringify(internalMsgResponse), {
          status: 201,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch;

      const payload: TicketMessageCreateRequest = {
        content: 'Internal note: carrier claim filed under tracking #9876543210.',
        visibility: 'internal',
      };

      const result = await createTicketMessage(TEST_WORKSPACE_ID, TEST_TICKET_ID, payload);

      assert.equal(JSON.parse(capturedBody).visibility, 'internal');
      assert.equal(result.visibility, 'internal');
    });
  });

  describe('7. Error Handling and Resilience', () => {
    test('preserves structured 404 Ticket not found error from backend', async () => {
      globalThis.fetch = (async () => {
        return new Response(
          JSON.stringify({
            error: {
              code: 404,
              message: 'Ticket not found',
            },
          }),
          {
            status: 404,
            statusText: 'Not Found',
            headers: { 'Content-Type': 'application/json' },
          }
        );
      }) as typeof fetch;

      await assert.rejects(
        async () => {
          await getTicket(TEST_WORKSPACE_ID, 'non-existent-ticket-id');
        },
        (err: unknown) => {
          assert.ok(err instanceof ApiError);
          assert.equal(err.status, 404);
          assert.equal(err.message, 'Ticket not found');
          return true;
        }
      );
    });

    test('preserves 400 Bad Request error when order does not match customer', async () => {
      mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_test_400; path=/`;
      globalThis.fetch = (async () => {
        return new Response(
          JSON.stringify({
            error: {
              code: 400,
              message: 'Order not found or does not belong to customer',
            },
          }),
          {
            status: 400,
            statusText: 'Bad Request',
            headers: { 'Content-Type': 'application/json' },
          }
        );
      }) as typeof fetch;

      await assert.rejects(
        async () => {
          await createTicket(TEST_WORKSPACE_ID, {
            customer_id: TEST_CUSTOMER_ID,
            order_id: 'mismatched-order-id',
            subject: 'Invalid order link',
            category: 'damaged_item',
            sla_deadline: '2026-11-26T18:00:00Z',
          });
        },
        (err: unknown) => {
          assert.ok(err instanceof ApiError);
          assert.equal(err.status, 400);
          assert.equal(err.message, 'Order not found or does not belong to customer');
          return true;
        }
      );
    });

    test('preserves 403 Forbidden error for unauthorized visibility or action', async () => {
      mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_test_403; path=/`;
      globalThis.fetch = (async () => {
        return new Response(
          JSON.stringify({
            error: {
              code: 403,
              message: 'Insufficient permissions to set requested message visibility.',
            },
          }),
          {
            status: 403,
            statusText: 'Forbidden',
            headers: { 'Content-Type': 'application/json' },
          }
        );
      }) as typeof fetch;

      await assert.rejects(
        async () => {
          await createTicketMessage(TEST_WORKSPACE_ID, TEST_TICKET_ID, {
            content: 'Unauthorized internal note',
            visibility: 'internal',
          });
        },
        (err: unknown) => {
          assert.ok(err instanceof ApiError);
          assert.equal(err.status, 403);
          assert.equal(
            err.message,
            'Insufficient permissions to set requested message visibility.'
          );
          return true;
        }
      );
    });

    test('maps fetch network failure to status 0 Network Error', async () => {
      globalThis.fetch = (async () => {
        throw new TypeError('Failed to fetch');
      }) as typeof fetch;

      await assert.rejects(
        async () => {
          await listTickets(TEST_WORKSPACE_ID);
        },
        (err: unknown) => {
          assert.ok(err instanceof ApiError);
          assert.equal(err.status, 0);
          assert.equal(err.statusText, 'Network Error');
          assert.equal(err.message, 'Failed to fetch');
          return true;
        }
      );
    });
  });

  describe('8. Backend Schema Contract Conformance and Fixture Validation', () => {
    test('TicketResponse strictly adheres to authoritative FastAPI schema without invented fields', () => {
      const ticket = sampleTicketResponse;

      // Verify all authoritative backend fields exist and have correct types
      assert.equal(typeof ticket.id, 'string');
      assert.equal(typeof ticket.display_id, 'string');
      assert.equal(typeof ticket.customer_id, 'string');
      assert.equal(typeof ticket.order_id, 'string');
      assert.equal(typeof ticket.assigned_agent_id, 'string');
      assert.equal(typeof ticket.subject, 'string');
      assert.equal(ticket.status, 'open');
      assert.equal(ticket.priority, 'high');
      assert.equal(ticket.category, 'damaged_item');
      assert.equal(ticket.channel, 'email');
      assert.equal(typeof ticket.sla_deadline, 'string');
      assert.equal(typeof ticket.sla_remaining_minutes, 'number');
      assert.equal(typeof ticket.created_at, 'string');
      assert.equal(typeof ticket.updated_at, 'string');

      // Verify customer summary fields
      assert.ok(ticket.customer);
      assert.equal(typeof ticket.customer.id, 'string');
      assert.equal(typeof ticket.customer.full_name, 'string');
      assert.equal(typeof ticket.customer.email, 'string');
      assert.equal(typeof ticket.customer.tier, 'string');
      assert.equal(typeof ticket.customer.lifetime_orders, 'number');
      assert.equal(typeof ticket.customer.lifetime_spend_minor, 'number');
      assert.equal(typeof ticket.customer.currency, 'string');

      // Verify order summary fields
      assert.ok(ticket.order);
      assert.equal(typeof ticket.order.id, 'string');
      assert.equal(typeof ticket.order.order_number, 'string');
      assert.equal(typeof ticket.order.status, 'string');
      assert.equal(typeof ticket.order.order_date, 'string');
      assert.equal(typeof ticket.order.currency, 'string');
      assert.equal(typeof ticket.order.total_minor, 'number');
      assert.ok(Array.isArray(ticket.order.items));
      assert.equal(typeof ticket.order.items[0].sku, 'string');
      assert.equal(typeof ticket.order.items[0].title, 'string');
      assert.equal(typeof ticket.order.items[0].unit_price_minor, 'number');
      assert.equal(typeof ticket.order.items[0].return_eligible, 'boolean');

      // Verify assigned agent fields
      assert.ok(ticket.assigned_agent);
      assert.equal(typeof ticket.assigned_agent.id, 'string');
      assert.equal(typeof ticket.assigned_agent.email, 'string');
      assert.equal(typeof ticket.assigned_agent.full_name, 'string');

      // Strictly verify invented/legacy fields do NOT exist
      const raw = ticket as unknown as Record<string, unknown>;
      assert.equal(raw.ticket_number, undefined, 'ticket_number must not exist');
      assert.equal(raw.description, undefined, 'description must not exist');
      assert.equal(raw.workspace_id, undefined, 'workspace_id must not exist');
      assert.equal(raw.tags, undefined, 'tags must not exist');
      assert.equal(raw.resolved_at, undefined, 'resolved_at must not exist');
      assert.equal(raw.closed_at, undefined, 'closed_at must not exist');
    });

    test('TicketDetailResponse extends TicketResponse with messages without invented message_count', () => {
      const detail = sampleTicketDetailResponse;

      assert.ok(Array.isArray(detail.messages));
      assert.equal(detail.messages.length, 2);

      const msg = detail.messages[0];
      assert.equal(typeof msg.id, 'string');
      assert.equal(typeof msg.ticket_id, 'string');
      assert.equal(msg.author_type, 'customer');
      assert.equal(typeof msg.author_name, 'string');
      assert.equal(msg.author_avatar, null);
      assert.equal(msg.visibility, 'public');
      assert.equal(typeof msg.content, 'string');
      assert.equal(typeof msg.created_at, 'string');

      const rawMsg = msg as unknown as Record<string, unknown>;
      assert.equal(rawMsg.body, undefined, 'Message body alias must not exist on response');
      assert.equal(rawMsg.attachments, undefined, 'attachments must not exist on response');

      const rawDetail = detail as unknown as Record<string, unknown>;
      assert.equal(rawDetail.message_count, undefined, 'message_count must not exist on detail response');
    });

    test('TicketCreateRequest accepts exactly the backend required and optional fields', async () => {
      mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_create_exact; path=/`;
      let capturedBody: Record<string, unknown> = {};

      globalThis.fetch = (async (_url: string | URL | Request, init?: RequestInit) => {
        capturedBody = JSON.parse(String(init?.body || '{}'));
        return new Response(JSON.stringify(sampleTicketResponse), {
          status: 201,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch;

      const payload: TicketCreateRequest = {
        customer_id: TEST_CUSTOMER_ID,
        order_id: TEST_ORDER_ID,
        subject: 'Ceramic dripper cracked on delivery',
        priority: 'urgent',
        category: 'damaged_item',
        channel: 'web',
        sla_deadline: '2026-11-26T20:00:00Z',
      };

      await createTicket(TEST_WORKSPACE_ID, payload);

      assert.equal(capturedBody.customer_id, TEST_CUSTOMER_ID);
      assert.equal(capturedBody.order_id, TEST_ORDER_ID);
      assert.equal(capturedBody.subject, 'Ceramic dripper cracked on delivery');
      assert.equal(capturedBody.priority, 'urgent');
      assert.equal(capturedBody.category, 'damaged_item');
      assert.equal(capturedBody.channel, 'web');
      assert.equal(capturedBody.sla_deadline, '2026-11-26T20:00:00Z');
      assert.equal(capturedBody.description, undefined, 'description must not be in create payload');
      assert.equal(capturedBody.tags, undefined, 'tags must not be in create payload');
    });

    test('TicketUpdateRequest serializes allowed update fields and explicit nulls', async () => {
      mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_update_exact; path=/`;
      let capturedBody: Record<string, unknown> = {};

      globalThis.fetch = (async (_url: string | URL | Request, init?: RequestInit) => {
        capturedBody = JSON.parse(String(init?.body || '{}'));
        return new Response(JSON.stringify(sampleTicketResponse), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch;

      const payload: TicketUpdateRequest = {
        subject: 'Updated inquiry subject',
        status: 'pending',
        priority: 'low',
        category: 'product_inquiry',
        channel: 'phone',
        order_id: null,
        assigned_agent_id: null,
        sla_deadline: '2026-11-27T12:00:00Z',
      };

      await updateTicket(TEST_WORKSPACE_ID, TEST_TICKET_ID, payload);

      assert.equal(capturedBody.subject, 'Updated inquiry subject');
      assert.equal(capturedBody.status, 'pending');
      assert.equal(capturedBody.priority, 'low');
      assert.equal(capturedBody.category, 'product_inquiry');
      assert.equal(capturedBody.channel, 'phone');
      assert.equal(capturedBody.order_id, null);
      assert.equal(capturedBody.assigned_agent_id, null);
      assert.equal(capturedBody.sla_deadline, '2026-11-27T12:00:00Z');
      assert.equal(capturedBody.tags, undefined, 'tags must not be in update payload');
    });

    test('TicketMessageCreateRequest sends content and visibility without body or attachments', async () => {
      mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_msg_exact; path=/`;
      let capturedBody: Record<string, unknown> = {};

      globalThis.fetch = (async (_url: string | URL | Request, init?: RequestInit) => {
        capturedBody = JSON.parse(String(init?.body || '{}'));
        const msgRes: TicketMessageResponse = {
          id: '220e8400-e29b-41d4-a716-446655440099',
          ticket_id: TEST_TICKET_ID,
          author_type: 'agent',
          author_name: 'Agent Support',
          author_avatar: null,
          visibility: 'internal',
          content: 'Internal note for staff review',
          created_at: '2026-11-26T16:00:00Z',
        };
        return new Response(JSON.stringify(msgRes), {
          status: 201,
          headers: { 'Content-Type': 'application/json' },
        });
      }) as typeof fetch;

      const payload: TicketMessageCreateRequest = {
        content: 'Internal note for staff review',
        visibility: 'internal',
      };

      await createTicketMessage(TEST_WORKSPACE_ID, TEST_TICKET_ID, payload);

      assert.equal(capturedBody.content, 'Internal note for staff review');
      assert.equal(capturedBody.visibility, 'internal');
      assert.equal(capturedBody.body, undefined, 'body field must not be sent');
      assert.equal(capturedBody.attachments, undefined, 'attachments must not be sent');
    });
  });
});
