/**
 * SupportFlow AI — Ticket Data Adapter.
 *
 * Converts native FastAPI backend ticket and message response structures
 * (lib/types/tickets.ts) into the frontend ticket domain types (lib/demo/types.ts)
 * consumed by the Tickets UI components.
 *
 * Rules:
 * - Pure TypeScript functions without external side effects or state.
 * - Preserves backend UUID identifiers and maps display_id to displayId.
 * - Accurately maps snake_case properties to camelCase UI contracts.
 * - Correctly handles nullable relations (customer, order, assigned agent).
 * - Derives customer initials using the authoritative getUserInitials helper.
 * - Sets aiInvestigation explicitly to null for live tickets until live AI pipelines are connected.
 * - Never modifies backend response contracts or silently drops supported fields.
 */

import { getUserInitials } from '../auth/workspace-utils';
import type {
  TicketCustomerSummary,
  TicketDetailResponse,
  TicketMessageResponse,
  TicketOrderItemSummary,
  TicketOrderSummary,
  TicketResponse,
} from '../types/tickets';
import type {
  CustomerOrderSummary,
  CustomerProfile,
  CustomerTier,
  OrderFulfillmentStatus,
  OrderItem,
  ShippingCarrier,
  SupportTicketDetail,
  TicketMessage,
} from '../demo/types';

/**
 * Normalizes customer tier string into the CustomerTier union type.
 * Returns 'Unknown' when tier is missing or unrecognized.
 */
export function normalizeCustomerTier(tier?: string | null): CustomerTier {
  if (!tier) return 'Unknown';
  const lower = tier.trim().toLowerCase();
  if (lower === 'vip') return 'VIP';
  if (lower === 'wholesale') return 'Wholesale';
  if (lower === 'standard') return 'Standard';
  return 'Unknown';
}

/**
 * Normalizes order fulfillment status string into OrderFulfillmentStatus.
 * Returns 'unknown' when status is missing or unrecognized (does NOT default to 'processing').
 */
export function normalizeOrderFulfillmentStatus(
  status?: string | null
): OrderFulfillmentStatus {
  if (!status) return 'unknown';
  const lower = status.trim().toLowerCase();
  const validStatuses: Set<OrderFulfillmentStatus> = new Set([
    'unfulfilled',
    'processing',
    'shipped',
    'delivered',
    'returned',
    'cancelled',
  ]);
  return validStatuses.has(lower as OrderFulfillmentStatus)
    ? (lower as OrderFulfillmentStatus)
    : 'unknown';
}

/**
 * Normalizes carrier string into ShippingCarrier.
 * Preserves recognized carriers (FedEx, UPS, USPS, DHL) and returns 'Unknown'
 * for missing or unsupported carriers without type assertions or false defaults.
 */
export function normalizeShippingCarrier(
  carrier?: string | null
): ShippingCarrier {
  if (!carrier) return 'Unknown';
  const lower = carrier.trim().toLowerCase();
  if (lower === 'fedex') return 'FedEx';
  if (lower === 'ups') return 'UPS';
  if (lower === 'usps') return 'USPS';
  if (lower === 'dhl') return 'DHL';
  return 'Unknown';
}

/**
 * Computes SLA remaining minutes accurately from backend data.
 *
 * If `slaRemainingMinutes` is a valid finite number (including 0 or negative values),
 * it is preserved exactly as calculated by the backend.
 *
 * If `slaRemainingMinutes` is null or undefined, but a valid `slaDeadline` ISO string
 * is present, the remaining minutes are calculated dynamically relative to the current time.
 * This prevents uncalculated future deadlines from falsely displaying as "SLA Breached".
 *
 * If neither is available, defaults to 0 as a last resort.
 */
export function computeSlaRemainingMinutes(
  slaRemainingMinutes?: number | null,
  slaDeadline?: string | null
): number {
  if (
    typeof slaRemainingMinutes === 'number' &&
    Number.isFinite(slaRemainingMinutes)
  ) {
    return slaRemainingMinutes;
  }

  if (slaDeadline) {
    const deadlineMs = new Date(slaDeadline).getTime();
    if (Number.isFinite(deadlineMs)) {
      return Math.floor((deadlineMs - Date.now()) / 60000);
    }
  }

  return 0;
}

/**
 * Converts a backend TicketOrderItemSummary into an OrderItem.
 * Preserves the backend item UUID in the id field.
 */
export function adaptOrderItem(item: TicketOrderItemSummary): OrderItem {
  return {
    id: item.id,
    sku: item.sku,
    title: item.title,
    variant: item.variant ?? undefined,
    quantity: item.quantity,
    unitPriceMinor: item.unit_price_minor,
    imageUrl: item.image_url ?? undefined,
    returnEligible: item.return_eligible,
  };
}

/**
 * Converts a backend TicketOrderSummary into a CustomerOrderSummary.
 * Returns undefined if order is null or undefined.
 * Does not fabricate shipping address data since the backend does not provide address fields.
 */
export function adaptOrderSummary(
  order: TicketOrderSummary | null | undefined
): CustomerOrderSummary | undefined {
  if (!order) return undefined;

  return {
    orderId: order.id,
    orderNumber: order.order_number,
    orderDate: order.order_date,
    deliveredDate: order.delivered_date ?? undefined,
    currency: order.currency?.trim() || '',
    totalMinor: order.total_minor,
    status: normalizeOrderFulfillmentStatus(order.status),
    trackingNumber: order.tracking_number?.trim() || 'Unassigned',
    carrier: normalizeShippingCarrier(order.carrier),
    shippingAddress: undefined,
    items: Array.isArray(order.items) ? order.items.map(adaptOrderItem) : [],
  };
}

/**
 * Converts a backend TicketCustomerSummary into a CustomerProfile.
 * Gracefully provides fallback defaults if customer is null.
 * Does not substitute ticket creation time or current time for customer membership time.
 */
export function adaptCustomerProfile(
  customer: TicketCustomerSummary | null | undefined
): CustomerProfile {
  if (!customer) {
    return {
      id: '',
      name: 'Unknown Customer',
      email: '',
      avatar: 'UC',
      tier: 'Unknown',
      lifetimeOrders: 0,
      lifetimeSpendMinor: 0,
      currency: '',
      memberSince: undefined,
      phone: undefined,
      notes: undefined,
    };
  }

  const avatar = getUserInitials(customer.full_name, customer.email);

  return {
    id: customer.id,
    name: customer.full_name,
    email: customer.email,
    avatar,
    tier: normalizeCustomerTier(customer.tier),
    lifetimeOrders: customer.lifetime_orders,
    lifetimeSpendMinor: customer.lifetime_spend_minor,
    currency: customer.currency?.trim() || '',
    memberSince: undefined,
    phone: customer.phone ?? undefined,
    notes: undefined,
  };
}

/**
 * Converts a single backend TicketMessageResponse into a frontend TicketMessage.
 */
export function adaptTicketMessageResponse(
  message: TicketMessageResponse
): TicketMessage {
  return {
    id: message.id,
    ticketId: message.ticket_id,
    authorType: message.author_type,
    authorName: message.author_name,
    authorAvatar: message.author_avatar ?? undefined,
    visibility: message.visibility,
    content: message.content,
    timestamp: message.created_at,
    attachments: [],
  };
}

/**
 * Converts a backend TicketResponse (from list_tickets) into SupportTicketDetail.
 * Uses an empty messages collection since list responses do not include message threads.
 * Assigns aiInvestigation to null since automated AI evaluation has not yet run on live tickets.
 */
export function adaptTicketResponse(
  ticket: TicketResponse
): SupportTicketDetail {
  const customer = adaptCustomerProfile(ticket.customer);
  const order = adaptOrderSummary(ticket.order);
  const assignedAgent = ticket.assigned_agent?.full_name ?? undefined;

  return {
    id: ticket.id,
    displayId: ticket.display_id,
    subject: ticket.subject,
    status: ticket.status,
    priority: ticket.priority,
    category: ticket.category,
    channel: ticket.channel,
    customer,
    order,
    assignedAgent,
    createdAt: ticket.created_at,
    updatedAt: ticket.updated_at,
    slaDeadline: ticket.sla_deadline,
    slaRemainingMinutes: computeSlaRemainingMinutes(
      ticket.sla_remaining_minutes,
      ticket.sla_deadline
    ),
    messages: [],
    aiInvestigation: null,
  };
}

/**
 * Converts a backend TicketDetailResponse (from get_ticket) into SupportTicketDetail,
 * including full conversation message thread.
 * Assigns aiInvestigation to null since automated AI evaluation has not yet run on live tickets.
 */
export function adaptTicketDetailResponse(
  ticket: TicketDetailResponse
): SupportTicketDetail {
  const customer = adaptCustomerProfile(ticket.customer);
  const order = adaptOrderSummary(ticket.order);
  const assignedAgent = ticket.assigned_agent?.full_name ?? undefined;
  const messages = Array.isArray(ticket.messages)
    ? ticket.messages.map(adaptTicketMessageResponse)
    : [];

  return {
    id: ticket.id,
    displayId: ticket.display_id,
    subject: ticket.subject,
    status: ticket.status,
    priority: ticket.priority,
    category: ticket.category,
    channel: ticket.channel,
    customer,
    order,
    assignedAgent,
    createdAt: ticket.created_at,
    updatedAt: ticket.updated_at,
    slaDeadline: ticket.sla_deadline,
    slaRemainingMinutes: computeSlaRemainingMinutes(
      ticket.sla_remaining_minutes,
      ticket.sla_deadline
    ),
    messages,
    aiInvestigation: null,
  };
}
