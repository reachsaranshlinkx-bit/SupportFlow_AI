/**
 * SupportFlow AI Ticket Management API Client Functions.
 *
 * Provides typed interaction methods for native FastAPI ticket endpoints:
 * - GET   /api/v1/workspaces/{workspace_id}/tickets
 * - GET   /api/v1/workspaces/{workspace_id}/tickets/{ticket_id}
 * - GET   /api/v1/workspaces/{workspace_id}/tickets/{ticket_id}/messages
 * - POST  /api/v1/workspaces/{workspace_id}/tickets
 * - PATCH /api/v1/workspaces/{workspace_id}/tickets/{ticket_id}
 * - POST  /api/v1/workspaces/{workspace_id}/tickets/{ticket_id}/messages
 *
 * Reuses centralized apiClient for authentication, credentials, CSRF, and token refresh.
 */

import { apiClient } from './client';
import type {
  TicketCreateRequest,
  TicketDetailResponse,
  TicketListParams,
  TicketListResponse,
  TicketMessageCreateRequest,
  TicketMessageListParams,
  TicketMessageListResponse,
  TicketMessageResponse,
  TicketResponse,
  TicketUpdateRequest,
} from '../types/tickets';

/**
 * Retrieve a paginated list of support tickets for a workspace.
 *
 * Path: GET /api/v1/workspaces/{workspace_id}/tickets
 * Permission: TICKET_READ
 */
export async function listTickets(
  workspaceId: string,
  params?: TicketListParams
): Promise<TicketListResponse> {
  const query = new URLSearchParams();

  if (params) {
    if (params.status) query.set('status', params.status);
    if (params.priority) query.set('priority', params.priority);
    if (params.category) query.set('category', params.category);
    if (params.channel) query.set('channel', params.channel);
    if (params.customer_id) query.set('customer_id', params.customer_id);
    if (params.assigned_agent_id) query.set('assigned_agent_id', params.assigned_agent_id);
    if (params.search) query.set('search', params.search);
    if (typeof params.limit === 'number') query.set('limit', String(params.limit));
    if (typeof params.offset === 'number') query.set('offset', String(params.offset));
  }

  const queryString = query.toString();
  const endpoint = `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/tickets${
    queryString ? `?${queryString}` : ''
  }`;

  return await apiClient<TicketListResponse>(endpoint, {
    method: 'GET',
    signal: params?.signal,
  });
}

/**
 * Retrieve ticket detail by UUID, including its conversation message thread.
 *
 * Path: GET /api/v1/workspaces/{workspace_id}/tickets/{ticket_id}
 * Permission: TICKET_READ
 */
export async function getTicket(
  workspaceId: string,
  ticketId: string
): Promise<TicketDetailResponse> {
  const endpoint = `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/tickets/${encodeURIComponent(ticketId)}`;

  return await apiClient<TicketDetailResponse>(endpoint, {
    method: 'GET',
  });
}

/**
 * Retrieve chronological conversation messages for a ticket.
 *
 * Path: GET /api/v1/workspaces/{workspace_id}/tickets/{ticket_id}/messages
 * Permission: TICKET_READ
 */
export async function getTicketMessages(
  workspaceId: string,
  ticketId: string,
  params?: TicketMessageListParams
): Promise<TicketMessageListResponse> {
  const query = new URLSearchParams();

  if (params) {
    if (typeof params.limit === 'number') query.set('limit', String(params.limit));
    if (typeof params.offset === 'number') query.set('offset', String(params.offset));
  }

  const queryString = query.toString();
  const endpoint = `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/tickets/${encodeURIComponent(ticketId)}/messages${
    queryString ? `?${queryString}` : ''
  }`;

  return await apiClient<TicketMessageListResponse>(endpoint, {
    method: 'GET',
    signal: params?.signal,
  });
}

/**
 * Create and persist a new customer inquiry in the workspace queue.
 *
 * Path: POST /api/v1/workspaces/{workspace_id}/tickets
 * Permission: TICKET_CREATE
 */
export async function createTicket(
  workspaceId: string,
  payload: TicketCreateRequest
): Promise<TicketResponse> {
  const endpoint = `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/tickets`;

  return await apiClient<TicketResponse>(endpoint, {
    method: 'POST',
    body: payload,
  });
}

/**
 * Apply partial updates to an active support ticket.
 *
 * Path: PATCH /api/v1/workspaces/{workspace_id}/tickets/{ticket_id}
 * Permission: TICKET_UPDATE
 */
export async function updateTicket(
  workspaceId: string,
  ticketId: string,
  payload: TicketUpdateRequest
): Promise<TicketResponse> {
  const endpoint = `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/tickets/${encodeURIComponent(ticketId)}`;

  return await apiClient<TicketResponse>(endpoint, {
    method: 'PATCH',
    body: payload,
  });
}

/**
 * Append a response or internal note to a ticket conversation thread.
 *
 * Path: POST /api/v1/workspaces/{workspace_id}/tickets/{ticket_id}/messages
 * Permission: TICKET_UPDATE
 */
export async function createTicketMessage(
  workspaceId: string,
  ticketId: string,
  payload: TicketMessageCreateRequest
): Promise<TicketMessageResponse> {
  const endpoint = `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/tickets/${encodeURIComponent(ticketId)}/messages`;

  return await apiClient<TicketMessageResponse>(endpoint, {
    method: 'POST',
    body: payload,
  });
}
