/**
 * SupportFlow AI — Phase 4 M7: Synthetic E-Commerce Domain Types
 *
 * Strongly typed domain contracts representing customer support operations,
 * e-commerce orders, customer profiles, policy evidence, AI investigations,
 * and proposed actions.
 *
 * NOTE: These types represent frontend demo fixtures for Milestone 7 and are
 * clearly distinct from live backend persistence models.
 */

export type TicketStatus = 'open' | 'pending' | 'resolved' | 'closed';

export type TicketPriority = 'low' | 'normal' | 'high' | 'urgent';

export type TicketCategory =
  | 'damaged_item'
  | 'delivery_delay'
  | 'return_refund'
  | 'order_cancellation'
  | 'product_inquiry'
  | 'billing_issue'
  | 'warranty_claim';

export type CommunicationChannel = 'email' | 'chat' | 'web' | 'phone';

export type CustomerTier = 'Standard' | 'VIP' | 'Wholesale' | 'Unknown';

export type OrderFulfillmentStatus =
  | 'unfulfilled'
  | 'processing'
  | 'shipped'
  | 'delivered'
  | 'returned'
  | 'cancelled'
  | 'unknown';

export type ShippingCarrier = 'FedEx' | 'UPS' | 'USPS' | 'DHL' | 'Unknown';

export interface OrderItem {
  id?: string;
  sku: string;
  title: string;
  variant?: string;
  quantity: number;
  /** Unit price in integer minor units (e.g. 14800 = $148.00) */
  unitPriceMinor: number;
  imageUrl?: string;
  returnEligible: boolean;
}

export interface ShippingAddress {
  name: string;
  street: string;
  city: string;
  state: string;
  postalCode: string;
  country: string;
}

export interface CustomerOrderSummary {
  orderId: string;
  orderNumber: string;
  orderDate: string;
  deliveredDate?: string;
  currency: string;
  /** Total order value in integer minor units (e.g. 14800 = $148.00) */
  totalMinor: number;
  status: OrderFulfillmentStatus;
  trackingNumber: string;
  carrier: ShippingCarrier;
  shippingAddress?: ShippingAddress;
  items: OrderItem[];
}

export interface CustomerProfile {
  id: string;
  name: string;
  email: string;
  avatar: string;
  tier: CustomerTier;
  lifetimeOrders: number;
  /** Total lifetime spend in integer minor units (e.g. 142000 = $1,420.00) */
  lifetimeSpendMinor: number;
  currency: string;
  memberSince?: string;
  phone?: string;
  notes?: string;
}

export type MessageAuthorType = 'customer' | 'agent' | 'system';

export type MessageVisibility = 'public' | 'internal';

export interface MessageAttachment {
  id: string;
  name: string;
  sizeBytes: number;
  mimeType: string;
  previewUrl?: string;
}

export interface TicketMessage {
  id: string;
  ticketId: string;
  authorType: MessageAuthorType;
  authorName: string;
  authorAvatar?: string;
  visibility: MessageVisibility;
  content: string;
  timestamp: string;
  attachments?: MessageAttachment[];
}

export interface PolicyCitation {
  articleId: string;
  articleTitle: string;
  section: string;
  version: string;
  /** Relevance match score between 0.0 and 1.0 */
  relevanceScore: number;
  excerpt: string;
  citationUrl: string;
}

export type PolicyCategory =
  | 'damaged_goods'
  | 'shipping_delivery'
  | 'returns_refunds'
  | 'billing'
  | 'cancellation'
  | 'warranty'
  | 'vip_courtesy'
  | 'general';

export type PolicyDocumentStatus = 'published' | 'under_review' | 'archived';

export interface PolicyDocumentSection {
  sectionNumber: string;
  title: string;
  content: string;
}

export interface PolicyVersionRecord {
  version: string;
  effectiveDate: string;
  updatedDate: string;
  summary: string;
  author: string;
}

export interface PolicyDocument {
  id: string; // e.g. "KB-POL-03" (matches citation.articleId)
  slug: string;
  title: string;
  category: PolicyCategory;
  categoryLabel: string;
  version: string;
  status: PolicyDocumentStatus;
  effectiveDate: string;
  updatedDate: string;
  author: string;
  summary: string;
  tags: string[];
  sections: PolicyDocumentSection[];
  versionHistory: PolicyVersionRecord[];
  relatedTicketIds: string[];
  isDemo: true;
}

export type ToolExecutionStatus = 'success' | 'failed' | 'cached';

export interface ToolExecutionRecord {
  id: string;
  toolName: string;
  status: ToolExecutionStatus;
  durationMs: number;
  invokedAt: string;
  inputSummary: string;
  outputSummary: string;
}

export type ProposedActionType =
  | 'refund'
  | 'replacement'
  | 'cancel_order'
  | 'return_label';

export type ProposedActionStatus =
  | 'draft'
  | 'pending_approval'
  | 'approved'
  | 'rejected'
  | 'executed';

export interface EligibilityCheckResult {
  passed: boolean;
  ruleName: string;
  details: string;
  evaluatedAt: string;
}

export interface ProposedAction {
  id: string;
  ticketId: string;
  type: ProposedActionType;
  /** Financial action value in integer minor units if applicable */
  amountMinor?: number;
  currency?: string;
  status: ProposedActionStatus;
  rationale: string;
  requiresSupervisorApproval: boolean;
  eligibilityCheck: EligibilityCheckResult;
}

export type SentimentType = 'positive' | 'neutral' | 'frustrated' | 'angry';

export interface AiInvestigationSummary {
  intent: TicketCategory;
  /** Confidence score between 0.0 and 1.0 */
  confidenceScore: number;
  urgency: TicketPriority;
  sentiment: SentimentType;
  suggestedDraftReply: string;
  citations: PolicyCitation[];
  toolTraces: ToolExecutionRecord[];
  proposedAction: ProposedAction;
}

export interface SupportTicketDetail {
  id: string;
  displayId: string; // e.g. "TKT-1042"
  subject: string;
  status: TicketStatus;
  priority: TicketPriority;
  category: TicketCategory;
  channel: CommunicationChannel;
  customer: CustomerProfile;
  order?: CustomerOrderSummary;
  assignedAgent?: string;
  createdAt: string;
  updatedAt: string;
  slaDeadline: string;
  slaRemainingMinutes: number;
  messages: TicketMessage[];
  aiInvestigation: AiInvestigationSummary | null;
}

/** Lightweight summary for lists, tables, and queues */
export interface TicketSummary {
  id: string;
  displayId: string;
  subject: string;
  status: TicketStatus;
  priority: TicketPriority;
  category: TicketCategory;
  channel: CommunicationChannel;
  customerName: string;
  customerAvatar: string;
  customerEmail: string;
  orderNumber?: string;
  createdAt: string;
  slaRemainingMinutes: number;
  lastMessageSnippet: string;
  unreadCount: number;
  hasProposedAction: boolean;
  requiresApproval: boolean;
}

export interface DemoFixtureMetadata {
  isDemo: true;
  version: string;
  scenarioCount: number;
  generatedDate: string;
  disclaimer: string;
}
