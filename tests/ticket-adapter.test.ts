/**
 * SupportFlow AI — Ticket Data Adapter Unit Tests.
 *
 * Runs on Node.js native test runner (node:test + node:assert/strict).
 *
 * Validates:
 * 1. Complete ticket mapping (UUID preservation, displayId, timestamps, SLA).
 * 2. Customer profile mapping (full_name -> name, tier normalization, metrics, contact).
 * 3. Customer initials derivation (multi-word, single-word, email fallback, null customer).
 * 4. Nullable order handling (order: null -> undefined, order linked -> full CustomerOrderSummary).
 * 5. Order item mapping (sku, title, variant, quantity, minor units, return eligibility, image).
 * 6. Assigned agent mapping (assigned_agent object -> string name, null -> undefined).
 * 7. SLA and timestamp mapping (ISO datetime preservation, remaining minutes).
 * 8. Ticket detail messages mapping (complete thread conversion).
 * 9. Message visibility (public customer message vs. private internal staff note).
 * 10. Nullable author avatar and contact info handling.
 * 11. Empty message collection for list response tickets.
 * 12. Explicit null AI investigation state for live tickets and demo compatibility.
 * 13. Order item UUID preservation and backward compatibility.
 * 14. Non-fabrication of shipping address and customer membership date.
 */

import { test, describe } from 'node:test';
import assert from 'node:assert/strict';

import {
  adaptCustomerProfile,
  adaptOrderItem,
  adaptOrderSummary,
  adaptTicketDetailResponse,
  adaptTicketMessageResponse,
  adaptTicketResponse,
  computeSlaRemainingMinutes,
  normalizeCustomerTier,
  normalizeOrderFulfillmentStatus,
  normalizeShippingCarrier,
} from '../lib/adapters/ticket-adapter';
import { DEMO_TICKETS } from '../lib/demo/ecommerce-fixtures';
import type { OrderItem } from '../lib/demo/types';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { AiInvestigationPanel } from '../components/tickets/ai-investigation-panel';
import type {
  TicketCustomerSummary,
  TicketDetailResponse,
  TicketMessageResponse,
  TicketOrderItemSummary,
  TicketOrderSummary,
  TicketResponse,
} from '../lib/types/tickets';

// Independent realistic backend-shaped test fixtures (NOT demo fixtures)
const BACKEND_TICKET_ID = 'e8b2b73e-3cb7-4a0f-897b-95a28b0c6110';
const BACKEND_CUSTOMER_ID = 'c1a7d650-6a98-4b72-b8d4-54e6371c8901';
const BACKEND_ORDER_ID = 'a4f32c91-912b-4263-8321-19348b6c0001';
const BACKEND_AGENT_ID = 'f0e21a89-4567-4e9b-8324-9876543210ab';
const BACKEND_ITEM_ID = 'b7e12345-6789-4abc-def0-123456789abc';
const BACKEND_MSG_1_ID = '11111111-2222-3333-4444-555555555555';
const BACKEND_MSG_2_ID = '66666666-7777-8888-9999-000000000000';

const sampleBackendCustomer: TicketCustomerSummary = {
  id: BACKEND_CUSTOMER_ID,
  full_name: 'Elena Rostova',
  email: 'elena.rostova@example.com',
  tier: 'vip',
  lifetime_orders: 8,
  lifetime_spend_minor: 48500,
  currency: 'USD',
  phone: '+15559876543',
};

const sampleBackendOrderItem: TicketOrderItemSummary = {
  id: BACKEND_ITEM_ID,
  sku: 'GRND-STN-MATTE',
  title: 'Stainless Steel Conical Burr Grinder',
  variant: 'Matte Charcoal',
  quantity: 2,
  unit_price_minor: 14900,
  return_eligible: true,
  image_url: 'https://cdn.example.com/products/grinder.jpg',
};

const sampleBackendOrder: TicketOrderSummary = {
  id: BACKEND_ORDER_ID,
  order_number: 'ORD-2026-8899',
  status: 'shipped',
  order_date: '2026-11-20T08:30:00Z',
  delivered_date: '2026-11-24T14:15:00Z',
  currency: 'USD',
  total_minor: 29800,
  tracking_number: 'TRK-FEDEX-998877',
  carrier: 'fedex',
  items: [sampleBackendOrderItem],
};

const sampleBackendTicket: TicketResponse = {
  id: BACKEND_TICKET_ID,
  display_id: 'TKT-1037',
  customer_id: BACKEND_CUSTOMER_ID,
  order_id: BACKEND_ORDER_ID,
  assigned_agent_id: BACKEND_AGENT_ID,
  subject: 'Burr grinder motor stalling under light roast',
  status: 'open',
  priority: 'high',
  category: 'damaged_item',
  channel: 'email',
  sla_deadline: '2026-11-26T22:00:00Z',
  sla_remaining_minutes: 185,
  created_at: '2026-11-26T10:00:00Z',
  updated_at: '2026-11-26T10:15:00Z',
  customer: sampleBackendCustomer,
  order: sampleBackendOrder,
  assigned_agent: {
    id: BACKEND_AGENT_ID,
    email: 'marcus.agent@supportflow.ai',
    full_name: 'Marcus Brody',
  },
};

const sampleBackendMessages: TicketMessageResponse[] = [
  {
    id: BACKEND_MSG_1_ID,
    ticket_id: BACKEND_TICKET_ID,
    author_type: 'customer',
    author_name: 'Elena Rostova',
    author_avatar: null,
    visibility: 'public',
    content: 'When I grind dense Ethiopian beans, the burr stops spinning completely.',
    created_at: '2026-11-26T10:00:00Z',
  },
  {
    id: BACKEND_MSG_2_ID,
    ticket_id: BACKEND_TICKET_ID,
    author_type: 'agent',
    author_name: 'Marcus Brody',
    author_avatar: 'MB',
    visibility: 'internal',
    content: 'Internal note: known capacitor issue on batch #4410. Replacement unit authorized.',
    created_at: '2026-11-26T10:20:00Z',
  },
];

const sampleBackendDetail: TicketDetailResponse = {
  ...sampleBackendTicket,
  messages: sampleBackendMessages,
};

describe('SupportFlow AI — Ticket Data Adapter', () => {
  describe('1. Complete Ticket Mapping (adaptTicketResponse)', () => {
    test('accurately maps all core fields and preserves UUID and display_id', () => {
      const adapted = adaptTicketResponse(sampleBackendTicket);

      assert.equal(adapted.id, BACKEND_TICKET_ID);
      assert.equal(adapted.displayId, 'TKT-1037');
      assert.equal(adapted.subject, 'Burr grinder motor stalling under light roast');
      assert.equal(adapted.status, 'open');
      assert.equal(adapted.priority, 'high');
      assert.equal(adapted.category, 'damaged_item');
      assert.equal(adapted.channel, 'email');
      assert.equal(adapted.createdAt, '2026-11-26T10:00:00Z');
      assert.equal(adapted.updatedAt, '2026-11-26T10:15:00Z');
      assert.equal(adapted.slaDeadline, '2026-11-26T22:00:00Z');
      assert.equal(adapted.slaRemainingMinutes, 185);
      assert.deepEqual(adapted.messages, []);
      assert.equal(adapted.aiInvestigation, null);
    });

    test('preserves genuine zero and negative sla_remaining_minutes (breached SLA)', () => {
      const ticketWithZeroSla: TicketResponse = {
        ...sampleBackendTicket,
        sla_remaining_minutes: 0,
      };
      assert.equal(adaptTicketResponse(ticketWithZeroSla).slaRemainingMinutes, 0);

      const ticketWithNegativeSla: TicketResponse = {
        ...sampleBackendTicket,
        sla_remaining_minutes: -42,
      };
      assert.equal(adaptTicketResponse(ticketWithNegativeSla).slaRemainingMinutes, -42);
    });

    test('dynamically computes remaining minutes from sla_deadline when sla_remaining_minutes is null', () => {
      // 2 hours in future
      const futureDeadline = new Date(Date.now() + 120 * 60 * 1000).toISOString();
      const ticketWithNullMinutes: TicketResponse = {
        ...sampleBackendTicket,
        sla_deadline: futureDeadline,
        sla_remaining_minutes: null as unknown as number,
      };
      const adapted = adaptTicketResponse(ticketWithNullMinutes);
      // Should be approximately 119-120 minutes, strictly > 0 (NOT breached 0)
      assert.ok(adapted.slaRemainingMinutes >= 118 && adapted.slaRemainingMinutes <= 120);

      // Dynamic calculation helper unit tests
      assert.equal(computeSlaRemainingMinutes(185, futureDeadline), 185);
      assert.equal(computeSlaRemainingMinutes(0, futureDeadline), 0);
      assert.equal(computeSlaRemainingMinutes(-15, futureDeadline), -15);
      assert.equal(computeSlaRemainingMinutes(null, null), 0);
      assert.equal(computeSlaRemainingMinutes(undefined, undefined), 0);
    });
  });

  describe('2. Customer Field Mapping & Initials Derivation', () => {
    test('maps customer full_name to name, normalizes tier to uppercase VIP, and derives initials avatar', () => {
      const profile = adaptCustomerProfile(sampleBackendCustomer);

      assert.equal(profile.id, BACKEND_CUSTOMER_ID);
      assert.equal(profile.name, 'Elena Rostova');
      assert.equal(profile.email, 'elena.rostova@example.com');
      assert.equal(profile.avatar, 'ER');
      assert.equal(profile.tier, 'VIP');
      assert.equal(profile.lifetimeOrders, 8);
      assert.equal(profile.lifetimeSpendMinor, 48500);
      assert.equal(profile.currency, 'USD');
      assert.equal(profile.phone, '+15559876543');
      // Backend customer summary does not supply membership date; must not fabricate ticket time or current date
      assert.equal(profile.memberSince, undefined);
    });

    test('derives correct initials for single-name customer', () => {
      const singleNameCustomer: TicketCustomerSummary = {
        ...sampleBackendCustomer,
        full_name: 'Cher',
      };
      const profile = adaptCustomerProfile(singleNameCustomer);
      assert.equal(profile.avatar, 'CH');
    });

    test('falls back to email prefix when customer full_name is empty or whitespace', () => {
      const noNameCustomer: TicketCustomerSummary = {
        ...sampleBackendCustomer,
        full_name: '   ',
        email: 'dev.tester@example.com',
      };
      const profile = adaptCustomerProfile(noNameCustomer);
      assert.equal(profile.avatar, 'DT');
    });

    test('gracefully handles completely null customer with safe fallback profile', () => {
      const profile = adaptCustomerProfile(null);

      assert.equal(profile.id, '');
      assert.equal(profile.name, 'Unknown Customer');
      assert.equal(profile.avatar, 'UC');
      assert.equal(profile.tier, 'Unknown');
      assert.equal(profile.lifetimeOrders, 0);
      assert.equal(profile.lifetimeSpendMinor, 0);
      // Currency and membership date must not be fabricated when customer is missing
      assert.equal(profile.currency, '');
      assert.equal(profile.memberSince, undefined);
      assert.equal(profile.phone, undefined);
    });

    test('does not invent USD currency when customer currency is empty or whitespace', () => {
      const customerWithoutCurrency: TicketCustomerSummary = {
        ...sampleBackendCustomer,
        currency: '   ',
      };
      const profile = adaptCustomerProfile(customerWithoutCurrency);
      assert.equal(profile.currency, '');
    });

    test('correctly normalizes all allowed customer tiers and preserves Unknown', () => {
      assert.equal(normalizeCustomerTier('vip'), 'VIP');
      assert.equal(normalizeCustomerTier('VIP'), 'VIP');
      assert.equal(normalizeCustomerTier('wholesale'), 'Wholesale');
      assert.equal(normalizeCustomerTier('Wholesale'), 'Wholesale');
      assert.equal(normalizeCustomerTier('standard'), 'Standard');
      assert.equal(normalizeCustomerTier('Standard'), 'Standard');
      // Unknown tier must NOT be silently converted to Standard
      assert.equal(normalizeCustomerTier('unknown_tier'), 'Unknown');
      assert.equal(normalizeCustomerTier('gold'), 'Unknown');
      assert.equal(normalizeCustomerTier(null), 'Unknown');
      assert.equal(normalizeCustomerTier(undefined), 'Unknown');
      assert.equal(normalizeCustomerTier(''), 'Unknown');
    });
  });

  describe('3. Nullable Order Handling & Order Item Mapping', () => {
    test('maps complete order summary including carrier, tracking, and items without fabricating shipping address', () => {
      const orderSummary = adaptOrderSummary(sampleBackendOrder);

      assert.ok(orderSummary);
      assert.equal(orderSummary.orderId, BACKEND_ORDER_ID);
      assert.equal(orderSummary.orderNumber, 'ORD-2026-8899');
      assert.equal(orderSummary.status, 'shipped');
      assert.equal(orderSummary.orderDate, '2026-11-20T08:30:00Z');
      assert.equal(orderSummary.deliveredDate, '2026-11-24T14:15:00Z');
      assert.equal(orderSummary.totalMinor, 29800);
      assert.equal(orderSummary.currency, 'USD');
      assert.equal(orderSummary.trackingNumber, 'TRK-FEDEX-998877');
      assert.equal(orderSummary.carrier, 'FedEx');
      // Backend supplies no shipping address data; must not fabricate blank address or customer recipient
      assert.equal(orderSummary.shippingAddress, undefined);
      assert.equal(orderSummary.items.length, 1);
    });

    test('does not invent USD currency when order currency is missing or empty', () => {
      const orderWithoutCurrency: TicketOrderSummary = {
        ...sampleBackendOrder,
        currency: '',
      };
      const orderSummary = adaptOrderSummary(orderWithoutCurrency);
      assert.ok(orderSummary);
      assert.equal(orderSummary.currency, '');
    });

    test('maps individual order item fields and preserves backend item UUID', () => {
      const item = adaptOrderItem(sampleBackendOrderItem);

      assert.equal(item.id, BACKEND_ITEM_ID);
      assert.equal(item.sku, 'GRND-STN-MATTE');
      assert.equal(item.title, 'Stainless Steel Conical Burr Grinder');
      assert.equal(item.variant, 'Matte Charcoal');
      assert.equal(item.quantity, 2);
      assert.equal(item.unitPriceMinor, 14900);
      assert.equal(item.returnEligible, true);
      assert.equal(item.imageUrl, 'https://cdn.example.com/products/grinder.jpg');
    });

    test('verifies demo order items remain backward-compatible without an explicit id', () => {
      const demoItem: OrderItem = {
        sku: 'DEMO-SKU-001',
        title: 'Demo Item Without UUID',
        quantity: 1,
        unitPriceMinor: 5000,
        returnEligible: true,
      };
      // Should conform to OrderItem type where id is optional
      assert.equal(demoItem.id, undefined);
      assert.equal(demoItem.sku, 'DEMO-SKU-001');
    });

    test('returns undefined when order is null or undefined (unlinked order)', () => {
      assert.equal(adaptOrderSummary(null), undefined);
      assert.equal(adaptOrderSummary(undefined), undefined);

      const ticketWithoutOrder: TicketResponse = {
        ...sampleBackendTicket,
        order_id: null,
        order: null,
      };
      const adapted = adaptTicketResponse(ticketWithoutOrder);
      assert.equal(adapted.order, undefined);
    });

    test('normalizes missing or unrecognized carrier to Unknown and does not invent FedEx', () => {
      assert.equal(normalizeShippingCarrier('fedex'), 'FedEx');
      assert.equal(normalizeShippingCarrier('FEDEX'), 'FedEx');
      assert.equal(normalizeShippingCarrier('ups'), 'UPS');
      assert.equal(normalizeShippingCarrier('usps'), 'USPS');
      assert.equal(normalizeShippingCarrier('dhl'), 'DHL');
      // Unrecognized and missing carriers must NOT invent FedEx
      assert.equal(normalizeShippingCarrier('unknown_courier'), 'Unknown');
      assert.equal(normalizeShippingCarrier('Royal Mail'), 'Unknown');
      assert.equal(normalizeShippingCarrier(null), 'Unknown');
      assert.equal(normalizeShippingCarrier(undefined), 'Unknown');
      assert.equal(normalizeShippingCarrier(''), 'Unknown');
    });

    test('maps order with null tracking number and carrier cleanly without data invention', () => {
      const orderWithoutLogistics: TicketOrderSummary = {
        ...sampleBackendOrder,
        tracking_number: null,
        carrier: null,
      };
      const adapted = adaptOrderSummary(orderWithoutLogistics);
      assert.ok(adapted);
      assert.equal(adapted.trackingNumber, 'Unassigned');
      assert.equal(adapted.carrier, 'Unknown');
    });

    test('normalizes order fulfillment status values and preserves unknown status', () => {
      assert.equal(normalizeOrderFulfillmentStatus('delivered'), 'delivered');
      assert.equal(normalizeOrderFulfillmentStatus('SHIPPED'), 'shipped');
      assert.equal(normalizeOrderFulfillmentStatus('processing'), 'processing');
      assert.equal(normalizeOrderFulfillmentStatus('unfulfilled'), 'unfulfilled');
      assert.equal(normalizeOrderFulfillmentStatus('cancelled'), 'cancelled');
      assert.equal(normalizeOrderFulfillmentStatus('returned'), 'returned');
      // Unknown status must NOT be converted to processing
      assert.equal(normalizeOrderFulfillmentStatus('unknown_status'), 'unknown');
      assert.equal(normalizeOrderFulfillmentStatus('pending_warehouse'), 'unknown');
      assert.equal(normalizeOrderFulfillmentStatus(null), 'unknown');
      assert.equal(normalizeOrderFulfillmentStatus(undefined), 'unknown');
      assert.equal(normalizeOrderFulfillmentStatus(''), 'unknown');
    });
  });

  describe('4. Assigned Agent Mapping', () => {
    test('maps assigned_agent.full_name to assignedAgent string property', () => {
      const adapted = adaptTicketResponse(sampleBackendTicket);
      assert.equal(adapted.assignedAgent, 'Marcus Brody');
    });

    test('maps unassigned ticket to undefined assignedAgent', () => {
      const unassignedTicket: TicketResponse = {
        ...sampleBackendTicket,
        assigned_agent_id: null,
        assigned_agent: null,
      };
      const adapted = adaptTicketResponse(unassignedTicket);
      assert.equal(adapted.assignedAgent, undefined);
    });
  });

  describe('5. Ticket Detail Messages Mapping (adaptTicketDetailResponse)', () => {
    test('maps full message thread and distinguishes public vs. internal messages', () => {
      const adapted = adaptTicketDetailResponse(sampleBackendDetail);

      assert.equal(adapted.messages.length, 2);
      assert.equal(adapted.aiInvestigation, null);

      const [msg1, msg2] = adapted.messages;

      // Public Customer message
      assert.equal(msg1.id, BACKEND_MSG_1_ID);
      assert.equal(msg1.ticketId, BACKEND_TICKET_ID);
      assert.equal(msg1.authorType, 'customer');
      assert.equal(msg1.authorName, 'Elena Rostova');
      assert.equal(msg1.authorAvatar, undefined);
      assert.equal(msg1.visibility, 'public');
      assert.equal(msg1.content, 'When I grind dense Ethiopian beans, the burr stops spinning completely.');
      assert.equal(msg1.timestamp, '2026-11-26T10:00:00Z');
      assert.deepEqual(msg1.attachments, []);

      // Internal Staff Note
      assert.equal(msg2.id, BACKEND_MSG_2_ID);
      assert.equal(msg2.ticketId, BACKEND_TICKET_ID);
      assert.equal(msg2.authorType, 'agent');
      assert.equal(msg2.authorName, 'Marcus Brody');
      assert.equal(msg2.authorAvatar, 'MB');
      assert.equal(msg2.visibility, 'internal');
      assert.equal(msg2.content, 'Internal note: known capacitor issue on batch #4410. Replacement unit authorized.');
      assert.equal(msg2.timestamp, '2026-11-26T10:20:00Z');
      assert.deepEqual(msg2.attachments, []);
    });

    test('handles ticket detail with empty messages list', () => {
      const detailWithoutMessages: TicketDetailResponse = {
        ...sampleBackendTicket,
        messages: [],
      };
      const adapted = adaptTicketDetailResponse(detailWithoutMessages);
      assert.equal(adapted.messages.length, 0);
    });

    test('adaptTicketMessageResponse preserves authorAvatar when present and sets undefined when null', () => {
      const msgWithAvatar: TicketMessageResponse = {
        id: 'msg-with-avatar',
        ticket_id: BACKEND_TICKET_ID,
        author_type: 'agent',
        author_name: 'Agent A',
        author_avatar: 'AA',
        visibility: 'public',
        content: 'Hello',
        created_at: '2026-11-26T10:00:00Z',
      };
      const adaptedWith = adaptTicketMessageResponse(msgWithAvatar);
      assert.equal(adaptedWith.authorAvatar, 'AA');

      const msgWithoutAvatar: TicketMessageResponse = {
        ...msgWithAvatar,
        author_avatar: null,
      };
      const adaptedWithout = adaptTicketMessageResponse(msgWithoutAvatar);
      assert.equal(adaptedWithout.authorAvatar, undefined);
    });
  });

  describe('6. Explicit Null AI Investigation and Demo Compatibility', () => {
    test('live ticket maps aiInvestigation strictly to null without manufactured data', () => {
      const adaptedListTicket = adaptTicketResponse(sampleBackendTicket);
      assert.equal(adaptedListTicket.aiInvestigation, null);

      const adaptedDetailTicket = adaptTicketDetailResponse(sampleBackendDetail);
      assert.equal(adaptedDetailTicket.aiInvestigation, null);
    });

    test('preserves existing demo tickets with full non-null AI investigation data', () => {
      assert.ok(DEMO_TICKETS.length > 0);

      for (const demoTicket of DEMO_TICKETS) {
        // Demo tickets MUST have a non-null AiInvestigationSummary
        assert.ok(demoTicket.aiInvestigation);
        assert.ok(typeof demoTicket.aiInvestigation.confidenceScore === 'number');
        assert.ok(typeof demoTicket.aiInvestigation.sentiment === 'string');
        assert.ok(typeof demoTicket.aiInvestigation.proposedAction === 'object');
        assert.ok(Array.isArray(demoTicket.aiInvestigation.citations));
        assert.ok(Array.isArray(demoTicket.aiInvestigation.toolTraces));
      }
    });

    test('verifies live vs. demo tickets can be distinguished by explicit null check', () => {
      const liveTicket = adaptTicketResponse(sampleBackendTicket);
      const demoTicket = DEMO_TICKETS[0];

      // Live ticket has no AI investigation
      assert.equal(liveTicket.aiInvestigation, null);

      // Demo ticket has active AI investigation
      assert.ok(demoTicket.aiInvestigation);
      assert.ok(demoTicket.aiInvestigation.proposedAction.id);
    });

    test('AiInvestigationPanel verifies absence of authorization controls and action buttons for null AI investigation', () => {
      const liveTicket = adaptTicketResponse(sampleBackendTicket);
      const html = renderToStaticMarkup(
        React.createElement(AiInvestigationPanel, {
          ticket: liveTicket,
        })
      );

      // 1. Must render the exact neutral unavailable message
      assert.ok(
        html.includes(
          'AI investigation is not yet available for this ticket. No automated recommendation or policy evaluation has been generated.'
        )
      );
      assert.ok(html.includes('AI Investigation Unavailable'));
      assert.ok(html.includes('Unavailable'));

      // 2. Must NOT render action recommendation, refund proposal, or authorization buttons
      assert.ok(!html.includes('Recommended Action'));
      assert.ok(!html.includes('Action: refund'));
      assert.ok(!html.includes('Authorize Action (Demo)'));
      assert.ok(!html.includes('Sign Off as Supervisor (Demo)'));
      assert.ok(!html.includes('Autonomous Eligible'));
      assert.ok(!html.includes('Supervisor Approval Req.'));

      // 3. Must NOT render confidence percentages or policy citations
      assert.ok(!html.includes('% Confidence'));
      assert.ok(!html.includes('Policy Citations'));
      assert.ok(!html.includes('Tool Execution Traces'));

      // 4. Must still render customer & commerce context facts safely
      assert.ok(html.includes('Customer &amp; Commerce Context') || html.includes('Customer & Commerce Context'));
      assert.ok(html.includes('Elena Rostova'));
      assert.ok(html.includes('ORD-2026-8899'));
    });

    test('AiInvestigationPanel preserves full interactive display for demo tickets with active AI data', () => {
      const demoTicket = DEMO_TICKETS[0];
      const html = renderToStaticMarkup(
        React.createElement(AiInvestigationPanel, {
          ticket: demoTicket,
        })
      );

      // Demo ticket has confidence badge, recommended action, and citations
      assert.ok(html.includes('Confidence'));
      assert.ok(html.includes('Recommended Action'));
      assert.ok(html.includes('Policy Citations'));
      assert.ok(html.includes('Demo Preview:'));
    });

    test('preserves genuine customer membership dates and shipping addresses in demo fixtures', () => {
      for (const demoTicket of DEMO_TICKETS) {
        // Customer membership date is preserved in demo fixtures
        assert.ok(typeof demoTicket.customer.memberSince === 'string');
        assert.ok(demoTicket.customer.memberSince.length > 0);

        // Order shipping address is preserved in demo fixtures when order exists
        if (demoTicket.order) {
          assert.ok(demoTicket.order.shippingAddress);
          assert.ok(demoTicket.order.shippingAddress.name);
          assert.ok(demoTicket.order.shippingAddress.street);
          assert.ok(demoTicket.order.shippingAddress.city);
        }
      }
    });
  });
});
