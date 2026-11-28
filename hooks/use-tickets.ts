'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import {
  adaptTicketDetailResponse,
  adaptTicketMessageResponse,
  adaptTicketResponse,
} from '../lib/adapters/ticket-adapter';
import { ApiError } from '../lib/api/client';
import {
  createTicketMessage,
  getTicket,
  getTicketMessages,
  listTickets,
  updateTicket,
} from '../lib/api/tickets';
import { useAuth } from '../lib/auth/use-auth';
import type {
  SupportTicketDetail,
  TicketMessage,
  TicketPriority,
  TicketStatus,
} from '../lib/demo/types';
import type { TicketListParams } from '../lib/types/tickets';

export interface UseTicketsOptions {
  /** Optional initial ticket UUID to select on mount or workspace ready */
  initialTicketId?: string | null;
  /** Optional query filters and pagination parameters for listTickets */
  params?: TicketListParams;
  /** If true and no ticket is selected, automatically selects the first ticket in the queue */
  autoSelectFirst?: boolean;
}

export interface UseTicketsState {
  /** The list of tickets in the active workspace queue (adapted domain models) */
  tickets: SupportTicketDetail[];
  /** The UUID of the currently selected ticket, or null if none is selected */
  selectedTicketId: string | null;
  /** The full detail and conversation thread of the selected ticket, or null */
  selectedTicket: SupportTicketDetail | null;
  /** Whether the ticket queue list is currently being fetched */
  isLoading: boolean;
  /** Whether the selected ticket detail is currently being fetched */
  isLoadingDetail: boolean;
  /** Whether a ticket mutation (status or priority) is currently in-flight */
  isUpdating: boolean;
  /** Whether a reply message or internal note is currently being submitted */
  isSendingMessage: boolean;
  /** Error message describing the most recent operation failure, or null */
  error: string | null;
  /** HTTP status code for detail fetch errors (e.g., 403, 404) */
  detailErrorStatus: number | null;
  /** Re-fetches the ticket queue and the currently selected ticket detail */
  refetch: () => Promise<void>;
  /** Selects a ticket by its UUID and loads its full conversation thread */
  selectTicket: (ticketId: string | null) => Promise<void>;
  /** Optimistically updates the status of the selected ticket */
  updateStatus: (status: TicketStatus) => Promise<void>;
  /** Optimistically updates the priority of the selected ticket */
  updatePriority: (priority: TicketPriority) => Promise<void>;
  /** Submits a public customer reply or internal staff note to the selected ticket */
  sendReply: (content: string, visibility: 'public' | 'internal') => Promise<void>;

}

/**
 * Connects the authenticated workspace to the SupportFlow FastAPI ticket API.
 *
 * Scoped strictly to `activeWorkspace.workspace_id`.
 * Does NOT store or manage authentication tokens directly.
 * Converts backend DTOs to frontend domain types via pure data adapters.
 */
export function useTickets(options?: UseTicketsOptions): UseTicketsState {
  const { activeWorkspace, isAuthenticated, isLoading: isAuthLoading } = useAuth();
  const activeWorkspaceId =
    isAuthenticated && activeWorkspace?.workspace_id
      ? activeWorkspace.workspace_id
      : null;

  // Stably serialize options.params to allow reactive parameter changes without reference-equality loops
  const serializedParams = options?.params ? JSON.stringify(options.params) : '';

  const [tickets, setTickets] = useState<SupportTicketDetail[]>([]);
  const [selectedTicketId, setSelectedTicketId] = useState<string | null>(
    options?.initialTicketId ?? null
  );
  const [selectedTicket, setSelectedTicket] = useState<SupportTicketDetail | null>(null);

  const [isQueueLoading, setIsQueueLoading] = useState<boolean>(
    !isAuthLoading && !!activeWorkspaceId
  );
  const [isLoadingDetail, setIsLoadingDetail] = useState<boolean>(false);
  const [isUpdating, setIsUpdating] = useState<boolean>(false);
  const [isSendingMessage, setIsSendingMessage] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [detailErrorStatus, setDetailErrorStatus] = useState<number | null>(null);

  // Lifecycle & concurrency request counters
  const isMountedRef = useRef<boolean>(true);
  const queueRequestIdRef = useRef<number>(0);
  const detailRequestIdRef = useRef<number>(0);
  const isUpdatingRef = useRef<boolean>(false);
  const isSendingMessageRef = useRef<boolean>(false);

  // Synchronized state references for mutation closures and rollback
  const activeWorkspaceIdRef = useRef<string | null>(activeWorkspaceId);
  const ticketsRef = useRef<SupportTicketDetail[]>(tickets);
  const selectedTicketIdRef = useRef<string | null>(selectedTicketId);
  const selectedTicketRef = useRef<SupportTicketDetail | null>(selectedTicket);
  const optionsRef = useRef<UseTicketsOptions | undefined>(options);

  // Workspace transition tracking: immediately reset state upon workspace identity change
  const [prevWorkspaceId, setPrevWorkspaceId] = useState<string | null>(activeWorkspaceId);
  if (activeWorkspaceId !== prevWorkspaceId) {
    setPrevWorkspaceId(activeWorkspaceId);
    setTickets([]);
    setSelectedTicket(null);
    setSelectedTicketId(options?.initialTicketId ?? null);
    setError(null);
    setIsLoadingDetail(false);
    setIsQueueLoading(!isAuthLoading && !!activeWorkspaceId);
  }

  // Derived loading state avoids cascading setState calls in effects
  const isLoading = isAuthLoading
    ? true
    : !isAuthenticated || !activeWorkspaceId
      ? false
      : isQueueLoading;

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  // Invalidate any in-flight queue or detail requests when workspace changes
  useEffect(() => {
    queueRequestIdRef.current += 1;
    detailRequestIdRef.current += 1;
  }, [activeWorkspaceId]);

  useEffect(() => {
    activeWorkspaceIdRef.current = activeWorkspaceId;
    ticketsRef.current = tickets;
    selectedTicketIdRef.current = selectedTicketId;
    selectedTicketRef.current = selectedTicket;
    optionsRef.current = options;
  });

  /**
   * Fetches ticket detail by UUID for the given workspace.
   */
  // Helper to fetch all messages for a ticket with pagination, respecting request guards
  const fetchAllMessages = useCallback(
    async (
      wsId: string,
      ticketId: string,
      requestId: number
    ): Promise<TicketMessage[]> => {
      const limit = 100;
      let offset = 0;
      const seen = new Map<string, TicketMessage>(); // deduplicate by message id
      while (true) {
        const resp = await getTicketMessages(wsId, ticketId, { limit, offset });
        if (
          !isMountedRef.current ||
          requestId !== detailRequestIdRef.current ||
          wsId !== activeWorkspaceIdRef.current
        ) {
          return [];
        }
        if (!resp.items || resp.items.length === 0) {
          break;
        }
        for (const rawMsg of resp.items) {
          const id = rawMsg.id;
          if (!seen.has(id)) {
            seen.set(id, adaptTicketMessageResponse(rawMsg));
          }
        }
        const fetchedCount = offset + resp.items.length;
        if (resp.total != null && fetchedCount >= resp.total) {
          break;
        }
        if (resp.items.length < limit) {
          break;
        }
        offset += resp.items.length;
      }
      return Array.from(seen.values()).sort(
        (a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime()
      );
    },
    []
  );

  const fetchDetail = useCallback(
    async (
      wsId: string,
      ticketId: string,
      specificReqId?: number
    ): Promise<void> => {
      const requestId = specificReqId ?? ++detailRequestIdRef.current;
      setIsLoadingDetail(true);
      setError(null);
      setDetailErrorStatus(null);

      // Clear previous detail to prevent displaying stale ticket data
      setSelectedTicket(null);

      try {
        const detail = await getTicket(wsId, ticketId);
        // After fetching ticket detail, also fetch all its messages (paginated)
        const allMessages = await fetchAllMessages(wsId, ticketId, requestId);

        if (
          !isMountedRef.current ||
          requestId !== detailRequestIdRef.current ||
          wsId !== activeWorkspaceIdRef.current
        ) {
          return;
        }

        const adapted = adaptTicketDetailResponse(detail);
        adapted.messages = allMessages;
        setSelectedTicket(adapted);
        setIsLoadingDetail(false);
      } catch (err: unknown) {
        if (
          !isMountedRef.current ||
          requestId !== detailRequestIdRef.current ||
          wsId !== activeWorkspaceIdRef.current
        ) {
          return;
        }

        const message =
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : 'Failed to fetch ticket detail';

        setSelectedTicket(null);
        const status = err instanceof ApiError ? err.status : null;
        setDetailErrorStatus(status);
        setError(message);
        setIsLoadingDetail(false);
      }
    },
    [fetchAllMessages]
  );

  /**
   * Fetches the ticket queue for the active workspace.
   */
  const fetchQueue = useCallback(
    async (
      wsId: string,
      customParams?: TicketListParams,
      specificReqId?: number
    ): Promise<void> => {
      const requestId = specificReqId ?? ++queueRequestIdRef.current;
      setIsQueueLoading(true);
      setError(null);

      try {
        const queryParams = customParams ?? optionsRef.current?.params;
        const response = await listTickets(wsId, queryParams);

        if (
          !isMountedRef.current ||
          requestId !== queueRequestIdRef.current ||
          wsId !== activeWorkspaceIdRef.current
        ) {
          return;
        }

        const adaptedTickets = response.items.map(adaptTicketResponse);
        setTickets(adaptedTickets);
        setIsQueueLoading(false);

        // Auto-select first ticket if requested and no ticket is currently selected
        if (
          optionsRef.current?.autoSelectFirst &&
          adaptedTickets.length > 0 &&
          !selectedTicketIdRef.current
        ) {
          const firstId = adaptedTickets[0].id;
          setSelectedTicketId(firstId);
          void fetchDetail(wsId, firstId);
        }
      } catch (err: unknown) {
        if (
          !isMountedRef.current ||
          requestId !== queueRequestIdRef.current ||
          wsId !== activeWorkspaceIdRef.current
        ) {
          return;
        }

        const message =
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : 'Failed to fetch tickets';

        setTickets([]);
        setError(message);
        setIsQueueLoading(false);
      }
    },
    [fetchDetail]
  );
  /**
   * Selects a ticket by its UUID.
   * Invalidates any in-flight detail requests immediately.
   */
  const selectTicket = useCallback(
    async (ticketId: string | null): Promise<void> => {
      // Invalidate any currently pending detail request immediately
      const reqId = ++detailRequestIdRef.current;

      setSelectedTicketId(ticketId);
      setSelectedTicket(null);
      setError(null);
      setDetailErrorStatus(null);

      if (!ticketId || !activeWorkspaceIdRef.current) {
        setIsLoadingDetail(false);
        return;
      }

      await fetchDetail(activeWorkspaceIdRef.current, ticketId, reqId);
    },
    [fetchDetail]
  );

  /**
   * Optimistically updates ticket status.
   * Associates mutation strictly with originating workspace and target ticket UUID.
   */
  const updateStatus = useCallback(
    async (status: TicketStatus): Promise<void> => {
      const wsId = activeWorkspaceIdRef.current;
      const targetTicketId = selectedTicketIdRef.current;
      const currentTicket = selectedTicketRef.current;

      if (!wsId || !isAuthenticated) {
        const msg = 'Cannot update ticket: user is not authenticated or no active workspace';
        setError(msg);
        throw new Error(msg);
      }

      if (!targetTicketId) {
        const msg = 'Cannot update ticket: no ticket selected';
        setError(msg);
        throw new Error(msg);
      }

      if (isUpdatingRef.current) {
        const msg = 'Another update is currently in progress';
        setError(msg);
        throw new Error(msg);
      }

      isUpdatingRef.current = true;
      setIsUpdating(true);
      setError(null);

      // Snapshot target ticket previous values only (targeted rollback, never snapshotting whole queue)
      const targetTicketInQueue = ticketsRef.current.find((t) => t.id === targetTicketId);
      const previousStatus =
        targetTicketInQueue?.status ?? currentTicket?.status ?? 'open';
      const previousUpdatedAt =
        targetTicketInQueue?.updatedAt ?? currentTicket?.updatedAt;

      const nowIso = new Date().toISOString();

      // Targeted optimistic update for selectedTicket (only if matching target)
      setSelectedTicket((prev) =>
        prev && prev.id === targetTicketId
          ? { ...prev, status, updatedAt: nowIso }
          : prev
      );

      // Targeted optimistic update in tickets list
      setTickets((prev) =>
        prev.map((t) =>
          t.id === targetTicketId ? { ...t, status, updatedAt: nowIso } : t
        )
      );

      try {
        const updatedResponse = await updateTicket(wsId, targetTicketId, { status });

        // If component unmounted or workspace changed while request was in-flight, discard response
        if (!isMountedRef.current || activeWorkspaceIdRef.current !== wsId) return;

        const adaptedTicket = adaptTicketResponse(updatedResponse);

        // Reconcile selected ticket while preserving message thread and AI state
        setSelectedTicket((prev) => {
          if (!prev || prev.id !== targetTicketId) return prev;
          return {
            ...adaptedTicket,
            messages: prev.messages,
            aiInvestigation: prev.aiInvestigation,
          };
        });

        // Reconcile ticket in queue list
        setTickets((prev) =>
          prev.map((t) =>
            t.id === targetTicketId
              ? {
                ...adaptedTicket,
                messages: t.messages,
                aiInvestigation: t.aiInvestigation,
              }
              : t
          )
        );
      } catch (err: unknown) {
        // If workspace changed, do not apply rollback from old workspace to new workspace!
        if (!isMountedRef.current || activeWorkspaceIdRef.current !== wsId) return;

        // Targeted rollback: roll back ONLY the target ticket's status without overwriting the queue
        setTickets((prev) =>
          prev.map((t) =>
            t.id === targetTicketId
              ? {
                ...t,
                status: previousStatus,
                updatedAt: previousUpdatedAt ?? t.updatedAt,
              }
              : t
          )
        );

        setSelectedTicket((prev) => {
          if (!prev || prev.id !== targetTicketId) return prev;
          return {
            ...prev,
            status: previousStatus,
            updatedAt: previousUpdatedAt ?? prev.updatedAt,
          };
        });

        const message =
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : 'Failed to update ticket status';

        setError(message);
        throw err;
      } finally {
        isUpdatingRef.current = false;
        if (isMountedRef.current) {
          setIsUpdating(false);
        }
      }
    },
    [isAuthenticated]
  );

  /**
   * Optimistically updates ticket priority.
   * Associates mutation strictly with originating workspace and target ticket UUID.
   */
  const updatePriority = useCallback(
    async (priority: TicketPriority): Promise<void> => {
      const wsId = activeWorkspaceIdRef.current;
      const targetTicketId = selectedTicketIdRef.current;
      const currentTicket = selectedTicketRef.current;

      if (!wsId || !isAuthenticated) {
        const msg = 'Cannot update ticket: user is not authenticated or no active workspace';
        setError(msg);
        throw new Error(msg);
      }

      if (!targetTicketId) {
        const msg = 'Cannot update ticket: no ticket selected';
        setError(msg);
        throw new Error(msg);
      }

      if (isUpdatingRef.current) {
        const msg = 'Another update is currently in progress';
        setError(msg);
        throw new Error(msg);
      }

      isUpdatingRef.current = true;
      setIsUpdating(true);
      setError(null);

      // Snapshot target ticket previous priority only (targeted rollback)
      const targetTicketInQueue = ticketsRef.current.find((t) => t.id === targetTicketId);
      const previousPriority =
        targetTicketInQueue?.priority ?? currentTicket?.priority ?? 'normal';
      const previousUpdatedAt =
        targetTicketInQueue?.updatedAt ?? currentTicket?.updatedAt;

      const nowIso = new Date().toISOString();

      // Targeted optimistic update for selectedTicket (only if matching target)
      setSelectedTicket((prev) =>
        prev && prev.id === targetTicketId
          ? { ...prev, priority, updatedAt: nowIso }
          : prev
      );

      // Targeted optimistic update in tickets list
      setTickets((prev) =>
        prev.map((t) =>
          t.id === targetTicketId ? { ...t, priority, updatedAt: nowIso } : t
        )
      );

      try {
        const updatedResponse = await updateTicket(wsId, targetTicketId, { priority });

        // If component unmounted or workspace changed while request was in-flight, discard response
        if (!isMountedRef.current || activeWorkspaceIdRef.current !== wsId) return;

        const adaptedTicket = adaptTicketResponse(updatedResponse);

        // Reconcile selected ticket while preserving message thread and AI state
        setSelectedTicket((prev) => {
          if (!prev || prev.id !== targetTicketId) return prev;
          return {
            ...adaptedTicket,
            messages: prev.messages,
            aiInvestigation: prev.aiInvestigation,
          };
        });

        // Reconcile ticket in queue list
        setTickets((prev) =>
          prev.map((t) =>
            t.id === targetTicketId
              ? {
                ...adaptedTicket,
                messages: t.messages,
                aiInvestigation: t.aiInvestigation,
              }
              : t
          )
        );
      } catch (err: unknown) {
        // If workspace changed, do not apply rollback from old workspace to new workspace!
        if (!isMountedRef.current || activeWorkspaceIdRef.current !== wsId) return;

        // Targeted rollback: roll back ONLY the target ticket's priority without overwriting the queue
        setTickets((prev) =>
          prev.map((t) =>
            t.id === targetTicketId
              ? {
                ...t,
                priority: previousPriority,
                updatedAt: previousUpdatedAt ?? t.updatedAt,
              }
              : t
          )
        );

        setSelectedTicket((prev) => {
          if (!prev || prev.id !== targetTicketId) return prev;
          return {
            ...prev,
            priority: previousPriority,
            updatedAt: previousUpdatedAt ?? prev.updatedAt,
          };
        });

        const message =
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : 'Failed to update ticket priority';

        setError(message);
        throw err;
      } finally {
        isUpdatingRef.current = false;
        if (isMountedRef.current) {
          setIsUpdating(false);
        }
      }
    },
    [isAuthenticated]
  );

  /**
   * Submits a public reply or internal staff note.
   * Associates submission strictly with originating workspace and target ticket UUID.
   */
  const sendReply = useCallback(
    async (content: string, visibility: 'public' | 'internal'): Promise<void> => {
      const wsId = activeWorkspaceIdRef.current;
      const targetTicketId = selectedTicketIdRef.current;

      if (!content || !content.trim()) {
        const msg = 'Message content cannot be empty';
        setError(msg);
        throw new Error(msg);
      }

      if (visibility !== 'public' && visibility !== 'internal') {
        const msg = `Invalid visibility: "${visibility}". Must be "public" or "internal"`;
        setError(msg);
        throw new Error(msg);
      }

      if (!wsId || !isAuthenticated) {
        const msg = 'Cannot send message: user is not authenticated or no active workspace';
        setError(msg);
        throw new Error(msg);
      }

      if (!targetTicketId) {
        const msg = 'Cannot send message: no ticket selected';
        setError(msg);
        throw new Error(msg);
      }

      if (isSendingMessageRef.current) {
        const msg = 'A message is already being sent';
        setError(msg);
        throw new Error(msg);
      }

      isSendingMessageRef.current = true;
      setIsSendingMessage(true);
      setError(null);

      try {
        const messageResponse = await createTicketMessage(wsId, targetTicketId, {
          content: content.trim(),
          visibility,
        });

        if (!isMountedRef.current || activeWorkspaceIdRef.current !== wsId) return;

        const adaptedMessage = adaptTicketMessageResponse(messageResponse);

        // Append confirmed message to selected ticket only if target ticket is still selected
        setSelectedTicket((prev) => {
          if (!prev || prev.id !== targetTicketId) return prev;
          return {
            ...prev,
            messages: [...prev.messages, adaptedMessage],
            updatedAt: messageResponse.created_at,
          };
        });

        // Update timestamp in queue list for target ticket
        setTickets((prev) =>
          prev.map((t) =>
            t.id === targetTicketId
              ? { ...t, updatedAt: messageResponse.created_at }
              : t
          )
        );
      } catch (err: unknown) {
        if (!isMountedRef.current || activeWorkspaceIdRef.current !== wsId) return;

        const message =
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : 'Failed to send message';

        setError(message);
        throw err;
      } finally {
        isSendingMessageRef.current = false;
        if (isMountedRef.current) {
          setIsSendingMessage(false);
        }
      }
    },
    [isAuthenticated]
  );

  /**
   * Refetches the queue and active ticket detail.
   */
  const refetch = useCallback(async (): Promise<void> => {
    const wsId = activeWorkspaceIdRef.current;
    if (!wsId || !isAuthenticated) {
      return;
    }

    await fetchQueue(wsId);

    const currentTicketId = selectedTicketIdRef.current;
    if (currentTicketId) {
      await fetchDetail(wsId, currentTicketId);
    }
  }, [isAuthenticated, fetchQueue, fetchDetail]);

  // Primary synchronization effect: workspace changes or authentication transitions
  useEffect(() => {
    if (isAuthLoading || !isAuthenticated || !activeWorkspaceId) {
      return;
    }

    const currentReqId = ++queueRequestIdRef.current;
    let isEffectActive = true;

    const loadWorkspaceData = async (): Promise<void> => {
      try {
        const queryParams = optionsRef.current?.params;
        const response = await listTickets(activeWorkspaceId, queryParams);

        if (
          !isEffectActive ||
          !isMountedRef.current ||
          currentReqId !== queueRequestIdRef.current ||
          activeWorkspaceId !== activeWorkspaceIdRef.current
        ) {
          return;
        }

        const adaptedTickets = response.items.map(adaptTicketResponse);
        setTickets(adaptedTickets);
        setIsQueueLoading(false);

        const initialId = optionsRef.current?.initialTicketId;
        if (initialId) {
          setSelectedTicketId(initialId);
          void fetchDetail(activeWorkspaceId, initialId);
        } else if (
          optionsRef.current?.autoSelectFirst &&
          adaptedTickets.length > 0 &&
          !selectedTicketIdRef.current
        ) {
          const firstId = adaptedTickets[0].id;
          setSelectedTicketId(firstId);
          void fetchDetail(activeWorkspaceId, firstId);
        }
      } catch (err: unknown) {
        if (
          !isEffectActive ||
          !isMountedRef.current ||
          currentReqId !== queueRequestIdRef.current ||
          activeWorkspaceId !== activeWorkspaceIdRef.current
        ) {
          return;
        }

        const message =
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : 'Failed to fetch tickets';

        setTickets([]);
        setError(message);
        setIsQueueLoading(false);
      }
    };

    void loadWorkspaceData();

    return () => {
      isEffectActive = false;
    };
  }, [
    isAuthLoading,
    isAuthenticated,
    activeWorkspaceId,
    serializedParams,
    fetchDetail,
  ]);

  return {
    tickets,
    selectedTicketId,
    selectedTicket,
    isLoading,
    isLoadingDetail,
    isUpdating,
    isSendingMessage,
    error,
    detailErrorStatus,
    refetch,
    selectTicket,
    updateStatus,
    updatePriority,
    sendReply,
  };
}
