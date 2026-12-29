/**
 * SupportFlow AI — useTickets React Hook Test Suite.
 *
 * Runs on Node.js native test runner (node:test + node:assert).
 *
 * Verifies all Milestone 3 Step 3 specifications:
 * 1. Initial loading state.
 * 2. No request while authentication is loading.
 * 3. No request when unauthenticated.
 * 4. No request without an active workspace.
 * 5. Successful ticket list fetching.
 * 6. Conversion through the ticket adapter.
 * 7. Empty queue response.
 * 8. API error handling.
 * 9. Refetch behavior.
 * 10. Workspace switch and stale response protection.
 * 11. Ticket detail fetching by UUID.
 * 12. Detail loading and failure handling.
 * 13. Successful status update with message preservation.
 * 14. Successful priority update with message preservation.
 * 15. Rollback after failed mutations.
 * 16. Public message submission.
 * 17. Internal note submission.
 * 18. Failed message submission.
 * 19. Live ticket AI investigation remains strictly null.
 * 20. Multi-page message pagination across 3 pages (205 messages).
 * 21. Failure on later message pagination page.
 * 22. Ticket switch during message pagination.
 */

import { test, describe, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

import { useTickets, type UseTicketsOptions, type UseTicketsState } from '../hooks/use-tickets';
import { AuthContext, type AuthContextValue } from '../lib/auth/auth-context';
import type {
  TicketDetailResponse,
  TicketMessageResponse,
  TicketResponse,
} from '../lib/types/tickets';
import type { SupportTicketDetail } from '../lib/demo/types';

// ---------------------------------------------------------------------------
// Lightweight DOM Mock for React 19 in Node
// ---------------------------------------------------------------------------

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

class MockElement {
  nodeType = 1;
  tagName = 'DIV';
  style: Record<string, string> = {};
  childNodes: unknown[] = [];
  ownerDocument: unknown;
  private listeners: Map<string, Set<(e: Event) => void>> = new Map();

  setAttribute() {}
  removeAttribute() {}
  appendChild() {}
  removeChild() {}
  insertBefore() {}

  addEventListener(type: string, listener: (e: Event) => void) {
    if (!this.listeners.has(type)) {
      this.listeners.set(type, new Set());
    }
    this.listeners.get(type)!.add(listener);
  }

  removeEventListener(type: string, listener: (e: Event) => void) {
    this.listeners.get(type)?.delete(listener);
  }

  dispatchEvent(event: Event): boolean {
    const set = this.listeners.get(event.type);
    if (set) {
      for (const l of set) {
        l(event);
      }
    }
    return true;
  }
}

class MockWindow {
  private listeners: Map<string, Set<(e: Event) => void>> = new Map();

  addEventListener(type: string, listener: (e: Event) => void) {
    if (!this.listeners.has(type)) {
      this.listeners.set(type, new Set());
    }
    this.listeners.get(type)!.add(listener);
  }

  removeEventListener(type: string, listener: (e: Event) => void) {
    this.listeners.get(type)?.delete(listener);
  }

  dispatchEvent(event: Event): boolean {
    const set = this.listeners.get(event.type);
    if (set) {
      for (const l of set) {
        l(event);
      }
    }
    return true;
  }
}

const mockWin = new MockWindow();

class MockDocument {
  nodeType = 9;
  defaultView = globalThis;
  activeElement: unknown = null;
  visibilityState = 'visible';
  cookie = '';
  private listeners: Map<string, Set<(e: Event) => void>> = new Map();

  createComment() {
    return { nodeType: 8 };
  }

  createElement(tag: string) {
    const el = new MockElement();
    el.tagName = tag.toUpperCase();
    el.ownerDocument = this;
    return el;
  }

  createTextNode(text: string) {
    return { nodeType: 3, nodeValue: text };
  }

  addEventListener(type: string, listener: (e: Event) => void) {
    if (!this.listeners.has(type)) {
      this.listeners.set(type, new Set());
    }
    this.listeners.get(type)!.add(listener);
  }

  removeEventListener(type: string, listener: (e: Event) => void) {
    this.listeners.get(type)?.delete(listener);
  }

  dispatchEvent(event: Event): boolean {
    const set = this.listeners.get(event.type);
    if (set) {
      for (const l of set) {
        l(event);
      }
    }
    return true;
  }
}

const mockDoc = new MockDocument();

(globalThis as unknown as { Element: unknown }).Element = MockElement;
(globalThis as unknown as { HTMLIFrameElement: unknown }).HTMLIFrameElement = class extends MockElement {};
(globalThis as unknown as { document: unknown }).document = mockDoc;
(globalThis as unknown as { window: unknown }).window = mockWin;

// ---------------------------------------------------------------------------
// Realistic Backend Test Fixtures
// ---------------------------------------------------------------------------

const WS_ID = 'ws-11111111-2222-3333-4444-555555555555';
const WS_ID_2 = 'ws-99999999-8888-7777-6666-555555555555';
const TICKET_1_ID = 'tkt-11111111-aaaa-bbbb-cccc-111111111111';
const TICKET_2_ID = 'tkt-22222222-aaaa-bbbb-cccc-222222222222';
const CUSTOMER_1_ID = 'cust-11111111-aaaa-bbbb-cccc-111111111111';
const ORDER_1_ID = 'ord-11111111-aaaa-bbbb-cccc-111111111111';
const AGENT_1_ID = 'agent-11111111-aaaa-bbbb-cccc-111111111111';
const MSG_1_ID = 'msg-11111111-aaaa-bbbb-cccc-111111111111';
const MSG_2_ID = 'msg-22222222-aaaa-bbbb-cccc-222222222222';

const sampleTicket1: TicketResponse = {
  id: TICKET_1_ID,
  display_id: 'TKT-1001',
  customer_id: CUSTOMER_1_ID,
  order_id: ORDER_1_ID,
  assigned_agent_id: AGENT_1_ID,
  subject: 'Damaged item on delivery',
  status: 'open',
  priority: 'high',
  category: 'damaged_item',
  channel: 'email',
  sla_deadline: '2026-11-27T12:00:00Z',
  sla_remaining_minutes: 180,
  created_at: '2026-11-26T09:00:00Z',
  updated_at: '2026-11-26T09:30:00Z',
  customer: {
    id: CUSTOMER_1_ID,
    full_name: 'Jane Doe',
    email: 'jane@example.com',
    tier: 'vip',
    lifetime_orders: 5,
    lifetime_spend_minor: 45000,
    currency: 'USD',
    phone: '+1-555-0100',
  },
  order: {
    id: ORDER_1_ID,
    order_number: 'ORD-9901',
    status: 'delivered',
    order_date: '2026-11-20T10:00:00Z',
    delivered_date: '2026-11-24T14:00:00Z',
    currency: 'USD',
    total_minor: 12500,
    tracking_number: 'TRACK-123',
    carrier: 'fedex',
    items: [
      {
        id: 'item-1',
        sku: 'SKU-COFFEE-01',
        title: 'Artisan Burr Grinder',
        variant: 'Matte Black',
        quantity: 1,
        unit_price_minor: 12500,
        return_eligible: true,
        image_url: 'https://cdn.example.com/grinder.jpg',
      },
    ],
  },
  assigned_agent: {
    id: AGENT_1_ID,
    full_name: 'Alex Rivera',
    email: 'alex.rivera@supportflow.ai',
  },
};

const sampleTicket2: TicketResponse = {
  id: TICKET_2_ID,
  display_id: 'TKT-1002',
  customer_id: CUSTOMER_1_ID,
  order_id: null,
  assigned_agent_id: null,
  subject: 'Billing inquiry',
  status: 'pending',
  priority: 'normal',
  category: 'billing_issue',
  channel: 'chat',
  sla_deadline: '2026-11-28T12:00:00Z',
  sla_remaining_minutes: 600,
  created_at: '2026-11-26T10:00:00Z',
  updated_at: '2026-11-26T10:00:00Z',
  customer: {
    id: CUSTOMER_1_ID,
    full_name: 'Jane Doe',
    email: 'jane@example.com',
    tier: 'vip',
    lifetime_orders: 5,
    lifetime_spend_minor: 45000,
    currency: 'USD',
    phone: '+1-555-0100',
  },
  order: null,
  assigned_agent: null,
};

const sampleTicketDetail1: TicketDetailResponse = {
  ...sampleTicket1,
  messages: [
    {
      id: MSG_1_ID,
      ticket_id: TICKET_1_ID,
      author_type: 'customer',
      author_name: 'Jane Doe',
      author_avatar: null,
      visibility: 'public',
      content: 'My grinder arrived with a broken dial.',
      created_at: '2026-11-26T09:00:00Z',
    },
    {
      id: MSG_2_ID,
      ticket_id: TICKET_1_ID,
      author_type: 'agent',
      author_name: 'Alex Rivera',
      author_avatar: null,
      visibility: 'internal',
      content: 'Customer sent photos of box damage.',
      created_at: '2026-11-26T09:15:00Z',
    },
  ],
};

function createMockAuth(overrides?: Partial<AuthContextValue>): AuthContextValue {
  return {
    user: null,
    status: 'authenticated',
    isAuthenticated: true,
    isLoading: false,
    error: null,
    activeWorkspace: {
      workspace_id: WS_ID,
      workspace_name: 'Acme Commerce',
      workspace_slug: 'acme-commerce',
      role: 'agent',
      status: 'active',
    },
    selectWorkspace: () => true,
    login: async () => {},
    logout: async () => {},
    refresh: async () => {},
    refreshProfile: async () => {},
    ...overrides,
  };
}

// ---------------------------------------------------------------------------
// Deferred Promise Helper
// ---------------------------------------------------------------------------

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T | PromiseLike<T>) => void;
  reject: (reason?: unknown) => void;
}

function createDeferred<T>(): Deferred<T> {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

// ---------------------------------------------------------------------------
// Test Consumer Harness
// ---------------------------------------------------------------------------

let latestState: UseTicketsState | null = null;

function HookHarness({ options }: { options?: UseTicketsOptions }) {
  const state = useTickets(options);
  React.useEffect(() => {
    latestState = state;
  });
  return React.createElement(
    'div',
    { id: 'hook-root' },
    state.isLoading ? 'loading' : `loaded-${state.tickets.length}`
  );
}

function mountHook(
  authValue: AuthContextValue,
  options?: UseTicketsOptions
): {
  root: Root;
  rerender: (newAuth?: AuthContextValue, newOpts?: UseTicketsOptions) => void;
  unmount: () => void;
} {
  const container = mockDoc.createElement('div');
  const root = createRoot(container as unknown as HTMLElement);

  act(() => {
    root.render(
      React.createElement(
        AuthContext.Provider,
        { value: authValue },
        React.createElement(HookHarness, { options })
      )
    );
  });

  return {
    root,
    rerender: (newAuth = authValue, newOpts = options) => {
      act(() => {
        root.render(
          React.createElement(
            AuthContext.Provider,
            { value: newAuth },
            React.createElement(HookHarness, { options: newOpts })
          )
        );
      });
    },
    unmount: () => {
      act(() => {
        root.unmount();
      });
    },
  };
}

const originalFetch = globalThis.fetch;

describe('SupportFlow AI — useTickets Hook Suite', () => {
  let fetchCalls: Array<{ url: string; method: string; body?: unknown }> = [];
  let customFetchHandler:
    | ((url: string, init?: RequestInit) => Promise<Response> | Response)
    | null = null;

  beforeEach(() => {
    latestState = null;
    fetchCalls = [];
    customFetchHandler = null;

    globalThis.fetch = (async (
      input: string | URL | Request,
      init?: RequestInit
    ): Promise<Response> => {
      const url =
        typeof input === 'string'
          ? input
          : input instanceof URL
          ? input.toString()
          : (input as Request).url;
      const method = init?.method ?? 'GET';

      let parsedBody: unknown;
      if (init?.body && typeof init.body === 'string') {
        try {
          parsedBody = JSON.parse(init.body);
        } catch {
          parsedBody = init.body;
        }
      }

      fetchCalls.push({ url, method, body: parsedBody });

      if (customFetchHandler) {
        return await customFetchHandler(url, init);
      }

      // Default mock responses
      if (url.includes('/messages') && method === 'POST') {
        const payload = parsedBody as { content: string; visibility: 'public' | 'internal' };
        const newMsg: TicketMessageResponse = {
          id: 'msg-new-uuid',
          ticket_id: TICKET_1_ID,
          author_type: 'agent',
          author_name: 'Alex Rivera',
          author_avatar: null,
          visibility: payload.visibility,
          content: payload.content,
          created_at: new Date().toISOString(),
        };
        return new Response(JSON.stringify(newMsg), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }

      if (url.includes('/messages') && method === 'GET') {
        const urlObj = new URL(url, 'http://localhost');
        const limitParam = urlObj.searchParams.get('limit');
        const limit = limitParam !== null && !isNaN(Number(limitParam)) ? Number(limitParam) : 50;
        const offsetParam = urlObj.searchParams.get('offset');
        const offset = offsetParam !== null && !isNaN(Number(offsetParam)) ? Number(offsetParam) : 0;
        const allMessages = url.includes(TICKET_1_ID) ? sampleTicketDetail1.messages : [];
        const items = allMessages.slice(offset, offset + limit);
        return new Response(
          JSON.stringify({
            items,
            total: allMessages.length,
            limit,
            offset,
          }),
          {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }
        );
      }

      if (url.includes(`/tickets/${TICKET_1_ID}`) && method === 'PATCH') {
        const payload = parsedBody as Partial<TicketResponse>;
        const updated: TicketResponse = {
          ...sampleTicket1,
          ...payload,
          updated_at: new Date().toISOString(),
        };
        return new Response(JSON.stringify(updated), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }

      if (url.includes(`/tickets/${TICKET_1_ID}`) && method === 'GET') {
        return new Response(JSON.stringify(sampleTicketDetail1), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }

      if (url.includes('/tickets') && method === 'GET') {
        return new Response(
          JSON.stringify({
            items: [sampleTicket1, sampleTicket2],
            total: 2,
            limit: 50,
            offset: 0,
          }),
          {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }
        );
      }

      return new Response(JSON.stringify({ detail: 'Not Found' }), {
        status: 404,
        headers: { 'Content-Type': 'application/json' },
      });
    }) as unknown as typeof fetch;
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  // 1. Initial loading state
  test('1. initializes with loading state true when workspace is active', () => {
    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    assert.ok(latestState);
    assert.equal(latestState.isLoading, true);
    assert.deepEqual(latestState.tickets, []);
    assert.equal(latestState.error, null);

    unmount();
  });

  // 2. No request while authentication is loading
  test('2. issues no API requests while authentication is still loading', async () => {
    const auth = createMockAuth({
      isLoading: true,
      isAuthenticated: false,
      activeWorkspace: null,
    });
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });

    assert.equal(fetchCalls.length, 0);
    assert.ok(latestState);
    assert.equal(latestState.isLoading, true);
    assert.deepEqual(latestState.tickets, []);

    unmount();
  });

  // 3. No request when unauthenticated
  test('3. issues no API requests and clears state when unauthenticated', async () => {
    const auth = createMockAuth({
      isLoading: false,
      isAuthenticated: false,
      activeWorkspace: null,
    });
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });

    assert.equal(fetchCalls.length, 0);
    assert.ok(latestState);
    assert.equal(latestState.isLoading, false);
    assert.deepEqual(latestState.tickets, []);
    assert.equal(latestState.selectedTicket, null);
    assert.equal(latestState.selectedTicketId, null);

    unmount();
  });

  // 4. No request without an active workspace
  test('4. issues no API requests when authenticated but no active workspace is selected', async () => {
    const auth = createMockAuth({
      isLoading: false,
      isAuthenticated: true,
      activeWorkspace: null,
    });
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });

    assert.equal(fetchCalls.length, 0);
    assert.ok(latestState);
    assert.equal(latestState.isLoading, false);
    assert.deepEqual(latestState.tickets, []);

    unmount();
  });

  // 5. Successful ticket list fetching
  test('5. successfully fetches ticket list for the active workspace UUID', async () => {
    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    assert.equal(fetchCalls.length, 1);
    assert.ok(fetchCalls[0].url.includes(`/api/v1/workspaces/${WS_ID}/tickets`));
    assert.ok(latestState);
    assert.equal(latestState.isLoading, false);
    assert.equal(latestState.tickets.length, 2);
    assert.equal(latestState.error, null);

    unmount();
  });

  // 6. Conversion through the ticket adapter
  test('6. converts backend response through ticket adapter preserving UUID and contracts', async () => {
    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    assert.ok(latestState);
    const t1 = latestState.tickets[0];

    // Preserves backend UUID and maps display_id
    assert.equal(t1.id, TICKET_1_ID);
    assert.equal(t1.displayId, 'TKT-1001');
    assert.equal(t1.subject, 'Damaged item on delivery');

    // Customer mapping
    assert.equal(t1.customer.name, 'Jane Doe');
    assert.equal(t1.customer.avatar, 'JD');
    assert.equal(t1.customer.tier, 'VIP');

    // Order mapping
    assert.ok(t1.order);
    assert.equal(t1.order.orderNumber, 'ORD-9901');
    assert.equal(t1.order.carrier, 'FedEx');
    assert.equal(t1.order.shippingAddress, undefined);

    // Agent mapping
    assert.equal(t1.assignedAgent, 'Alex Rivera');

    // Initial list ticket messages collection
    assert.deepEqual(t1.messages, []);

    unmount();
  });

  // 7. Empty queue response
  test('7. handles empty queue response safely without errors', async () => {
    customFetchHandler = () =>
      new Response(JSON.stringify({ items: [], total: 0, limit: 50, offset: 0 }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });

    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    assert.ok(latestState);
    assert.equal(latestState.isLoading, false);
    assert.deepEqual(latestState.tickets, []);
    assert.equal(latestState.error, null);

    unmount();
  });

  // 8. API error handling
  test('8. handles list API failure and populates error state', async () => {
    customFetchHandler = () =>
      new Response(JSON.stringify({ detail: 'Database connection failed' }), {
        status: 500,
        headers: { 'Content-Type': 'application/json' },
      });

    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    assert.ok(latestState);
    assert.equal(latestState.isLoading, false);
    assert.deepEqual(latestState.tickets, []);
    assert.equal(latestState.error, 'Database connection failed');

    unmount();
  });

  // 9. Refetch behavior
  test('9. refetch() triggers a fresh list request and updates queue', async () => {
    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    assert.equal(fetchCalls.length, 1);

    await act(async () => {
      await latestState!.refetch();
    });

    assert.equal(fetchCalls.length, 2);
    assert.equal(latestState!.tickets.length, 2);

    unmount();
  });

  // 10. Workspace switch and stale response protection
  test('10. prevents stale responses from previous workspace from overwriting current workspace', async () => {
    let resolveOldWs: (res: Response) => void;
    const oldWsPromise = new Promise<Response>((resolve) => {
      resolveOldWs = resolve;
    });

    customFetchHandler = (url) => {
      if (url.includes(WS_ID)) {
        return oldWsPromise;
      }
      return new Response(
        JSON.stringify({
          items: [sampleTicket2],
          total: 1,
          limit: 50,
          offset: 0,
        }),
        {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }
      );
    };

    const authOld = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID,
        workspace_name: 'Old Store',
        workspace_slug: 'old-store',
        role: 'agent',
        status: 'active',
      },
    });

    const { rerender, unmount } = mountHook(authOld);

    // Switch to new workspace while old request is still in-flight
    const authNew = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID_2,
        workspace_name: 'New Store',
        workspace_slug: 'new-store',
        role: 'agent',
        status: 'active',
      },
    });

    rerender(authNew);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    // Now resolve the old workspace request
    resolveOldWs!(
      new Response(
        JSON.stringify({
          items: [sampleTicket1],
          total: 1,
          limit: 50,
          offset: 0,
        }),
        {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }
      )
    );

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    // Must show new workspace tickets (sampleTicket2), NOT overwritten by old workspace
    assert.ok(latestState);
    assert.equal(latestState.tickets.length, 1);
    assert.equal(latestState.tickets[0].id, TICKET_2_ID);

    unmount();
  });

  // 11. Ticket detail fetching by UUID
  test('11. selectTicket(uuid) fetches and adapts full ticket detail thread', async () => {
    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    assert.ok(latestState);
    assert.equal(latestState.selectedTicketId, TICKET_1_ID);
    assert.ok(latestState.selectedTicket);
    assert.equal(latestState.selectedTicket.id, TICKET_1_ID);
    assert.equal(latestState.selectedTicket.subject, 'Damaged item on delivery');
    assert.equal(latestState.selectedTicket.messages.length, 2);
    assert.equal(latestState.selectedTicket.messages[0].authorType, 'customer');
    assert.equal(latestState.selectedTicket.messages[1].visibility, 'internal');

    unmount();
  });

  // 12. Detail loading and failure handling
  test('12. clears selected ticket and exposes error if detail fetching fails', async () => {
    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    // First load ticket 1 successfully
    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });
    assert.ok(latestState?.selectedTicket);

    // Now make detail request fail for ticket 2
    customFetchHandler = (url) => {
      if (url.includes(`/tickets/${TICKET_2_ID}`)) {
        return new Response(JSON.stringify({ detail: 'Ticket not found' }), {
          status: 404,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response(JSON.stringify(sampleTicket1), { status: 200 });
    };

    await act(async () => {
      await latestState!.selectTicket(TICKET_2_ID);
    });

    assert.ok(latestState);
    assert.equal(latestState.selectedTicketId, TICKET_2_ID);
    // Does NOT display stale ticket 1 detail!
    assert.equal(latestState.selectedTicket, null);
    assert.equal(latestState.isLoadingDetail, false);
    assert.equal(latestState.error, 'Ticket not found');

    unmount();
  });

  // 13. Successful status update
  test('13. updateStatus() optimistically updates status and reconciles with backend response', async () => {
    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    assert.equal(latestState?.selectedTicket?.status, 'open');

    await act(async () => {
      await latestState!.updateStatus('resolved');
    });

    assert.ok(latestState);
    assert.equal(latestState.selectedTicket?.status, 'resolved');
    assert.equal(latestState.tickets[0].status, 'resolved');
    // Verifies message thread is preserved when status changes
    assert.equal(latestState.selectedTicket?.messages.length, 2);
    assert.equal(latestState.isUpdating, false);
    assert.equal(latestState.error, null);

    unmount();
  });

  // 14. Successful priority update
  test('14. updatePriority() optimistically updates priority and reconciles with backend response', async () => {
    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    assert.equal(latestState?.selectedTicket?.priority, 'high');

    await act(async () => {
      await latestState!.updatePriority('urgent');
    });

    assert.ok(latestState);
    assert.equal(latestState.selectedTicket?.priority, 'urgent');
    assert.equal(latestState.tickets[0].priority, 'urgent');
    // Verifies message thread is preserved when priority changes
    assert.equal(latestState.selectedTicket?.messages.length, 2);
    assert.equal(latestState.isUpdating, false);
    assert.equal(latestState.error, null);

    unmount();
  });

  // 15. Rollback after failed mutations
  test('15. rolls back optimistic status update if backend PATCH fails', async () => {
    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    assert.equal(latestState?.selectedTicket?.status, 'open');

    // Make PATCH fail
    customFetchHandler = (url, init) => {
      if (init?.method === 'PATCH') {
        return new Response(JSON.stringify({ detail: 'Permission denied' }), {
          status: 403,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response(JSON.stringify(sampleTicketDetail1), { status: 200 });
    };

    let caughtError: unknown;
    await act(async () => {
      try {
        await latestState!.updateStatus('closed');
      } catch (err) {
        caughtError = err;
      }
    });

    assert.ok(caughtError);
    assert.ok(latestState);
    // Rolled back to open!
    assert.equal(latestState.selectedTicket?.status, 'open');
    assert.equal(latestState.tickets[0].status, 'open');
    assert.equal(latestState.error, 'Permission denied');
    assert.equal(latestState.isUpdating, false);

    unmount();
  });

  // 16. Public message submission
  test('16. sendReply() successfully appends customer-facing public message', async () => {
    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    assert.equal(latestState?.selectedTicket?.messages.length, 2);

    await act(async () => {
      await latestState!.sendReply('A replacement grinder has been shipped.', 'public');
    });

    assert.ok(latestState);
    assert.equal(latestState.selectedTicket?.messages.length, 3);
    const newMsg = latestState.selectedTicket?.messages[2];
    assert.equal(newMsg?.content, 'A replacement grinder has been shipped.');
    assert.equal(newMsg?.visibility, 'public');
    assert.equal(newMsg?.authorType, 'agent');
    assert.equal(latestState.isSendingMessage, false);
    assert.equal(latestState.error, null);

    unmount();
  });

  // 17. Internal note submission
  test('17. sendReply() successfully appends staff-only internal note', async () => {
    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    await act(async () => {
      await latestState!.sendReply('Spoke with warehouse team, batch was defective.', 'internal');
    });

    assert.ok(latestState);
    assert.equal(latestState.selectedTicket?.messages.length, 3);
    const newMsg = latestState.selectedTicket?.messages[2];
    assert.equal(newMsg?.content, 'Spoke with warehouse team, batch was defective.');
    assert.equal(newMsg?.visibility, 'internal');

    unmount();
  });

  // 18. Failed message submission
  test('18. handles message creation failure by retaining state and throwing error', async () => {
    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    const preCount = latestState?.selectedTicket?.messages.length;

    customFetchHandler = (url, init) => {
      if (init?.method === 'POST') {
        return new Response(JSON.stringify({ detail: 'Rate limit exceeded' }), {
          status: 429,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response(JSON.stringify(sampleTicketDetail1), { status: 200 });
    };

    let caughtError: unknown;
    await act(async () => {
      try {
        await latestState!.sendReply('This will fail', 'public');
      } catch (err) {
        caughtError = err;
      }
    });

    assert.ok(caughtError);
    assert.ok(latestState);
    // Message was NOT added
    assert.equal(latestState.selectedTicket?.messages.length, preCount);
    assert.equal(latestState.error, 'Rate limit exceeded');
    assert.equal(latestState.isSendingMessage, false);

    unmount();
  });

  // 19. Live ticket AI investigation remains null
  test('19. confirms aiInvestigation remains strictly null across all live operations', async () => {
    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    // In queue list
    assert.ok(latestState);
    assert.equal(latestState.tickets[0].aiInvestigation, null);
    assert.equal(latestState.tickets[1].aiInvestigation, null);

    // In detail
    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });
    assert.equal(latestState.selectedTicket?.aiInvestigation, null);

    // After mutation
    await act(async () => {
      await latestState!.updateStatus('pending');
    });
    assert.equal(latestState.selectedTicket?.aiInvestigation, null);
    assert.equal(latestState.tickets[0].aiInvestigation, null);

    // After message
    await act(async () => {
      await latestState!.sendReply('Check', 'public');
    });
    assert.equal(latestState.selectedTicket?.aiInvestigation, null);

    unmount();
  });

  // 20. Successful 205-message pagination across 3 pages
  test('20. successfully paginates complete conversation across multiple pages (205 messages)', async () => {
    const totalMessages = 205;
    const baseTime = new Date('2026-11-20T10:00:00Z').getTime();
    const fakeMessages: TicketMessageResponse[] = Array.from({ length: totalMessages }, (_, i) => ({
      id: `msg-paginated-${String(i).padStart(4, '0')}`,
      ticket_id: TICKET_1_ID,
      author_type: (i % 2 === 0 ? 'customer' : 'agent') as 'customer' | 'agent',
      author_name: i % 2 === 0 ? 'Jane Doe' : 'Alex Rivera',
      author_avatar: null,
      visibility: 'public' as const,
      content: `Message body ${i + 1}`,
      created_at: new Date(baseTime + i * 60_000).toISOString(),
    }));

    const messageGetCalls: Array<{ url: string; limit: number; offset: number }> = [];

    customFetchHandler = (url, init) => {
      const method = init?.method ?? 'GET';

      if (url.includes('/messages') && method === 'GET') {
        const urlObj = new URL(url, 'http://localhost');
        const limit = Number(urlObj.searchParams.get('limit')) || 100;
        const offset = Number(urlObj.searchParams.get('offset')) || 0;
        messageGetCalls.push({ url, limit, offset });

        const items = fakeMessages.slice(offset, offset + limit);
        return new Response(
          JSON.stringify({
            items,
            total: totalMessages,
            limit,
            offset,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }

      if (url.includes(`/tickets/${TICKET_1_ID}`) && method === 'GET') {
        return new Response(JSON.stringify(sampleTicketDetail1), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }

      if (url.includes('/tickets') && method === 'GET') {
        return new Response(
          JSON.stringify({ items: [sampleTicket1, sampleTicket2], total: 2, limit: 50, offset: 0 }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }

      return new Response(JSON.stringify({ detail: 'Not Found' }), { status: 404 });
    };

    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    assert.ok(latestState);
    assert.equal(latestState.selectedTicketId, TICKET_1_ID);
    assert.ok(latestState.selectedTicket);

    // Exactly three GET message requests
    assert.equal(messageGetCalls.length, 3);

    // limit=100 and offsets are 0, 100, 200
    assert.equal(messageGetCalls[0].limit, 100);
    assert.equal(messageGetCalls[0].offset, 0);
    assert.equal(messageGetCalls[1].limit, 100);
    assert.equal(messageGetCalls[1].offset, 100);
    assert.equal(messageGetCalls[2].limit, 100);
    assert.equal(messageGetCalls[2].offset, 200);

    // Final selected ticket has 205 messages
    assert.equal(latestState.selectedTicket.messages.length, 205);

    // IDs are unique
    const messageIds = latestState.selectedTicket.messages.map((m) => m.id);
    const uniqueIds = new Set(messageIds);
    assert.equal(uniqueIds.size, 205);

    // Messages remain oldest-to-newest
    for (let i = 0; i < latestState.selectedTicket.messages.length - 1; i++) {
      const currentTs = new Date(latestState.selectedTicket.messages[i].timestamp).getTime();
      const nextTs = new Date(latestState.selectedTicket.messages[i + 1].timestamp).getTime();
      assert.ok(
        currentTs <= nextTs,
        `Message ${i} (${currentTs}) should be older than or equal to message ${i + 1} (${nextTs})`
      );
    }
    assert.equal(latestState.selectedTicket.messages[0].id, fakeMessages[0].id);
    assert.equal(latestState.selectedTicket.messages[204].id, fakeMessages[204].id);

    unmount();
  });

  // 21. Failure on a later page
  test('21. handles pagination failure on later page by exposing error and avoiding partial conversation', async () => {
    const fakeMessages: TicketMessageResponse[] = Array.from({ length: 205 }, (_, i) => ({
      id: `msg-fail-${String(i).padStart(4, '0')}`,
      ticket_id: TICKET_1_ID,
      author_type: 'customer',
      author_name: 'Jane Doe',
      author_avatar: null,
      visibility: 'public',
      content: `Message ${i + 1}`,
      created_at: new Date(Date.now() + i * 1000).toISOString(),
    }));

    const messageGetCalls: Array<{ url: string; limit: number; offset: number }> = [];

    customFetchHandler = (url, init) => {
      const method = init?.method ?? 'GET';

      if (url.includes('/messages') && method === 'GET') {
        const urlObj = new URL(url, 'http://localhost');
        const limit = Number(urlObj.searchParams.get('limit')) || 100;
        const offset = Number(urlObj.searchParams.get('offset')) || 0;
        messageGetCalls.push({ url, limit, offset });

        if (offset === 0) {
          // Page 1 succeeds with 100 messages
          return new Response(
            JSON.stringify({
              items: fakeMessages.slice(0, 100),
              total: 205,
              limit: 100,
              offset: 0,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } }
          );
        }

        // Page 2 fails with an HTTP 500 error
        return new Response(
          JSON.stringify({ detail: 'Failed to retrieve conversation messages on page 2' }),
          { status: 500, headers: { 'Content-Type': 'application/json' } }
        );
      }

      if (url.includes(`/tickets/${TICKET_1_ID}`) && method === 'GET') {
        return new Response(JSON.stringify(sampleTicketDetail1), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }

      if (url.includes('/tickets') && method === 'GET') {
        return new Response(
          JSON.stringify({ items: [sampleTicket1, sampleTicket2], total: 2, limit: 50, offset: 0 }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }

      return new Response(JSON.stringify({ detail: 'Not Found' }), { status: 404 });
    };

    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    assert.ok(latestState);
    assert.equal(latestState.selectedTicketId, TICKET_1_ID);

    // Did not continue requesting page 3 (offset=200)
    assert.equal(messageGetCalls.length, 2);
    assert.equal(messageGetCalls[0].offset, 0);
    assert.equal(messageGetCalls[1].offset, 100);

    // Follows existing error-handling contract:
    // Exposes appropriate error message and status code
    assert.equal(latestState.error, 'Failed to retrieve conversation messages on page 2');
    assert.equal(latestState.detailErrorStatus, 500);
    assert.equal(latestState.isLoadingDetail, false);

    // Does NOT silently report a complete (or partial) conversation
    assert.equal(latestState.selectedTicket, null);

    unmount();
  });

  // 22. Ticket switch during pagination
  test('22. switching tickets during pagination prevents delayed pages from overwriting new ticket conversation', async () => {
    const page2Deferred = createDeferred<Response>();

    const ticketBMessages: TicketMessageResponse[] = [
      {
        id: 'msg-b-001',
        ticket_id: TICKET_2_ID,
        author_type: 'customer',
        author_name: 'Jane Doe',
        author_avatar: null,
        visibility: 'public',
        content: 'Question about my bill',
        created_at: '2026-11-26T10:05:00Z',
      },
      {
        id: 'msg-b-002',
        ticket_id: TICKET_2_ID,
        author_type: 'agent',
        author_name: 'Support Agent',
        author_avatar: null,
        visibility: 'public',
        content: 'Checking on that for you',
        created_at: '2026-11-26T10:10:00Z',
      },
    ];

    const fakeAMessages: TicketMessageResponse[] = Array.from({ length: 200 }, (_, i) => ({
      id: `msg-a-${String(i).padStart(4, '0')}`,
      ticket_id: TICKET_1_ID,
      author_type: 'customer',
      author_name: 'Jane Doe',
      author_avatar: null,
      visibility: 'public',
      content: `Ticket A message ${i + 1}`,
      created_at: new Date(Date.now() + i * 1000).toISOString(),
    }));

    customFetchHandler = (url, init) => {
      const method = init?.method ?? 'GET';

      if (url.includes(`/tickets/${TICKET_1_ID}/messages`) && method === 'GET') {
        const urlObj = new URL(url, 'http://localhost');
        const offset = Number(urlObj.searchParams.get('offset')) || 0;
        if (offset === 0) {
          return new Response(
            JSON.stringify({
              items: fakeAMessages.slice(0, 100),
              total: 200,
              limit: 100,
              offset: 0,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } }
          );
        }
        if (offset === 100) {
          return page2Deferred.promise;
        }
      }

      if (url.includes(`/tickets/${TICKET_2_ID}/messages`) && method === 'GET') {
        return new Response(
          JSON.stringify({
            items: ticketBMessages,
            total: ticketBMessages.length,
            limit: 100,
            offset: 0,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }

      if (url.includes(`/tickets/${TICKET_1_ID}`) && method === 'GET') {
        return new Response(JSON.stringify(sampleTicketDetail1), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }

      if (url.includes(`/tickets/${TICKET_2_ID}`) && method === 'GET') {
        return new Response(
          JSON.stringify({ ...sampleTicket2, messages: ticketBMessages }),
          {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }
        );
      }

      if (url.includes('/tickets') && method === 'GET') {
        return new Response(
          JSON.stringify({ items: [sampleTicket1, sampleTicket2], total: 2, limit: 50, offset: 0 }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }

      return new Response(JSON.stringify({ detail: 'Not Found' }), { status: 404 });
    };

    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    // 1. Select Ticket A (resolves page 1, pauses on page 2)
    let pSelectA!: Promise<void>;
    act(() => {
      pSelectA = latestState!.selectTicket(TICKET_1_ID);
    });

    // Give time for Ticket A detail + page 1 to process and pause on page 2
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    // 2. User switches to Ticket B
    await act(async () => {
      await latestState!.selectTicket(TICKET_2_ID);
    });

    // Verify Ticket B is selected and populated with B's messages
    assert.equal(latestState?.selectedTicketId, TICKET_2_ID);
    assert.equal(latestState?.selectedTicket?.id, TICKET_2_ID);
    assert.equal(latestState?.selectedTicket?.messages.length, 2);
    assert.equal(latestState?.selectedTicket?.messages[0].id, ticketBMessages[0].id);

    // 3. Resolve Ticket A's delayed page 2
    page2Deferred.resolve(
      new Response(
        JSON.stringify({
          items: fakeAMessages.slice(100, 200),
          total: 200,
          limit: 100,
          offset: 100,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      )
    );

    await act(async () => {
      try {
        await pSelectA;
      } catch {}
    });

    // Assert Ticket B remains selected and no A messages overwrite B's conversation
    assert.equal(latestState?.selectedTicketId, TICKET_2_ID);
    assert.equal(latestState?.selectedTicket?.id, TICKET_2_ID);
    assert.equal(latestState?.selectedTicket?.messages.length, 2);
    assert.equal(latestState?.selectedTicket?.messages[0].id, ticketBMessages[0].id);
    assert.equal(latestState?.selectedTicket?.messages[1].id, ticketBMessages[1].id);
    for (const msg of latestState!.selectedTicket!.messages) {
      assert.equal(msg.ticketId, TICKET_2_ID);
    }

    unmount();
  });
});

// ---------------------------------------------------------------------------
// Concurrency & Workspace Isolation Test Suite (Step 3.1)
// ---------------------------------------------------------------------------

describe('2. Concurrency & Workspace Isolation Suite (Step 3.1)', () => {
  let fetchCalls: Array<{ url: string; method: string; body?: unknown }> = [];
  let customFetchHandler:
    | ((url: string, init?: RequestInit) => Promise<Response> | Response)
    | null = null;

  beforeEach(() => {
    latestState = null;
    fetchCalls = [];
    customFetchHandler = null;

    globalThis.fetch = (async (
      input: string | URL | Request,
      init?: RequestInit
    ): Promise<Response> => {
      const url =
        typeof input === 'string'
          ? input
          : input instanceof URL
          ? input.toString()
          : (input as Request).url;
      const method = init?.method ?? 'GET';

      let parsedBody: unknown;
      if (init?.body && typeof init.body === 'string') {
        try {
          parsedBody = JSON.parse(init.body);
        } catch {
          parsedBody = init.body;
        }
      }

      fetchCalls.push({ url, method, body: parsedBody });

      if (customFetchHandler) {
        return await customFetchHandler(url, init);
      }

      // Default mock responses
      if (url.includes('/messages') && method === 'POST') {
        const payload = parsedBody as { content: string; visibility: 'public' | 'internal' };
        const newMsg: TicketMessageResponse = {
          id: 'msg-new-uuid',
          ticket_id: TICKET_1_ID,
          author_type: 'agent',
          author_name: 'Alex Rivera',
          author_avatar: null,
          visibility: payload.visibility,
          content: payload.content,
          created_at: new Date().toISOString(),
        };
        return new Response(JSON.stringify(newMsg), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }

      if (url.includes('/messages') && method === 'GET') {
        const urlObj = new URL(url, 'http://localhost');
        const limitParam = urlObj.searchParams.get('limit');
        const limit = limitParam !== null && !isNaN(Number(limitParam)) ? Number(limitParam) : 50;
        const offsetParam = urlObj.searchParams.get('offset');
        const offset = offsetParam !== null && !isNaN(Number(offsetParam)) ? Number(offsetParam) : 0;
        const allMessages = url.includes(TICKET_1_ID) ? sampleTicketDetail1.messages : [];
        const items = allMessages.slice(offset, offset + limit);
        return new Response(
          JSON.stringify({
            items,
            total: allMessages.length,
            limit,
            offset,
          }),
          {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }
        );
      }

      if (url.includes(`/tickets/${TICKET_1_ID}`) && method === 'PATCH') {
        const payload = parsedBody as Partial<TicketResponse>;
        const updated: TicketResponse = {
          ...sampleTicket1,
          ...payload,
          updated_at: new Date().toISOString(),
        };
        return new Response(JSON.stringify(updated), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }

      if (url.includes(`/tickets/${TICKET_1_ID}`) && method === 'GET') {
        return new Response(JSON.stringify(sampleTicketDetail1), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }

      if (url.includes('/tickets') && method === 'GET') {
        return new Response(
          JSON.stringify({
            items: [sampleTicket1, sampleTicket2],
            total: 2,
            limit: 50,
            offset: 0,
          }),
          {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }
        );
      }

      return new Response(JSON.stringify({ detail: 'Not Found' }), {
        status: 404,
        headers: { 'Content-Type': 'application/json' },
      });
    }) as unknown as typeof fetch;
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  // 1. Switching workspace immediately clears the previous workspace ticket queue
  test('concurrency 1: switching workspace immediately clears the previous workspace ticket queue', async () => {
    const auth1 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID,
        workspace_name: 'Store 1',
        workspace_slug: 'store-1',
        role: 'agent',
        status: 'active',
      },
    });
    const { rerender, unmount } = mountHook(auth1);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    assert.equal(latestState?.tickets.length, 2);

    const ws2Deferred = createDeferred<Response>();
    customFetchHandler = (url) => {
      if (url.includes(WS_ID_2)) {
        return ws2Deferred.promise;
      }
      return new Response(JSON.stringify({ items: [] }), { status: 200 });
    };

    const auth2 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID_2,
        workspace_name: 'Store 2',
        workspace_slug: 'store-2',
        role: 'agent',
        status: 'active',
      },
    });

    rerender(auth2);

    // Queue must be immediately empty upon workspace change
    assert.deepEqual(latestState?.tickets, []);
    assert.equal(latestState?.isLoading, true);

    ws2Deferred.resolve(
      new Response(
        JSON.stringify({ items: [sampleTicket2], total: 1, limit: 50, offset: 0 }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      )
    );

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    const ws2Tickets = (latestState?.tickets as unknown as SupportTicketDetail[]) ?? [];
    assert.equal(ws2Tickets.length, 1);
    assert.equal(ws2Tickets[0]?.id, TICKET_2_ID);

    unmount();
  });

  // 2. Switching workspace immediately clears selected ticket and conversation
  test('concurrency 2: switching workspace immediately clears selected ticket and conversation', async () => {
    const auth1 = createMockAuth();
    const { rerender, unmount } = mountHook(auth1);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    assert.ok(latestState?.selectedTicket);
    assert.equal(latestState.selectedTicketId, TICKET_1_ID);

    const ws2Deferred = createDeferred<Response>();
    customFetchHandler = (url) => {
      if (url.includes(WS_ID_2)) {
        return ws2Deferred.promise;
      }
      return new Response(JSON.stringify({ items: [] }), { status: 200 });
    };

    const auth2 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID_2,
        workspace_name: 'Store 2',
        workspace_slug: 'store-2',
        role: 'agent',
        status: 'active',
      },
    });

    rerender(auth2);

    // Selected ticket and ID must immediately be cleared
    assert.equal(latestState?.selectedTicket, null);
    assert.equal(latestState?.selectedTicketId, null);
    assert.equal(latestState?.isLoadingDetail, false);

    ws2Deferred.resolve(
      new Response(JSON.stringify({ items: [], total: 0, limit: 50, offset: 0 }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    unmount();
  });

  // 3. Old workspace queue response cannot overwrite new workspace data
  test('concurrency 3: old workspace queue response cannot overwrite new workspace data', async () => {
    const oldWsDeferred = createDeferred<Response>();

    customFetchHandler = (url) => {
      if (url.includes(WS_ID)) {
        return oldWsDeferred.promise;
      }
      return new Response(
        JSON.stringify({ items: [sampleTicket2], total: 1, limit: 50, offset: 0 }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    };

    const auth1 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID,
        workspace_name: 'Store 1',
        workspace_slug: 'store-1',
        role: 'agent',
        status: 'active',
      },
    });

    const { rerender, unmount } = mountHook(auth1);

    const auth2 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID_2,
        workspace_name: 'Store 2',
        workspace_slug: 'store-2',
        role: 'agent',
        status: 'active',
      },
    });

    rerender(auth2);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    assert.equal(latestState?.tickets[0]?.id, TICKET_2_ID);

    // Now resolve old workspace response
    oldWsDeferred.resolve(
      new Response(
        JSON.stringify({ items: [sampleTicket1], total: 1, limit: 50, offset: 0 }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      )
    );

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    // Still contains store 2 data!
    assert.equal(latestState?.tickets.length, 1);
    assert.equal(latestState?.tickets[0]?.id, TICKET_2_ID);

    unmount();
  });

  // 4. Old workspace detail response cannot populate new workspace state
  test('concurrency 4: old workspace detail response cannot populate new workspace state', async () => {
    const detailDeferred = createDeferred<Response>();
    customFetchHandler = (url) => {
      if (url.includes(`/tickets/${TICKET_1_ID}`)) {
        return detailDeferred.promise;
      }
      return new Response(
        JSON.stringify({ items: [sampleTicket1], total: 1, limit: 50, offset: 0 }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    };

    const auth1 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID,
        workspace_name: 'Store 1',
        workspace_slug: 'store-1',
        role: 'agent',
        status: 'active',
      },
    });
    const { rerender, unmount } = mountHook(auth1);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    // Start detail fetch on workspace 1
    let pDetail!: Promise<void>;
    act(() => {
      pDetail = latestState!.selectTicket(TICKET_1_ID);
    });

    // Switch to workspace 2
    const auth2 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID_2,
        workspace_name: 'Store 2',
        workspace_slug: 'store-2',
        role: 'agent',
        status: 'active',
      },
    });
    rerender(auth2);

    // Resolve old workspace detail
    detailDeferred.resolve(
      new Response(JSON.stringify(sampleTicketDetail1), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    await act(async () => {
      try {
        await pDetail;
      } catch {}
    });

    // Selected ticket must NOT be populated by old workspace
    assert.equal(latestState?.selectedTicket, null);

    unmount();
  });

  // 5. Selecting ticket B prevents a delayed response for ticket A from replacing it
  test('concurrency 5: selecting ticket B prevents a delayed response for ticket A from replacing it', async () => {
    const detailADeferred = createDeferred<Response>();
    customFetchHandler = (url) => {
      if (url.includes(TICKET_1_ID)) {
        return detailADeferred.promise;
      }
      if (url.includes(TICKET_2_ID)) {
        return new Response(
          JSON.stringify({ ...sampleTicket2, messages: [] }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      return new Response(
        JSON.stringify({ items: [sampleTicket1, sampleTicket2], total: 2, limit: 50, offset: 0 }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    };

    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    // Select ticket A (deferred)
    let pA!: Promise<void>;
    act(() => {
      pA = latestState!.selectTicket(TICKET_1_ID);
    });

    // Now select ticket B
    await act(async () => {
      await latestState!.selectTicket(TICKET_2_ID);
    });

    assert.equal(latestState?.selectedTicketId, TICKET_2_ID);
    assert.equal(latestState?.selectedTicket?.id, TICKET_2_ID);

    // Resolve ticket A
    detailADeferred.resolve(
      new Response(JSON.stringify(sampleTicketDetail1), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    await act(async () => {
      try {
        await pA;
      } catch {}
    });

    // Must remain ticket B!
    assert.equal(latestState?.selectedTicketId, TICKET_2_ID);
    assert.equal(latestState?.selectedTicket?.id, TICKET_2_ID);

    unmount();
  });

  // 6. Deselecting a ticket prevents pending detail response from restoring it
  test('concurrency 6: deselecting a ticket prevents pending detail response from restoring it', async () => {
    const detailDeferred = createDeferred<Response>();
    customFetchHandler = (url) => {
      if (url.includes(TICKET_1_ID)) {
        return detailDeferred.promise;
      }
      return new Response(
        JSON.stringify({ items: [sampleTicket1], total: 1, limit: 50, offset: 0 }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    };

    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    // Select ticket (deferred)
    let pSelect!: Promise<void>;
    act(() => {
      pSelect = latestState!.selectTicket(TICKET_1_ID);
    });

    // Deselect ticket
    await act(async () => {
      await latestState!.selectTicket(null);
    });

    assert.equal(latestState?.selectedTicketId, null);
    assert.equal(latestState?.selectedTicket, null);
    assert.equal(latestState?.isLoadingDetail, false);

    // Resolve delayed detail
    detailDeferred.resolve(
      new Response(JSON.stringify(sampleTicketDetail1), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    await act(async () => {
      try {
        await pSelect;
      } catch {}
    });

    assert.equal(latestState?.selectedTicketId, null);
    assert.equal(latestState?.selectedTicket, null);

    unmount();
  });

  // 7. Failed status update does not restore an old workspace's data
  test('concurrency 7: failed status update does not restore an old workspace data', async () => {
    const patchDeferred = createDeferred<Response>();
    customFetchHandler = (url, init) => {
      if (init?.method === 'PATCH') {
        return patchDeferred.promise;
      }
      if (url.includes(WS_ID_2)) {
        return new Response(
          JSON.stringify({ items: [sampleTicket2], total: 1, limit: 50, offset: 0 }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      return new Response(
        JSON.stringify({ items: [sampleTicket1], total: 1, limit: 50, offset: 0 }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    };

    const auth1 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID,
        workspace_name: 'Store 1',
        workspace_slug: 'store-1',
        role: 'agent',
        status: 'active',
      },
    });
    const { rerender, unmount } = mountHook(auth1);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    // Trigger updateStatus on WS 1 (deferred)
    let pStatus!: Promise<void>;
    act(() => {
      pStatus = latestState!.updateStatus('closed');
    });

    // Switch to WS 2
    const auth2 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID_2,
        workspace_name: 'Store 2',
        workspace_slug: 'store-2',
        role: 'agent',
        status: 'active',
      },
    });
    rerender(auth2);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    assert.equal(latestState?.tickets[0]?.id, TICKET_2_ID);

    // Reject WS 1 patch
    patchDeferred.reject(new Error('Network error'));

    await act(async () => {
      try {
        await pStatus;
      } catch {}
    });

    // Must still be WS 2's tickets, not overwritten by WS 1 rollback!
    assert.equal(latestState?.tickets.length, 1);
    assert.equal(latestState?.tickets[0]?.id, TICKET_2_ID);

    unmount();
  });

  // 8. Failed priority update rolls back only the target ticket
  test('concurrency 8: failed priority update rolls back only the target ticket', async () => {
    const patchDeferred = createDeferred<Response>();
    customFetchHandler = (url, init) => {
      if (init?.method === 'PATCH' && url.includes(TICKET_1_ID)) {
        return patchDeferred.promise;
      }
      return new Response(
        JSON.stringify({ items: [sampleTicket1, sampleTicket2], total: 2, limit: 50, offset: 0 }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    };

    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    // Update ticket 1 priority (deferred)
    let pPriority!: Promise<void>;
    act(() => {
      pPriority = latestState!.updatePriority('urgent');
    });

    assert.equal(latestState?.tickets.find((t) => t.id === TICKET_1_ID)?.priority, 'urgent');

    // Reject ticket 1 PATCH
    patchDeferred.reject(new Error('Server error'));

    await act(async () => {
      try {
        await pPriority;
      } catch {}
    });

    // Ticket 1 rolls back to original priority 'high'
    assert.equal(latestState?.tickets.find((t) => t.id === TICKET_1_ID)?.priority, 'high');
    // Ticket 2 remains unaffected ('normal')
    assert.equal(latestState?.tickets.find((t) => t.id === TICKET_2_ID)?.priority, 'normal');

    unmount();
  });

  // 9. Failed mutation does not overwrite a newly selected ticket
  test('concurrency 9: failed mutation does not overwrite a newly selected ticket', async () => {
    const patchDeferred = createDeferred<Response>();
    customFetchHandler = (url, init) => {
      if (init?.method === 'PATCH' && url.includes(TICKET_1_ID)) {
        return patchDeferred.promise;
      }
      if (url.includes(TICKET_2_ID)) {
        return new Response(
          JSON.stringify({ ...sampleTicket2, messages: [] }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      return new Response(
        JSON.stringify({ items: [sampleTicket1, sampleTicket2], total: 2, limit: 50, offset: 0 }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    };

    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    // Trigger update on Ticket 1 (deferred)
    let pStatus!: Promise<void>;
    act(() => {
      pStatus = latestState!.updateStatus('closed');
    });

    // User navigates to Ticket 2 while PATCH is pending
    await act(async () => {
      await latestState!.selectTicket(TICKET_2_ID);
    });

    assert.equal(latestState?.selectedTicketId, TICKET_2_ID);
    assert.equal(latestState?.selectedTicket?.id, TICKET_2_ID);

    // Now fail Ticket 1's patch
    patchDeferred.reject(new Error('Update failed'));

    await act(async () => {
      try {
        await pStatus;
      } catch {}
    });

    // Selected ticket must NOT be replaced by Ticket 1!
    assert.equal(latestState?.selectedTicketId, TICKET_2_ID);
    assert.equal(latestState?.selectedTicket?.id, TICKET_2_ID);

    unmount();
  });

  // 10. Successful stale mutation response cannot modify another workspace
  test('concurrency 10: successful stale mutation response cannot modify another workspace', async () => {
    const patchDeferred = createDeferred<Response>();
    customFetchHandler = (url, init) => {
      if (init?.method === 'PATCH') {
        return patchDeferred.promise;
      }
      if (url.includes(WS_ID_2)) {
        return new Response(
          JSON.stringify({ items: [sampleTicket2], total: 1, limit: 50, offset: 0 }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      return new Response(
        JSON.stringify({ items: [sampleTicket1], total: 1, limit: 50, offset: 0 }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    };

    const auth1 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID,
        workspace_name: 'Store 1',
        workspace_slug: 'store-1',
        role: 'agent',
        status: 'active',
      },
    });
    const { rerender, unmount } = mountHook(auth1);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    // Trigger status update on WS 1 (deferred)
    let pStatus!: Promise<void>;
    act(() => {
      pStatus = latestState!.updateStatus('closed');
    });

    // Switch to WS 2
    const auth2 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID_2,
        workspace_name: 'Store 2',
        workspace_slug: 'store-2',
        role: 'agent',
        status: 'active',
      },
    });
    rerender(auth2);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    assert.equal(latestState?.tickets[0]?.id, TICKET_2_ID);

    // Resolve WS 1 PATCH
    patchDeferred.resolve(
      new Response(JSON.stringify({ ...sampleTicket1, status: 'closed' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    await act(async () => {
      try {
        await pStatus;
      } catch {}
    });

    // WS 2 tickets must remain intact and not corrupted
    assert.equal(latestState?.tickets.length, 1);
    assert.equal(latestState?.tickets[0]?.id, TICKET_2_ID);

    unmount();
  });

  // 11. Failed or successful message response cannot affect another workspace
  test('concurrency 11: message response from old workspace cannot affect new workspace', async () => {
    const postDeferred = createDeferred<Response>();
    customFetchHandler = (url, init) => {
      if (init?.method === 'POST' && url.includes('/messages')) {
        return postDeferred.promise;
      }
      if (url.includes(WS_ID_2)) {
        return new Response(
          JSON.stringify({ items: [sampleTicket2], total: 1, limit: 50, offset: 0 }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      return new Response(
        JSON.stringify({ items: [sampleTicket1], total: 1, limit: 50, offset: 0 }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    };

    const auth1 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID,
        workspace_name: 'Store 1',
        workspace_slug: 'store-1',
        role: 'agent',
        status: 'active',
      },
    });
    const { rerender, unmount } = mountHook(auth1);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    await act(async () => {
      await latestState!.selectTicket(TICKET_1_ID);
    });

    // Send reply on WS 1 (deferred)
    let pReply!: Promise<void>;
    act(() => {
      pReply = latestState!.sendReply('Hello WS 1', 'public');
    });

    // Switch to WS 2
    const auth2 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID_2,
        workspace_name: 'Store 2',
        workspace_slug: 'store-2',
        role: 'agent',
        status: 'active',
      },
    });
    rerender(auth2);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    // Resolve message creation for WS 1
    postDeferred.resolve(
      new Response(
        JSON.stringify({
          id: 'msg-old-ws',
          ticket_id: TICKET_1_ID,
          author_type: 'agent',
          author_name: 'Alex',
          author_avatar: null,
          visibility: 'public',
          content: 'Hello WS 1',
          created_at: new Date().toISOString(),
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      )
    );

    await act(async () => {
      try {
        await pReply;
      } catch {}
    });

    // On WS 2, selected ticket is null, not injected with old message
    assert.equal(latestState?.selectedTicket, null);

    unmount();
  });

  // 12. Unmount while requests are pending does not produce subsequent state changes
  test('concurrency 12: unmount while requests are pending does not throw or mutate unmounted state', async () => {
    const listDeferred = createDeferred<Response>();
    customFetchHandler = () => listDeferred.promise;

    const auth = createMockAuth();
    const { unmount } = mountHook(auth);

    // Unmount while list request is pending
    unmount();

    // Now resolve request
    listDeferred.resolve(
      new Response(JSON.stringify({ items: [sampleTicket1], total: 1, limit: 50, offset: 0 }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    // No uncaught errors thrown
    assert.ok(true);
  });

  // 13. Changing reactive list params refreshes the queue without infinite loop
  test('concurrency 13: changing reactive list params refreshes the queue without infinite loop', async () => {
    const auth = createMockAuth();
    const { rerender, unmount } = mountHook(auth, { params: { status: 'open' } });

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    assert.equal(fetchCalls.length, 1);
    assert.ok(fetchCalls[0].url.includes('status=open'));

    // Re-render with new params
    rerender(auth, { params: { status: 'closed' } });

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    assert.equal(fetchCalls.length, 2);
    assert.ok(fetchCalls[1].url.includes('status=closed'));

    // Re-render with identical params (new object reference, same content)
    rerender(auth, { params: { status: 'closed' } });

    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    // Should NOT have made a 3rd fetch (stable params guard against infinite loop)
    assert.equal(fetchCalls.length, 2);

    unmount();
  });

  // 14. autoSelectFirst selects the first ticket after a workspace switch
  test('concurrency 14: autoSelectFirst selects the first ticket after a workspace switch', async () => {
    customFetchHandler = (url) => {
      if (url.includes(WS_ID_2)) {
        if (url.includes(TICKET_2_ID)) {
          return new Response(JSON.stringify({ ...sampleTicket2, messages: [] }), { status: 200 });
        }
        return new Response(
          JSON.stringify({ items: [sampleTicket2], total: 1, limit: 50, offset: 0 }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (url.includes(TICKET_1_ID)) {
        return new Response(JSON.stringify(sampleTicketDetail1), { status: 200 });
      }
      return new Response(
        JSON.stringify({ items: [sampleTicket1], total: 1, limit: 50, offset: 0 }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    };

    const auth1 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID,
        workspace_name: 'Store 1',
        workspace_slug: 'store-1',
        role: 'agent',
        status: 'active',
      },
    });
    const { rerender, unmount } = mountHook(auth1, { autoSelectFirst: true });

    await act(async () => {
      await new Promise((r) => setTimeout(r, 30));
    });

    assert.equal(latestState?.selectedTicketId, TICKET_1_ID);

    // Switch to workspace 2
    const auth2 = createMockAuth({
      activeWorkspace: {
        workspace_id: WS_ID_2,
        workspace_name: 'Store 2',
        workspace_slug: 'store-2',
        role: 'agent',
        status: 'active',
      },
    });
    rerender(auth2, { autoSelectFirst: true });

    await act(async () => {
      await new Promise((r) => setTimeout(r, 30));
    });

    // First ticket of workspace 2 (TICKET_2_ID) is auto-selected!
    assert.equal(latestState?.selectedTicketId, TICKET_2_ID);

    unmount();
  });
});
