/**
 * SupportFlow AI — Phase 4 M7: Synthetic E-Commerce Demo Helpers
 *
 * Deterministic utility functions for currency formatting, SLA calculations,
 * status/priority badge mapping, and scenario lookups.
 *
 * Monetary formatting strictly avoids floating-point precision issues by
 * operating on integer minor units (cents).
 */

import {
  SupportTicketDetail,
  TicketSummary,
  TicketStatus,
  TicketPriority,
  TicketCategory,
  CommunicationChannel,
  CustomerProfile,
  CustomerOrderSummary,
  DemoFixtureMetadata,
} from './types';
import {
  DEMO_TICKETS,
  DEMO_CUSTOMERS,
  DEMO_ORDERS,
  DEMO_METADATA,
} from './ecommerce-fixtures';

// ============================================================================
// Currency & Monetary Formatting
// ============================================================================

/**
 * Formats integer minor units (e.g. cents) into localized currency strings.
 * Never performs floating point operations that could introduce drift.
 *
 * @param amountMinor - Value in minor currency units (e.g. 14800 = $148.00)
 * @param currency - ISO 4217 currency code (defaults to 'USD')
 */
export function formatCurrency(
  amountMinor: number,
  currency = 'USD'
): string {
  const isNegative = amountMinor < 0;
  const absMinor = Math.abs(Math.round(amountMinor));
  const major = Math.floor(absMinor / 100);
  const minor = absMinor % 100;
  const formattedMinor = minor < 10 ? `0${minor}` : `${minor}`;

  const formattedMajor = major.toLocaleString('en-US');
  const symbol = currency === 'USD' ? '$' : `${currency} `;
  const sign = isNegative ? '-' : '';

  return `${sign}${symbol}${formattedMajor}.${formattedMinor}`;
}

// ============================================================================
// SLA & Time Presentation
// ============================================================================

export interface SlaStatusResult {
  label: string;
  isBreached: boolean;
  isWarning: boolean;
  tone: 'destructive' | 'warning' | 'neutral' | 'info';
}

/**
 * Deterministically computes SLA presentation based on remaining minutes.
 */
export function formatSlaRemaining(remainingMinutes: number): SlaStatusResult {
  if (remainingMinutes <= 0) {
    const overdueMinutes = Math.abs(remainingMinutes);
    return {
      label: overdueMinutes > 0 ? `Breached by ${overdueMinutes}m` : 'SLA Breached',
      isBreached: true,
      isWarning: true,
      tone: 'destructive',
    };
  }

  if (remainingMinutes < 60) {
    return {
      label: `${remainingMinutes}m remaining`,
      isBreached: false,
      isWarning: true,
      tone: 'warning',
    };
  }

  const hours = Math.floor(remainingMinutes / 60);
  const mins = remainingMinutes % 60;
  return {
    label: mins > 0 ? `${hours}h ${mins}m remaining` : `${hours}h remaining`,
    isBreached: false,
    isWarning: false,
    tone: 'neutral',
  };
}

// ============================================================================
// Status, Priority & Category Mappings
// ============================================================================

export type SemanticTone =
  | 'success'
  | 'warning'
  | 'destructive'
  | 'info'
  | 'neutral'
  | 'primary'
  | 'ai';

export function getTicketStatusBadge(status: TicketStatus): {
  label: string;
  tone: SemanticTone;
} {
  switch (status) {
    case 'open':
      return { label: 'Open', tone: 'info' };
    case 'pending':
      return { label: 'Pending', tone: 'warning' };
    case 'resolved':
      return { label: 'Resolved', tone: 'success' };
    case 'closed':
      return { label: 'Closed', tone: 'neutral' };
    default:
      return { label: status, tone: 'neutral' };
  }
}

export function getTicketPriorityBadge(priority: TicketPriority): {
  label: string;
  tone: SemanticTone;
} {
  switch (priority) {
    case 'urgent':
      return { label: 'Urgent', tone: 'destructive' };
    case 'high':
      return { label: 'High', tone: 'warning' };
    case 'normal':
      return { label: 'Normal', tone: 'neutral' };
    case 'low':
      return { label: 'Low', tone: 'neutral' };
    default:
      return { label: priority, tone: 'neutral' };
  }
}

export function getTicketCategoryLabel(category: TicketCategory): string {
  switch (category) {
    case 'damaged_item':
      return 'Damaged Item';
    case 'delivery_delay':
      return 'Delivery Delay';
    case 'return_refund':
      return 'Return & Refund';
    case 'order_cancellation':
      return 'Cancellation';
    case 'product_inquiry':
      return 'Product Inquiry';
    case 'billing_issue':
      return 'Billing Issue';
    case 'warranty_claim':
      return 'Warranty Claim';
    default:
      return category;
  }
}

export function getChannelLabel(channel: CommunicationChannel): string {
  switch (channel) {
    case 'email':
      return 'Email';
    case 'chat':
      return 'Live Chat';
    case 'web':
      return 'Web Form';
    case 'phone':
      return 'Phone';
    default:
      return channel;
  }
}

// ============================================================================
// Summary Transformation & Lookups
// ============================================================================

/**
 * Transforms a full detail ticket into a lightweight summary for inbox lists and queues.
 */
export function toTicketSummary(ticket: SupportTicketDetail): TicketSummary {
  const lastMessage =
    ticket.messages.length > 0
      ? ticket.messages[ticket.messages.length - 1]
      : null;

  return {
    id: ticket.id,
    displayId: ticket.displayId,
    subject: ticket.subject,
    status: ticket.status,
    priority: ticket.priority,
    category: ticket.category,
    channel: ticket.channel,
    customerName: ticket.customer.name,
    customerAvatar: ticket.customer.avatar,
    customerEmail: ticket.customer.email,
    orderNumber: ticket.order?.orderNumber,
    createdAt: ticket.createdAt,
    slaRemainingMinutes: ticket.slaRemainingMinutes,
    lastMessageSnippet: lastMessage
      ? lastMessage.content.slice(0, 100)
      : 'No messages',
    unreadCount: ticket.status === 'open' ? 1 : 0,
    hasProposedAction: !!ticket.aiInvestigation.proposedAction,
    requiresApproval:
      ticket.aiInvestigation.proposedAction.requiresSupervisorApproval,
  };
}

/**
 * Retrieves all synthetic tickets.
 */
export function getAllTickets(): SupportTicketDetail[] {
  return DEMO_TICKETS;
}

/**
 * Retrieves lightweight summaries for all synthetic tickets.
 */
export function getAllTicketSummaries(): TicketSummary[] {
  return DEMO_TICKETS.map(toTicketSummary);
}

/**
 * Looks up a synthetic ticket by its internal id ('tkt_1042') or displayId ('TKT-1042').
 */
export function getTicketById(
  idOrDisplayId: string
): SupportTicketDetail | undefined {
  const normalized = idOrDisplayId.trim().toUpperCase();
  return DEMO_TICKETS.find(
    (t) =>
      t.id.toUpperCase() === normalized ||
      t.displayId.toUpperCase() === normalized
  );
}

/**
 * Looks up a customer profile by customer ID.
 */
export function getCustomerById(id: string): CustomerProfile | undefined {
  return DEMO_CUSTOMERS[id];
}

/**
 * Looks up an order summary by order number (e.g. 'ORD-89211') or ID.
 */
export function getOrderById(
  orderNumberOrId: string
): CustomerOrderSummary | undefined {
  const normalized = orderNumberOrId.trim().toUpperCase();
  if (DEMO_ORDERS[normalized]) {
    return DEMO_ORDERS[normalized];
  }
  return Object.values(DEMO_ORDERS).find(
    (o) =>
      o.orderId.toUpperCase() === normalized ||
      o.orderNumber.toUpperCase() === normalized
  );
}

// ============================================================================
// Filtering Helpers
// ============================================================================

export interface TicketFilterOptions {
  status?: TicketStatus | 'all';
  priority?: TicketPriority | 'all';
  category?: TicketCategory | 'all';
  search?: string;
  channel?: CommunicationChannel | 'all';
  requiresApprovalOnly?: boolean;
}

/**
 * Filters tickets deterministically against filter criteria.
 */
export function filterTickets(
  options: TicketFilterOptions = {}
): TicketSummary[] {
  const {
    status = 'all',
    priority = 'all',
    category = 'all',
    channel = 'all',
    search = '',
    requiresApprovalOnly = false,
  } = options;

  const normalizedSearch = search.trim().toLowerCase();

  return getAllTicketSummaries().filter((t) => {
    if (status !== 'all' && t.status !== status) {
      return false;
    }
    if (priority !== 'all' && t.priority !== priority) {
      return false;
    }
    if (category !== 'all' && t.category !== category) {
      return false;
    }
    if (channel !== 'all' && t.channel !== channel) {
      return false;
    }
    if (requiresApprovalOnly && !t.requiresApproval) {
      return false;
    }
    if (normalizedSearch) {
      const matchSubject = t.subject.toLowerCase().includes(normalizedSearch);
      const matchCustomer = t.customerName.toLowerCase().includes(normalizedSearch);
      const matchDisplayId = t.displayId.toLowerCase().includes(normalizedSearch);
      const matchOrder = t.orderNumber?.toLowerCase().includes(normalizedSearch);
      if (!matchSubject && !matchCustomer && !matchDisplayId && !matchOrder) {
        return false;
      }
    }
    return true;
  });
}

/**
 * Returns metadata describing the synthetic fixture environment.
 */
export function getDemoMetadata(): DemoFixtureMetadata {
  return DEMO_METADATA;
}
