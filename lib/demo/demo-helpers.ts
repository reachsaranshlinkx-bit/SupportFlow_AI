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
  PolicyDocument,
} from './types';
import {
  DEMO_TICKETS,
  DEMO_CUSTOMERS,
  DEMO_ORDERS,
  DEMO_METADATA,
} from './ecommerce-fixtures';
import { DEMO_POLICY_DOCUMENTS } from './knowledge-fixtures';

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
  const symbol = currency === 'USD' ? '$' : currency ? `${currency} ` : '';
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
    hasProposedAction: !!ticket.aiInvestigation?.proposedAction,
    requiresApproval:
      ticket.aiInvestigation?.proposedAction.requiresSupervisorApproval ?? false,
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

// ============================================================================
// Dashboard Analytics & Metrics Extraction
// ============================================================================

export interface DashboardDistributionItem<T> {
  key: T;
  label: string;
  count: number;
  percentage: number;
  color: string;
}

export interface DashboardMetrics {
  totalTickets: number;
  openTickets: number;
  pendingTickets: number;
  resolvedTickets: number;
  urgentTickets: number;
  highPriorityTickets: number;
  urgentOrHighTickets: number;
  requiresApprovalTickets: number;
  atRiskSlaTickets: number;
  uniqueOrderCount: number;
  totalOrderValueMinor: number;
  statusDistribution: DashboardDistributionItem<TicketStatus>[];
  categoryDistribution: DashboardDistributionItem<TicketCategory>[];
  channelDistribution: DashboardDistributionItem<CommunicationChannel>[];
  priorityDistribution: DashboardDistributionItem<TicketPriority>[];
  atRiskTickets: SupportTicketDetail[];
  approvalPendingTickets: SupportTicketDetail[];
}

/**
 * Deterministically computes operational dashboard metrics strictly derived
 * from the synthetic e-commerce ticket fixtures.
 */
export function getDashboardMetrics(): DashboardMetrics {
  const tickets = DEMO_TICKETS;
  const total = tickets.length;

  const openTickets = tickets.filter((t) => t.status === 'open').length;
  const pendingTickets = tickets.filter((t) => t.status === 'pending').length;
  const resolvedTickets = tickets.filter((t) => t.status === 'resolved').length;

  const urgentTickets = tickets.filter((t) => t.priority === 'urgent').length;
  const highPriorityTickets = tickets.filter((t) => t.priority === 'high').length;
  const urgentOrHighTickets = urgentTickets + highPriorityTickets;

  const approvalPendingTickets = tickets.filter(
    (t) => t.aiInvestigation?.proposedAction.requiresSupervisorApproval ?? false
  );
  const requiresApprovalTickets = approvalPendingTickets.length;

  const atRiskTickets = tickets.filter((t) => t.slaRemainingMinutes <= 60);
  const atRiskSlaTickets = atRiskTickets.length;

  // Deduplicate orders by unique orderNumber to ensure each unique order is counted exactly once
  const uniqueOrders = new Map<string, CustomerOrderSummary>();
  tickets.forEach((t) => {
    if (t.order && t.order.orderNumber) {
      uniqueOrders.set(t.order.orderNumber, t.order);
    }
  });

  const uniqueOrderCount = uniqueOrders.size;
  const totalOrderValueMinor = Array.from(uniqueOrders.values()).reduce(
    (acc, order) => acc + order.totalMinor,
    0
  );

  // Status distribution
  const statusMap: Record<TicketStatus, { count: number; color: string; label: string }> = {
    open: { count: openTickets, color: '#3b82f6', label: 'Open' },
    pending: { count: pendingTickets, color: '#f59e0b', label: 'Pending' },
    resolved: { count: resolvedTickets, color: '#10b981', label: 'Resolved' },
    closed: { count: 0, color: '#6b7280', label: 'Closed' },
  };

  const statusDistribution: DashboardDistributionItem<TicketStatus>[] = (
    Object.keys(statusMap) as TicketStatus[]
  )
    .filter((s) => statusMap[s].count > 0)
    .map((s) => ({
      key: s,
      label: statusMap[s].label,
      count: statusMap[s].count,
      percentage: total > 0 ? Math.round((statusMap[s].count / total) * 100) : 0,
      color: statusMap[s].color,
    }));

  // Category distribution
  const categoryCounts: Partial<Record<TicketCategory, number>> = {};
  tickets.forEach((t) => {
    categoryCounts[t.category] = (categoryCounts[t.category] || 0) + 1;
  });

  const categoryColors: Record<TicketCategory, string> = {
    damaged_item: '#ef4444',
    delivery_delay: '#f59e0b',
    return_refund: '#3b82f6',
    billing_issue: '#ec4899',
    order_cancellation: '#8b5cf6',
    warranty_claim: '#06b6d4',
    product_inquiry: '#10b981',
  };

  const categoryDistribution: DashboardDistributionItem<TicketCategory>[] = (
    Object.keys(categoryCounts) as TicketCategory[]
  ).map((cat) => ({
    key: cat,
    label: getTicketCategoryLabel(cat),
    count: categoryCounts[cat] || 0,
    percentage: total > 0 ? Math.round(((categoryCounts[cat] || 0) / total) * 100) : 0,
    color: categoryColors[cat] || '#64748b',
  }));

  // Channel distribution
  const channelCounts: Partial<Record<CommunicationChannel, number>> = {};
  tickets.forEach((t) => {
    channelCounts[t.channel] = (channelCounts[t.channel] || 0) + 1;
  });

  const channelColors: Record<CommunicationChannel, string> = {
    email: '#3b82f6',
    chat: '#10b981',
    web: '#8b5cf6',
    phone: '#f59e0b',
  };

  const channelDistribution: DashboardDistributionItem<CommunicationChannel>[] = (
    Object.keys(channelCounts) as CommunicationChannel[]
  ).map((ch) => ({
    key: ch,
    label: getChannelLabel(ch),
    count: channelCounts[ch] || 0,
    percentage: total > 0 ? Math.round(((channelCounts[ch] || 0) / total) * 100) : 0,
    color: channelColors[ch] || '#64748b',
  }));

  // Priority distribution
  const priorityCounts: Record<TicketPriority, number> = {
    urgent: urgentTickets,
    high: highPriorityTickets,
    normal: tickets.filter((t) => t.priority === 'normal').length,
    low: tickets.filter((t) => t.priority === 'low').length,
  };

  const priorityColors: Record<TicketPriority, string> = {
    urgent: '#ef4444',
    high: '#f97316',
    normal: '#3b82f6',
    low: '#64748b',
  };

  const priorityDistribution: DashboardDistributionItem<TicketPriority>[] = (
    Object.keys(priorityCounts) as TicketPriority[]
  )
    .filter((p) => priorityCounts[p] > 0)
    .map((p) => ({
      key: p,
      label: p.charAt(0).toUpperCase() + p.slice(1),
      count: priorityCounts[p],
      percentage: total > 0 ? Math.round((priorityCounts[p] / total) * 100) : 0,
      color: priorityColors[p],
    }));

  return {
    totalTickets: total,
    openTickets,
    pendingTickets,
    resolvedTickets,
    urgentTickets,
    highPriorityTickets,
    urgentOrHighTickets,
    requiresApprovalTickets,
    atRiskSlaTickets,
    uniqueOrderCount,
    totalOrderValueMinor,
    statusDistribution,
    categoryDistribution,
    channelDistribution,
    priorityDistribution,
    atRiskTickets,
    approvalPendingTickets,
  };
}

// ============================================================================
// Knowledge Base & Policy Helpers
// ============================================================================

/**
 * Returns all synthetic policy documents.
 */
export function getAllPolicyDocuments(): PolicyDocument[] {
  return DEMO_POLICY_DOCUMENTS;
}

/**
 * Retrieves a policy document by ID (e.g. 'KB-POL-03') or slug (e.g. 'damaged-goods').
 */
export function getPolicyDocumentById(idOrSlug: string): PolicyDocument | undefined {
  const normalized = idOrSlug.trim().toLowerCase();
  return DEMO_POLICY_DOCUMENTS.find(
    (doc) => doc.id.toLowerCase() === normalized || doc.slug.toLowerCase() === normalized
  );
}

/**
 * Retrieves all tickets that cite a specific policy document ID or slug.
 */
export function getTicketsCitingPolicy(policyId: string): SupportTicketDetail[] {
  const normalized = policyId.trim().toLowerCase();
  return DEMO_TICKETS.filter((ticket) =>
    ticket.aiInvestigation?.citations.some(
      (cite) => cite.articleId.toLowerCase() === normalized
    ) ?? false
  );
}

/**
 * Filters policy documents by text search query, category, and status.
 */
export function filterPolicyDocuments(
  query = '',
  category = 'all',
  status = 'all'
): PolicyDocument[] {
  const cleanQuery = query.trim().toLowerCase();
  const cleanCategory = category.trim().toLowerCase();
  const cleanStatus = status.trim().toLowerCase();

  return DEMO_POLICY_DOCUMENTS.filter((doc) => {
    // Category match
    if (cleanCategory !== 'all' && doc.category.toLowerCase() !== cleanCategory) {
      return false;
    }

    // Status match
    if (cleanStatus !== 'all' && doc.status.toLowerCase() !== cleanStatus) {
      return false;
    }

    // Text search query across ID, title, summary, author, tags, and section content
    if (cleanQuery) {
      const matchId = doc.id.toLowerCase().includes(cleanQuery);
      const matchTitle = doc.title.toLowerCase().includes(cleanQuery);
      const matchSummary = doc.summary.toLowerCase().includes(cleanQuery);
      const matchAuthor = doc.author.toLowerCase().includes(cleanQuery);
      const matchTag = doc.tags.some((tag) => tag.toLowerCase().includes(cleanQuery));
      const matchSection = doc.sections.some(
        (sec) =>
          sec.title.toLowerCase().includes(cleanQuery) ||
          sec.content.toLowerCase().includes(cleanQuery)
      );

      if (!matchId && !matchTitle && !matchSummary && !matchAuthor && !matchTag && !matchSection) {
        return false;
      }
    }

    return true;
  });
}

export interface KnowledgeBaseMetrics {
  totalArticles: number;
  publishedCount: number;
  underReviewCount: number;
  totalCategories: number;
  totalActiveCitations: number;
  citedArticleCount: number;
}

/**
 * Deterministically computes aggregate Knowledge Base statistics for the demo workspace.
 */
export function getKnowledgeBaseMetrics(): KnowledgeBaseMetrics {
  const totalArticles = DEMO_POLICY_DOCUMENTS.length;
  const publishedCount = DEMO_POLICY_DOCUMENTS.filter((d) => d.status === 'published').length;
  const underReviewCount = DEMO_POLICY_DOCUMENTS.filter((d) => d.status === 'under_review').length;
  const categories = new Set(DEMO_POLICY_DOCUMENTS.map((d) => d.category));

  // Count total citations across all tickets
  let totalActiveCitations = 0;
  const citedArticleIds = new Set<string>();

  for (const ticket of DEMO_TICKETS) {
    if (ticket.aiInvestigation) {
      for (const cite of ticket.aiInvestigation.citations) {
        totalActiveCitations++;
        citedArticleIds.add(cite.articleId.toLowerCase());
      }
    }
  }

  return {
    totalArticles,
    publishedCount,
    underReviewCount,
    totalCategories: categories.size,
    totalActiveCitations,
    citedArticleCount: citedArticleIds.size,
  };
}
