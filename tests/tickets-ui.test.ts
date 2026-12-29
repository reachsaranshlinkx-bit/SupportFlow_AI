/**
 * SupportFlow AI — Milestone 3, Step 4 & 4.1: Live Tickets UI Integration Test Suite.
 *
 * Runs on Node.js native test runner (node:test + node:assert).
 *
 * Verifies all 14 Milestone 3 Step 4 & 4.1 specifications:
 * 1. Live ticket queue renders API data.
 * 2. Customer information renders correctly.
 * 3. Ticket selection requests details by UUID.
 * 4. Queue loading state (skeleton rendering).
 * 5. Queue error and retry behavior.
 * 6. Empty queue behavior.
 * 7. Status update through ConversationTimelinePanel (genuine interaction, no manual assignment).
 * 8. Priority update through ConversationTimelinePanel (genuine interaction, no manual assignment).
 * 9. Public reply submission (native-like value setter + bubbling input event).
 * 10. Internal note submission (native-like value setter + bubbling input event).
 * 11. Failed reply preserves the user draft and displays error feedback.
 * 12. Workspace switch clears previous queue and detail content immediately (deterministic deferred promises).
 * 13. Live ticket AI unavailable state remains visible (renderToStaticMarkup).
 * 14. Demo preview mode remains functional with static scenarios (renderToStaticMarkup).
 */

import './setup-mock-dom';
import { test, describe, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { renderToStaticMarkup } from 'react-dom/server';

import {
  mockDoc,
  type MockElement,
  setNativeValue,
  createDeferred,
} from './setup-mock-dom';
import {
  TicketResolutionWorkspace,
  TicketQueuePanel,
  ConversationTimelinePanel,
  TicketReplyComposer,
  AiInvestigationPanel,
} from '../components/tickets';
import { DemoAiInvestigationPanel } from '../components/tickets/demo-ai-investigation-panel';
import { AuthContext, type AuthContextValue } from '../lib/auth/auth-context';
import { DEMO_TICKETS } from '../lib/demo/ecommerce-fixtures';
import type { SupportTicketDetail } from '../lib/demo/types';
import type {
  TicketDetailResponse,
  TicketListResponse,
  TicketResponse,
} from '../lib/types/tickets';
import type { UserWorkspaceMembershipSummary } from '../lib/types/auth';

// ---------------------------------------------------------------------------
// Test Fixtures
// ---------------------------------------------------------------------------

const MOCK_TICKET_1_UUID = '00000000-0000-4000-8000-000000000001';
const MOCK_TICKET_2_UUID = '00000000-0000-4000-8000-000000000002';

const mockLiveTicket1: SupportTicketDetail = {
  id: MOCK_TICKET_1_UUID,
  displayId: 'TKT-1001',
  subject: 'Broken Screen On Delivery',
  status: 'open',
  priority: 'urgent',
  category: 'damaged_item',
  channel: 'email',
  slaDeadline: '2026-11-27T12:00:00Z',
  slaRemainingMinutes: 120,
  createdAt: '2026-11-26T10:00:00Z',
  updatedAt: '2026-11-26T10:00:00Z',
  assignedAgent: 'Support Staff',
  customer: {
    id: 'cust-1',
    name: 'Sarah Connor',
    email: 'sarah@skynet.test',
    tier: 'VIP',
    lifetimeSpendMinor: 154000,
    lifetimeOrders: 12,
    avatar: 'SC',
    currency: 'USD',
  },
  order: {
    orderId: 'ord-1',
    orderNumber: 'ORD-9901',
    orderDate: '2026-11-20T08:00:00Z',
    deliveredDate: '2026-11-22T08:00:00Z',
    status: 'delivered',
    currency: 'USD',
    totalMinor: 154000,
    carrier: 'FedEx',
    trackingNumber: 'TRK-987654',
    items: [
      {
        id: 'item-1',
        sku: 'MON-4K-01',
        title: 'UltraWide Gaming Monitor',
        quantity: 1,
        unitPriceMinor: 140000,
        returnEligible: true,
      },
    ],
  },
  messages: [
    {
      id: 'msg-1',
      ticketId: MOCK_TICKET_1_UUID,
      authorType: 'customer',
      authorName: 'Sarah Connor',
      authorAvatar: 'SC',
      visibility: 'public',
      content: 'The screen arrived completely shattered in the box.',
      timestamp: '2026-11-26T10:00:00Z',
      attachments: [],
    },
    {
      id: 'msg-2',
      ticketId: MOCK_TICKET_1_UUID,
      authorType: 'agent',
      authorName: 'Support Staff',
      authorAvatar: 'SS',
      visibility: 'internal',
      content: 'Staff note: Carrier damage claim initiated with FedEx.',
      timestamp: '2026-11-26T10:30:00Z',
      attachments: [],
    },
  ],
  aiInvestigation: null,
};

const mockLiveTicket2: SupportTicketDetail = {
  id: MOCK_TICKET_2_UUID,
  displayId: 'TKT-1002',
  subject: 'Order Delay Inquiry',
  status: 'pending',
  priority: 'normal',
  category: 'delivery_delay',
  channel: 'chat',
  slaDeadline: '2026-11-28T12:00:00Z',
  slaRemainingMinutes: 720,
  createdAt: '2026-11-26T11:00:00Z',
  updatedAt: '2026-11-26T11:00:00Z',
  assignedAgent: 'Alex Rivera',
  customer: {
    id: 'cust-2',
    name: 'John Connor',
    email: 'john@resistance.test',
    tier: 'Standard',
    lifetimeSpendMinor: 4500,
    lifetimeOrders: 1,
    avatar: 'JC',
    currency: 'USD',
  },
  order: {
    orderId: 'ord-2',
    orderNumber: 'ORD-9902',
    orderDate: '2026-11-22T08:00:00Z',
    status: 'shipped',
    currency: 'USD',
    totalMinor: 4500,
    carrier: 'UPS',
    trackingNumber: '1Z9999999999999999',
    items: [],
  },
  messages: [
    {
      id: 'msg-3',
      ticketId: MOCK_TICKET_2_UUID,
      authorType: 'customer',
      authorName: 'John Connor',
      authorAvatar: 'JC',
      visibility: 'public',
      content: 'Has this package shipped yet?',
      timestamp: '2026-11-26T11:00:00Z',
      attachments: [],
    },
  ],
  aiInvestigation: null,
};

const mockBackendTicket1Response: TicketResponse = {
  id: MOCK_TICKET_1_UUID,
  display_id: 'TKT-1001',
  customer_id: 'cust-1',
  order_id: 'ord-1',
  assigned_agent_id: 'agent-1',
  subject: 'Broken Screen On Delivery',
  status: 'open',
  priority: 'urgent',
  category: 'damaged_item',
  channel: 'email',
  sla_deadline: '2026-11-27T12:00:00Z',
  sla_remaining_minutes: 120,
  created_at: '2026-11-26T10:00:00Z',
  updated_at: '2026-11-26T10:00:00Z',
  customer: {
    id: 'cust-1',
    full_name: 'Sarah Connor',
    email: 'sarah@skynet.test',
    phone: null,
    tier: 'VIP',
    lifetime_orders: 12,
    lifetime_spend_minor: 154000,
    currency: 'USD',
  },
  order: null,
  assigned_agent: null,
};

const mockBackendTicket1DetailResponse: TicketDetailResponse = {
  ...mockBackendTicket1Response,
  messages: [
    {
      id: 'msg-1',
      ticket_id: MOCK_TICKET_1_UUID,
      author_type: 'customer',
      author_name: 'Sarah Connor',
      author_avatar: null,
      content: 'The screen arrived completely shattered in the box.',
      visibility: 'public',
      created_at: '2026-11-26T10:00:00Z',
    },
    {
      id: 'msg-2',
      ticket_id: MOCK_TICKET_1_UUID,
      author_type: 'agent',
      author_name: 'Support Staff',
      author_avatar: null,
      content: 'Staff note: Carrier damage claim initiated with FedEx.',
      visibility: 'internal',
      created_at: '2026-11-26T10:30:00Z',
    },
  ],
};

const mockBackendTicket2Response: TicketResponse = {
  id: MOCK_TICKET_2_UUID,
  display_id: 'TKT-2002',
  customer_id: 'cust-2',
  order_id: 'ord-2',
  assigned_agent_id: 'agent-2',
  subject: 'Delayed Shipment Inquiry',
  status: 'pending',
  priority: 'normal',
  category: 'delivery_delay',
  channel: 'chat',
  sla_deadline: '2026-11-28T12:00:00Z',
  sla_remaining_minutes: 720,
  created_at: '2026-11-26T11:00:00Z',
  updated_at: '2026-11-26T11:00:00Z',
  customer: {
    id: 'cust-2',
    full_name: 'John Connor',
    email: 'john@resistance.test',
    phone: null,
    tier: 'Standard',
    lifetime_orders: 1,
    lifetime_spend_minor: 4500,
    currency: 'USD',
  },
  order: null,
  assigned_agent: null,
};

const mockBackendTicket2DetailResponse: TicketDetailResponse = {
  ...mockBackendTicket2Response,
  messages: [
    {
      id: 'msg-3',
      ticket_id: MOCK_TICKET_2_UUID,
      author_type: 'customer',
      author_name: 'John Connor',
      author_avatar: null,
      content: 'Has this package shipped yet?',
      visibility: 'public',
      created_at: '2026-11-26T11:00:00Z',
    },
  ],
};

function createMockAuthContext(workspaceId = 'ws-test-1'): AuthContextValue {
  const ws: UserWorkspaceMembershipSummary = {
    workspace_id: workspaceId,
    workspace_name: 'Acme Support',
    workspace_slug: 'acme-support',
    role: 'admin',
    status: 'active',
  };

  return {
    isAuthenticated: true,
    isLoading: false,
    status: 'authenticated',
    user: {
      id: 'usr-1',
      email: 'agent@supportflow.ai',
      full_name: 'Alex Rivera',
      is_active: true,
      is_verified: true,
      created_at: '2026-01-01T00:00:00Z',
      workspaces: [ws],
    },
    activeWorkspace: ws,
    error: null,
    login: async () => {},
    logout: async () => {},
    refresh: async () => {},
    refreshProfile: async () => {},
    selectWorkspace: () => true,
  };
}

// ---------------------------------------------------------------------------
// Test Suites
// ---------------------------------------------------------------------------

describe('SupportFlow_AI — Milestone 3 Step 4 & 4.1: Live Tickets UI Integration', () => {
  let activeRoot: Root | null = null;
  let container: MockElement;
  let originalFetch: typeof globalThis.fetch;

  beforeEach(() => {
    container = mockDoc.createElement('div');
    const proto = Object.getPrototypeOf(container) as Record<string, unknown>;
    if (typeof proto.compareDocumentPosition !== 'function') {
      proto.compareDocumentPosition = () => 0;
    }
    originalFetch = globalThis.fetch;
  });

  afterEach(() => {
    if (activeRoot) {
      act(() => {
        activeRoot?.unmount();
      });
      activeRoot = null;
    }
    globalThis.fetch = originalFetch;
  });

  // 1. Live ticket queue renders API data
  test('1. Live ticket queue renders API data', () => {
    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    act(() => {
      root.render(
        React.createElement(TicketQueuePanel, {
          tickets: [mockLiveTicket1, mockLiveTicket2],
          selectedTicketId: MOCK_TICKET_1_UUID,
          onSelectTicket: () => {},
        })
      );
    });

    const rendered = container.textContent;
    assert.ok(rendered.includes('TKT-1001'), 'Expected TKT-1001 in queue panel');
    assert.ok(rendered.includes('Broken Screen On Delivery'), 'Expected subject in queue panel');
    assert.ok(rendered.includes('TKT-1002'), 'Expected TKT-1002 in queue panel');
    assert.ok(rendered.includes('Order Delay Inquiry'), 'Expected subject 2 in queue panel');
  });

  // 2. Customer information renders correctly
  test('2. Customer information renders correctly', () => {
    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    act(() => {
      root.render(
        React.createElement(TicketQueuePanel, {
          tickets: [mockLiveTicket1],
          selectedTicketId: MOCK_TICKET_1_UUID,
          onSelectTicket: () => {},
        })
      );
    });

    const rendered = container.textContent;
    assert.ok(rendered.includes('Sarah Connor'), 'Expected customer name in ticket item');
    assert.ok(rendered.includes('SC'), 'Expected customer avatar fallback in ticket item');
  });

  // 3. Ticket selection requests details by UUID
  test('3. Ticket selection requests details by UUID', () => {
    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    let selectedId: string | null = null;

    act(() => {
      root.render(
        React.createElement(TicketQueuePanel, {
          tickets: [mockLiveTicket1, mockLiveTicket2],
          selectedTicketId: MOCK_TICKET_1_UUID,
          onSelectTicket: (id: string) => {
            selectedId = id;
          },
        })
      );
    });

    function findButtons(el: MockElement): MockElement[] {
      const res: MockElement[] = [];
      if (el.tagName === 'BUTTON') res.push(el);
      for (const child of el.childNodes) {
        if ('nodeType' in child && child.nodeType === 1) {
          res.push(...findButtons(child as MockElement));
        }
      }
      return res;
    }

    const buttons = findButtons(container);
    const ticket2Button = buttons.find((btn) => btn.textContent.includes('TKT-1002'));
    assert.ok(ticket2Button, 'Expected button for TKT-1002');

    act(() => {
      ticket2Button.dispatchEvent(new Event('click', { bubbles: true }));
    });

    assert.equal(selectedId, MOCK_TICKET_2_UUID, 'Expected selection callback to receive UUID');
  });

  // 4. Queue loading state (skeleton rendering)
  test('4. Queue loading state displays skeleton components', () => {
    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    act(() => {
      root.render(
        React.createElement(TicketQueuePanel, {
          tickets: [],
          selectedTicketId: null,
          onSelectTicket: () => {},
          isLoading: true,
        })
      );
    });

    function findSkeletons(el: MockElement): MockElement[] {
      const res: MockElement[] = [];
      if (el.attributes['data-testid'] === 'queue-loading-skeletons') res.push(el);
      for (const child of el.childNodes) {
        if ('nodeType' in child && child.nodeType === 1) {
          res.push(...findSkeletons(child as MockElement));
        }
      }
      return res;
    }

    const skeletons = findSkeletons(container);
    assert.ok(skeletons.length > 0, 'Expected queue loading skeletons container');
  });

  // 5. Queue error and retry behavior
  test('5. Queue error and retry behavior', () => {
    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    let retryCalled = false;

    act(() => {
      root.render(
        React.createElement(TicketQueuePanel, {
          tickets: [],
          selectedTicketId: null,
          onSelectTicket: () => {},
          isLoading: false,
          error: 'Connection refused from backend',
          onRetry: () => {
            retryCalled = true;
          },
        })
      );
    });

    const rendered = container.textContent;
    assert.ok(rendered.includes('Failed to load tickets'), 'Expected error title');
    assert.ok(rendered.includes('Connection refused from backend'), 'Expected error description');

    function findRetryButton(el: MockElement): MockElement | null {
      if (el.tagName === 'BUTTON' && el.textContent.includes('Retry')) return el;
      for (const child of el.childNodes) {
        if ('nodeType' in child && child.nodeType === 1) {
          const found = findRetryButton(child as MockElement);
          if (found) return found;
        }
      }
      return null;
    }

    const retryBtn = findRetryButton(container);
    assert.ok(retryBtn, 'Expected retry button');

    act(() => {
      retryBtn.dispatchEvent(new Event('click', { bubbles: true }));
    });

    assert.equal(retryCalled, true, 'Expected onRetry to be triggered');
  });

  // 6. Empty queue behavior
  test('6. Empty queue behavior displays proper empty state', () => {
    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    act(() => {
      root.render(
        React.createElement(TicketQueuePanel, {
          tickets: [],
          selectedTicketId: null,
          onSelectTicket: () => {},
          isLoading: false,
          error: null,
        })
      );
    });

    const rendered = container.textContent;
    assert.ok(rendered.includes('No tickets in queue'), 'Expected empty queue state title');
    assert.ok(
      rendered.includes('There are currently no tickets in this workspace queue.'),
      'Expected empty queue description'
    );
  });

  // 7. Status update through ConversationTimelinePanel (genuine interaction, no manual assignment)
  test('7. Status update through ConversationTimelinePanel', async () => {
    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    let updatedStatus: string | null = null;

    await act(async () => {
      root.render(
        React.createElement(ConversationTimelinePanel, {
          ticket: mockLiveTicket1,
          onStatusChange: async (st) => {
            updatedStatus = st;
          },
        })
      );
    });

    function findElements(roots: MockElement[], predicate: (e: MockElement) => boolean): MockElement[] {
      const res: MockElement[] = [];
      function search(el: MockElement) {
        if (predicate(el)) res.push(el);
        for (const child of el.childNodes) {
          if ('nodeType' in child && child.nodeType === 1) {
            search(child as MockElement);
          }
        }
      }
      for (const r of roots) search(r);
      return res;
    }

    const triggers = findElements([container], (el) => el.getAttribute('aria-label') === 'Change ticket status');
    assert.ok(triggers.length > 0, 'Expected status dropdown trigger button');

    // Open Radix DropdownMenu via pointerdown on trigger
    await act(async () => {
      const ev = new Event('pointerdown', { bubbles: true });
      Object.defineProperty(ev, 'button', { value: 0 });
      Object.defineProperty(ev, 'ctrlKey', { value: false });
      triggers[0].dispatchEvent(ev);
    });

    // Find the resolved menu item rendered by Radix Portal in mockDoc.body
    const items = findElements(
      [mockDoc.body, container],
      (el) => el.getAttribute('role') === 'menuitem' && el.textContent.toLowerCase().includes('resolved')
    );
    assert.ok(items.length > 0, 'Expected resolved status menu item in opened dropdown');

    await act(async () => {
      const pu = new Event('pointerup', { bubbles: true });
      Object.defineProperty(pu, 'button', { value: 0 });
      items[0].dispatchEvent(pu);
      items[0].dispatchEvent(new Event('click', { bubbles: true }));
    });

    assert.equal(updatedStatus, 'resolved', 'Expected onStatusChange callback to be invoked with resolved');
  });

  // 8. Priority update through ConversationTimelinePanel (genuine interaction, no manual assignment)
  test('8. Priority update through ConversationTimelinePanel', async () => {
    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    let updatedPriority: string | null = null;

    await act(async () => {
      root.render(
        React.createElement(ConversationTimelinePanel, {
          ticket: mockLiveTicket1,
          onPriorityChange: async (pr) => {
            updatedPriority = pr;
          },
        })
      );
    });

    function findElements(roots: MockElement[], predicate: (e: MockElement) => boolean): MockElement[] {
      const res: MockElement[] = [];
      function search(el: MockElement) {
        if (predicate(el)) res.push(el);
        for (const child of el.childNodes) {
          if ('nodeType' in child && child.nodeType === 1) {
            search(child as MockElement);
          }
        }
      }
      for (const r of roots) search(r);
      return res;
    }

    const triggers = findElements([container], (el) => el.getAttribute('aria-label') === 'Change ticket priority');
    assert.ok(triggers.length > 0, 'Expected priority dropdown trigger button');

    // Open Radix DropdownMenu via pointerdown on trigger
    await act(async () => {
      const ev = new Event('pointerdown', { bubbles: true });
      Object.defineProperty(ev, 'button', { value: 0 });
      Object.defineProperty(ev, 'ctrlKey', { value: false });
      triggers[0].dispatchEvent(ev);
    });

    const items = findElements(
      [mockDoc.body, container],
      (el) => el.getAttribute('role') === 'menuitem' && el.textContent.toLowerCase().includes('low')
    );
    assert.ok(items.length > 0, 'Expected low priority menu item in opened dropdown');

    await act(async () => {
      const pu = new Event('pointerup', { bubbles: true });
      Object.defineProperty(pu, 'button', { value: 0 });
      items[0].dispatchEvent(pu);
      items[0].dispatchEvent(new Event('click', { bubbles: true }));
    });

    assert.equal(updatedPriority, 'low', 'Expected onPriorityChange callback to be invoked with low');
  });

  // 9. Public reply submission (native-like value setter + bubbling input event)
  test('9. Public reply submission passes content and public visibility', async () => {
    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    let sentContent: string | null = null;
    let sentVisibility: string | null = null;

    act(() => {
      root.render(
        React.createElement(TicketReplyComposer, {
          ticket: mockLiveTicket1,
          onSendReply: async (content, visibility) => {
            sentContent = content;
            sentVisibility = visibility;
          },
        })
      );
    });

    function findTextarea(el: MockElement): MockElement | null {
      if (el.tagName === 'TEXTAREA') return el;
      for (const child of el.childNodes) {
        if ('nodeType' in child && child.nodeType === 1) {
          const found = findTextarea(child as MockElement);
          if (found) return found;
        }
      }
      return null;
    }

    const textarea = findTextarea(container);
    assert.ok(textarea, 'Expected composer textarea');

    // Enter message using prototype setter + bubbling input event
    await act(async () => {
      setNativeValue(textarea, 'We have approved a replacement for your monitor.');
      textarea.dispatchEvent(new Event('input', { bubbles: true }));
    });

    function findSendButton(el: MockElement): MockElement | null {
      if (el.tagName === 'BUTTON' && el.textContent.includes('Send Customer Reply')) return el;
      for (const child of el.childNodes) {
        if ('nodeType' in child && child.nodeType === 1) {
          const found = findSendButton(child as MockElement);
          if (found) return found;
        }
      }
      return null;
    }

    const sendBtn = findSendButton(container);
    assert.ok(sendBtn, 'Expected Send button');
    assert.equal(sendBtn.disabled, false, 'Send button must be enabled after entering text');

    await act(async () => {
      sendBtn.dispatchEvent(new Event('click', { bubbles: true }));
    });

    assert.equal(sentContent, 'We have approved a replacement for your monitor.');
    assert.equal(sentVisibility, 'public');
  });

  // 10. Internal note submission (native-like value setter + bubbling input event)
  test('10. Internal note submission switches mode and passes internal visibility', async () => {
    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    let sentContent: string | null = null;
    let sentVisibility: string | null = null;

    act(() => {
      root.render(
        React.createElement(TicketReplyComposer, {
          ticket: mockLiveTicket1,
          onSendReply: async (content, visibility) => {
            sentContent = content;
            sentVisibility = visibility;
          },
        })
      );
    });

    function findButtons(el: MockElement): MockElement[] {
      const res: MockElement[] = [];
      if (el.tagName === 'BUTTON') res.push(el);
      for (const child of el.childNodes) {
        if ('nodeType' in child && child.nodeType === 1) {
          res.push(...findButtons(child as MockElement));
        }
      }
      return res;
    }

    const buttons = findButtons(container);
    const internalModeBtn = buttons.find((btn) => btn.textContent.includes('Internal Staff Note'));
    assert.ok(internalModeBtn, 'Expected Internal Staff Note mode button');

    // Switch to internal mode
    await act(async () => {
      internalModeBtn.dispatchEvent(new Event('click', { bubbles: true }));
    });

    function findTextarea(el: MockElement): MockElement | null {
      if (el.tagName === 'TEXTAREA') return el;
      for (const child of el.childNodes) {
        if ('nodeType' in child && child.nodeType === 1) {
          const found = findTextarea(child as MockElement);
          if (found) return found;
        }
      }
      return null;
    }

    const textarea = findTextarea(container);
    assert.ok(textarea, 'Expected textarea');

    // Enter content through native-like setter + bubbling input event
    await act(async () => {
      setNativeValue(textarea, 'Courier inspection confirmed packaging punctured prior to delivery.');
      textarea.dispatchEvent(new Event('input', { bubbles: true }));
    });

    const refreshedButtons = findButtons(container);
    const saveNoteBtn = refreshedButtons.find((btn) => btn.textContent.includes('Save Internal Note'));
    assert.ok(saveNoteBtn, 'Expected Save Internal Note button');
    assert.equal(saveNoteBtn.disabled, false, 'Save button must be enabled after entering text');

    await act(async () => {
      saveNoteBtn.dispatchEvent(new Event('click', { bubbles: true }));
    });

    assert.equal(
      sentContent,
      'Courier inspection confirmed packaging punctured prior to delivery.'
    );
    assert.equal(sentVisibility, 'internal');
  });

  // 11. Failed reply preserves the user draft and displays error feedback
  test('11. Failed reply preserves the draft and displays error feedback', async () => {
    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    act(() => {
      root.render(
        React.createElement(TicketReplyComposer, {
          ticket: mockLiveTicket1,
          onSendReply: async () => {
            throw new Error('500 Internal Server Error: Database write timed out');
          },
        })
      );
    });

    function findTextarea(el: MockElement): MockElement | null {
      if (el.tagName === 'TEXTAREA') return el;
      for (const child of el.childNodes) {
        if ('nodeType' in child && child.nodeType === 1) {
          const found = findTextarea(child as MockElement);
          if (found) return found;
        }
      }
      return null;
    }

    const textarea = findTextarea(container);
    assert.ok(textarea, 'Expected composer textarea');

    const draftText = 'Draft message with critical customer details';
    await act(async () => {
      setNativeValue(textarea, draftText);
      textarea.dispatchEvent(new Event('input', { bubbles: true }));
    });

    function findSendButton(el: MockElement): MockElement | null {
      if (el.tagName === 'BUTTON' && el.textContent.includes('Send Customer Reply')) return el;
      for (const child of el.childNodes) {
        if ('nodeType' in child && child.nodeType === 1) {
          const found = findSendButton(child as MockElement);
          if (found) return found;
        }
      }
      return null;
    }

    const sendBtn = findSendButton(container);
    assert.ok(sendBtn, 'Expected Send button');

    await act(async () => {
      sendBtn.dispatchEvent(new Event('click', { bubbles: true }));
    });

    // Verify error banner is displayed
    const rendered = container.textContent;
    assert.ok(
      rendered.includes('Database write timed out'),
      'Expected error message in feedback banner'
    );
    assert.ok(
      rendered.includes('your draft has been preserved'),
      'Expected draft preservation notice'
    );

    // Verify no success confirmation message is displayed
    assert.ok(
      !rendered.includes('Customer reply recorded'),
      'Must not display success confirmation on error'
    );

    // Verify the textarea content was preserved!
    assert.equal(textarea.value, draftText, 'Expected draft text to remain in textarea');
  });

  // 12. Workspace switch clears previous queue and detail content immediately (deterministic deferred promises)
  test('12. Workspace switch clears previous queue and detail content immediately', async () => {
    let activeWsId = 'ws-tenant-1';
    const deferredWs2Queue = createDeferred<Response>();

    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();

      // Workspace 1 endpoints
      if (urlStr.includes('/workspaces/ws-tenant-1/tickets/')) {
        return new Response(JSON.stringify(mockBackendTicket1DetailResponse), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (urlStr.includes('/workspaces/ws-tenant-1/tickets')) {
        const listRes: TicketListResponse = {
          items: [mockBackendTicket1Response],
          total: 1,
          limit: 50,
          offset: 0,
        };
        return new Response(JSON.stringify(listRes), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }

      // Workspace 2 endpoints (controlled via deferred promise)
      if (urlStr.includes('/workspaces/ws-tenant-2/tickets/')) {
        return new Response(JSON.stringify(mockBackendTicket2DetailResponse), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (urlStr.includes('/workspaces/ws-tenant-2/tickets')) {
        return await deferredWs2Queue.promise;
      }

      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    function TestApp({ wsId }: { wsId: string }) {
      return React.createElement(
        AuthContext.Provider,
        { value: createMockAuthContext(wsId) },
        React.createElement(TicketResolutionWorkspace, { mode: 'live' })
      );
    }

    // Step 1: Render Workspace 1
    await act(async () => {
      root.render(React.createElement(TestApp, { wsId: activeWsId }));
    });

    // Wait for workspace 1 queue to settle
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });

    // Step 2: Confirm workspace 1 ticket is rendered
    assert.ok(
      container.textContent.includes('Broken Screen On Delivery'),
      'Workspace 1 ticket subject must appear'
    );
    assert.ok(
      container.textContent.includes('TKT-1001'),
      'Workspace 1 ticket display ID must appear'
    );

    // Step 3: Switch to Workspace 2 (request remains pending in deferredWs2Queue)
    activeWsId = 'ws-tenant-2';

    await act(async () => {
      root.render(React.createElement(TestApp, { wsId: activeWsId }));
    });

    // Step 4: Immediately during transition, workspace 1 content must disappear!
    const postSwitchContent = container.textContent;
    assert.ok(
      !postSwitchContent.includes('Broken Screen On Delivery'),
      'Workspace 1 ticket subject must disappear immediately on tenant switch'
    );
    assert.ok(
      !postSwitchContent.includes('TKT-1001'),
      'Workspace 1 ticket display ID must disappear immediately on tenant switch'
    );
    assert.ok(
      !postSwitchContent.includes('Sarah Connor'),
      'Workspace 1 customer name must disappear immediately on tenant switch'
    );

    // Step 5: Resolve Workspace 2 queue request
    const ws2ListRes: TicketListResponse = {
      items: [mockBackendTicket2Response],
      total: 1,
      limit: 50,
      offset: 0,
    };
    deferredWs2Queue.resolve(
      new Response(JSON.stringify(ws2ListRes), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    // Step 6: Wait for workspace 2 queue to settle
    await act(async () => {
      await deferredWs2Queue.promise;
      await new Promise((r) => setTimeout(r, 20));
    });

    // Step 7: Confirm Workspace 2 ticket appears and Workspace 1 data is completely absent
    const finalContent = container.textContent;
    assert.ok(
      finalContent.includes('Delayed Shipment Inquiry'),
      'Workspace 2 ticket subject must appear after resolution'
    );
    assert.ok(
      finalContent.includes('TKT-2002'),
      'Workspace 2 ticket display ID must appear after resolution'
    );
    assert.ok(
      !finalContent.includes('Broken Screen On Delivery'),
      'Workspace 1 ticket subject must not remain in final content'
    );
    assert.ok(
      !finalContent.includes('TKT-1001'),
      'Workspace 1 display ID must not remain in final content'
    );
    assert.ok(
      !finalContent.includes('Sarah Connor'),
      'Workspace 1 customer details must not remain in final content'
    );
  });

  const createMockAuthValue = (): AuthContextValue => ({
    user: {
      id: 'user-1',
      email: 'agent@supportflow.ai',
      full_name: 'Support Staff',
      is_active: true,
      is_verified: true,
      created_at: '2026-01-01T00:00:00Z',
      workspaces: [
        {
          workspace_id: '00000000-0000-4000-8000-000000000001',
          workspace_name: 'SupportFlow Demo',
          workspace_slug: 'supportflow-demo',
          role: 'agent',
          status: 'active',
        },
      ],
    },
    status: 'authenticated',
    isAuthenticated: true,
    isLoading: false,
    error: null,
    activeWorkspace: {
      workspace_id: '00000000-0000-4000-8000-000000000001',
      workspace_name: 'SupportFlow Demo',
      workspace_slug: 'supportflow-demo',
      role: 'agent',
      status: 'active',
    },
    selectWorkspace: () => true,
    login: async () => {},
    logout: async () => {},
    refresh: async () => {},
    refreshProfile: async () => {},
  });

  // 13. Live ticket AI investigation panel renders Knowledge Base RAG lookup (renderToStaticMarkup)
  test('13. Live ticket AI investigation panel renders Knowledge Base RAG lookup', () => {
    const html = renderToStaticMarkup(
      React.createElement(
        AuthContext.Provider,
        { value: createMockAuthValue() },
        React.createElement(AiInvestigationPanel, {
          ticket: mockLiveTicket1,
        })
      )
    );

    assert.ok(html.includes('AI Investigation'), 'Expected AI Investigation heading');
    assert.ok(
      html.includes('Knowledge Base Policy Lookup'),
      'Expected Knowledge Base Policy Lookup section'
    );
    assert.ok(
      html.includes('No knowledge bases found in this workspace.'),
      'Expected empty knowledge base state during static render'
    );
    assert.ok(
      html.includes('Automated Actions (Preview — Coming Soon)'),
      'Expected Automated Actions Coming Soon section'
    );

    // Assert absence of fabricated recommendations, proposals, or approvals
    assert.ok(!html.includes('Approve Action'), 'Must not display action approval button');
    assert.ok(!html.includes('Supervisor approval required'), 'Must not display supervisor approval requirement');
    assert.ok(!html.includes('Replacement Required'), 'Must not display simulated replacement recommendation');
    assert.ok(!html.includes('Grounded In Store Policy'), 'Must not display simulated policy grounding');
    assert.ok(!html.includes('% Confidence'), 'Must not display confidence percentage');
  });

  // 14. Demo preview mode remains functional with static scenarios (renderToStaticMarkup)
  test('14. Demo preview mode remains functional with static scenarios', () => {
    const html = renderToStaticMarkup(
      React.createElement(
        AuthContext.Provider,
        { value: createMockAuthValue() },
        React.createElement(TicketResolutionWorkspace, {
          mode: 'demo',
          initialTickets: DEMO_TICKETS,
        })
      )
    );

    // Assert demo environment labels and scenarios
    assert.ok(html.includes('Demo Environment'), 'Expected Demo Environment badge');
    assert.ok(
      html.includes('6 Deterministic Scenarios'),
      'Expected demo workspace subtitle'
    );
    assert.ok(html.includes('TKT-1040'), 'Expected first demo ticket TKT-1040 in queue');
    assert.ok(html.includes('Need to exchange trail boots for size 8.5'), 'Expected demo ticket subject');

    // Assert demo AI investigation is available
    assert.ok(html.includes('AI Investigation'), 'Expected AI Investigation panel');
    assert.ok(html.includes('Triage Classification'), 'Expected Triage Classification');
    assert.ok(html.includes('Detected Intent'), 'Expected Detected Intent');

    // Confirm live and demo tickets are not mixed
    assert.ok(!html.includes(MOCK_TICKET_1_UUID), 'Demo workspace must not contain live ticket UUID');
    assert.ok(!html.includes('TKT-1001'), 'Demo workspace must not contain live ticket display ID');
  });

  test('15. DemoAiInvestigationPanel renders approval feedback and hides button once approved', () => {
    const baseTicket = DEMO_TICKETS[0];
    const pendingHtml = renderToStaticMarkup(
      React.createElement(DemoAiInvestigationPanel, {
        ticket: baseTicket,
        onActionApprove: () => {},
      })
    );
    assert.ok(
      pendingHtml.includes('Simulate Action Approval (Demo)'),
      'Expected approval button when not yet approved'
    );
    assert.ok(
      !pendingHtml.includes('Action Approved (Demo)'),
      'Must not show approved badge before approval'
    );

    const approvedTicket = {
      ...baseTicket,
      aiInvestigation: {
        ...baseTicket.aiInvestigation!,
        proposedAction: {
          ...baseTicket.aiInvestigation!.proposedAction!,
          status: 'approved' as const,
        },
      },
    };
    const approvedHtml = renderToStaticMarkup(
      React.createElement(DemoAiInvestigationPanel, {
        ticket: approvedTicket,
        onActionApprove: () => {},
      })
    );
    assert.ok(
      approvedHtml.includes('Action Approved (Demo)'),
      'Expected Action Approved (Demo) after approval'
    );
    assert.ok(
      !approvedHtml.includes('Simulate Action Approval (Demo)'),
      'Must not render approval button after approval'
    );
  });
});
