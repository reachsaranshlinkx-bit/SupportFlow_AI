/**
 * SupportFlow AI Ticket Domain API Types.
 *
 * Strict TypeScript representations mirroring FastAPI backend models and schemas:
 * - backend/app/models/ticket.py
 * - backend/app/schemas/ticket.py
 *
 * Rules:
 * - Uses exact snake_case property names matching the backend contract.
 * - Strict nullable (null) and optional (?) semantics.
 * - Independent of demo/mock fixture types.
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

export type MessageAuthorType = 'customer' | 'agent' | 'system';

export type MessageVisibility = 'public' | 'internal';

export interface TicketCustomerSummary {
  id: string;
  full_name: string;
  email: string;
  tier: string;
  lifetime_orders: number;
  lifetime_spend_minor: number;
  currency: string;
  phone: string | null;
}

export interface TicketOrderItemSummary {
  id: string;
  sku: string;
  title: string;
  variant: string | null;
  quantity: number;
  unit_price_minor: number;
  return_eligible: boolean;
  image_url: string | null;
}

export interface TicketOrderSummary {
  id: string;
  order_number: string;
  status: string;
  order_date: string;
  delivered_date: string | null;
  currency: string;
  total_minor: number;
  tracking_number: string | null;
  carrier: string | null;
  items: TicketOrderItemSummary[];
}

export interface TicketAgentSummary {
  id: string;
  email: string;
  full_name: string;
}

export interface TicketResponse {
  id: string;
  display_id: string;
  customer_id: string;
  order_id: string | null;
  assigned_agent_id: string | null;
  subject: string;
  status: TicketStatus;
  priority: TicketPriority;
  category: TicketCategory;
  channel: CommunicationChannel;
  sla_deadline: string;
  sla_remaining_minutes: number;
  created_at: string;
  updated_at: string;
  customer: TicketCustomerSummary | null;
  order: TicketOrderSummary | null;
  assigned_agent: TicketAgentSummary | null;
}

export interface TicketMessageResponse {
  id: string;
  ticket_id: string;
  author_type: MessageAuthorType;
  author_name: string;
  author_avatar: string | null;
  visibility: MessageVisibility;
  content: string;
  created_at: string;
}

export interface TicketDetailResponse extends TicketResponse {
  messages: TicketMessageResponse[];
}

export interface TicketListResponse {
  items: TicketResponse[];
  total: number;
  limit: number;
  offset: number;
}

export interface TicketMessageListResponse {
  items: TicketMessageResponse[];
  total: number;
  limit: number;
  offset: number;
}

export interface TicketCreateRequest {
  customer_id: string;
  order_id?: string | null;
  subject: string;
  priority?: TicketPriority;
  category: TicketCategory;
  channel?: CommunicationChannel;
  sla_deadline: string;
}

export interface TicketUpdateRequest {
  subject?: string;
  status?: TicketStatus;
  priority?: TicketPriority;
  category?: TicketCategory;
  channel?: CommunicationChannel;
  order_id?: string | null;
  assigned_agent_id?: string | null;
  sla_deadline?: string;
}

export interface TicketMessageCreateRequest {
  content: string;
  visibility?: MessageVisibility;
}

export interface TicketListParams {
  status?: TicketStatus;
  priority?: TicketPriority;
  category?: TicketCategory;
  channel?: CommunicationChannel;
  customer_id?: string;
  assigned_agent_id?: string;
  search?: string;
  limit?: number;
  offset?: number;
  signal?: AbortSignal;
}

export interface TicketMessageListParams {
  limit?: number;
  offset?: number;
  signal?: AbortSignal;
}
