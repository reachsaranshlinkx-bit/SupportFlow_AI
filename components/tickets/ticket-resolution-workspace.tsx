'use client';

import * as React from 'react';
import {
  PanelLeftClose,
  PanelRightClose,
  Inbox,
  Sparkles,
  AlertCircle,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Skeleton } from '@/components/ui/skeleton';
import { SupportTicketDetail, TicketStatus, TicketPriority } from '@/lib/demo/types';
import { DEMO_TICKETS } from '@/lib/demo/ecommerce-fixtures';
import { useAuth } from '@/lib/auth';
import { useTickets } from '@/hooks/use-tickets';
import { TicketQueuePanel } from './ticket-queue-panel';
import { ConversationTimelinePanel } from './conversation-timeline-panel';
import { AiInvestigationPanel } from './ai-investigation-panel';
import { DemoAiInvestigationPanel } from './demo-ai-investigation-panel';

export interface TicketResolutionWorkspaceProps {
  initialTicketId?: string;
  initialTickets?: SupportTicketDetail[];
  onTicketSelect?: (ticketId: string) => void;
  className?: string;
  mode?: 'live' | 'demo';
}

const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Loading skeleton displayed in the conversation area while ticket detail is being fetched.
 */
function TicketDetailSkeleton() {
  return (
    <div
      className="flex flex-col flex-1 h-full min-w-0 bg-background/50 overflow-hidden"
      data-testid="ticket-detail-skeleton"
    >
      {/* Header Skeleton */}
      <div className="border-b bg-card/60 px-5 py-4 space-y-3">
        <div className="flex items-center gap-2">
          <Skeleton className="h-4 w-20" />
          <Skeleton className="h-4 w-16" />
          <Skeleton className="h-4 w-24" />
        </div>
        <Skeleton className="h-6 w-2/3" />
        <div className="flex items-center gap-3">
          <Skeleton className="h-4 w-36" />
          <Skeleton className="h-4 w-28" />
        </div>
      </div>

      {/* Messages Skeleton */}
      <div className="flex-1 p-5 space-y-4">
        <div className="flex items-start gap-3">
          <Skeleton className="h-8 w-8 rounded-full shrink-0" />
          <div className="space-y-2 flex-1 max-w-md">
            <Skeleton className="h-4 w-28" />
            <Skeleton className="h-16 w-full rounded-xl" />
          </div>
        </div>
        <div className="flex items-start gap-3 justify-end">
          <div className="space-y-2 flex-1 max-w-md">
            <Skeleton className="h-4 w-28 ml-auto" />
            <Skeleton className="h-14 w-full rounded-xl" />
          </div>
          <Skeleton className="h-8 w-8 rounded-full shrink-0" />
        </div>
      </div>

      {/* Composer Skeleton */}
      <div className="border-t bg-card/60 p-4">
        <Skeleton className="h-28 w-full rounded-xl" />
      </div>
    </div>
  );
}

/**
 * Loading skeleton displayed in the right AI/Context panel while ticket detail is being fetched.
 */
function AiInvestigationSkeleton({
  isCollapsed,
}: {
  isCollapsed?: boolean;
}) {
  if (isCollapsed) return null;

  return (
    <aside
      className="flex flex-col border-l bg-card/40 w-full md:w-80 lg:w-[380px] shrink-0 overflow-hidden select-none p-4 space-y-4"
      data-testid="ai-investigation-skeleton"
    >
      <div className="flex items-center justify-between pb-3 border-b">
        <div className="flex items-center gap-2">
          <div className="flex h-6 w-6 items-center justify-center rounded-md bg-muted text-muted-foreground">
            <Sparkles className="h-3.5 w-3.5 opacity-40" />
          </div>
          <Skeleton className="h-5 w-28" />
        </div>
        <Skeleton className="h-5 w-16" />
      </div>
      <Skeleton className="h-24 w-full rounded-xl" />
      <Skeleton className="h-32 w-full rounded-xl" />
    </aside>
  );
}

/**
 * Live Workspace Component connected to the authenticated workspace FastAPI ticket API via useTickets().
 */
function TicketResolutionWorkspaceLive({
  initialTicketId,
  onTicketSelect,
  className,
}: Omit<TicketResolutionWorkspaceProps, 'initialTickets' | 'mode'>) {
  // Only pass initialTicketId to hook if it is a valid UUID, otherwise autoSelectFirst will pick the first ticket
  const validInitialUuid =
    initialTicketId && UUID_REGEX.test(initialTicketId) ? initialTicketId : null;

  const {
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
  } = useTickets({
    autoSelectFirst: true,
    initialTicketId: validInitialUuid,
  });

  // Panel collapse states for desktop
  const [leftCollapsed, setLeftCollapsed] = React.useState(false);
  const [rightCollapsed, setRightCollapsed] = React.useState(false);

  // Mobile view tab selector: 'queue' | 'conversation' | 'investigation'
  const [mobileTab, setMobileTab] = React.useState<'queue' | 'conversation' | 'investigation'>(
    'conversation'
  );

  // If a displayId was passed as initialTicketId, resolve to UUID once tickets load
  const hasResolvedDisplayIdRef = React.useRef(false);
  React.useEffect(() => {
    if (
      !hasResolvedDisplayIdRef.current &&
      initialTicketId &&
      !UUID_REGEX.test(initialTicketId) &&
      tickets.length > 0
    ) {
      const match = tickets.find(
        (t) => t.displayId.toLowerCase() === initialTicketId.toLowerCase()
      );
      if (match) {
        hasResolvedDisplayIdRef.current = true;
        void selectTicket(match.id);
      }
    }
  }, [initialTicketId, tickets, selectTicket]);

  // Handle ticket selection with mobile tab switch and URL sync
  const handleSelectTicket = React.useCallback(
    (id: string, skipHistory = false) => {
      let targetUuid = id;
      if (!UUID_REGEX.test(id)) {
        const found = tickets.find(
          (t) =>
            t.displayId.toLowerCase() === id.toLowerCase() ||
            t.id.toLowerCase() === id.toLowerCase()
        );
        if (found) targetUuid = found.id;
      }

      void selectTicket(targetUuid);
      setMobileTab('conversation');

      if (onTicketSelect) {
        onTicketSelect(targetUuid);
      } else if (!skipHistory && typeof window !== 'undefined') {
        const targetPath = `/tickets/${targetUuid}`;
        if (window.location.pathname !== targetPath) {
          window.history.pushState({ ticketId: targetUuid }, '', targetPath);
        }
      }
    },
    [tickets, selectTicket, onTicketSelect]
  );

  // Sync with browser back/forward (popstate)
  React.useEffect(() => {
    const handlePopState = (event: PopStateEvent) => {
      if (typeof window === 'undefined') return;

      // If state contains ticketId, use it (skip history push)
      if (event.state && typeof event.state.ticketId === 'string') {
        void handleSelectTicket(event.state.ticketId, true);
        return;
      }

      // Parse pathname for canonical /tickets/<uuid>
      const pathParts = window.location.pathname.split('/').filter(Boolean);
      const ticketsIdx = pathParts.indexOf('tickets');
      if (ticketsIdx !== -1 && pathParts[ticketsIdx + 1]) {
        const possibleUuid = pathParts[ticketsIdx + 1];
        if (UUID_REGEX.test(possibleUuid)) {
          void handleSelectTicket(possibleUuid, true);
          return;
        }
      }

      // Fallback to query param
      const urlParams = new URLSearchParams(window.location.search);
      const queryTicket = urlParams.get('ticket');
      if (queryTicket) {
        void handleSelectTicket(queryTicket, true);
        return;
      }

      // No ticket in URL – clear selection
      void selectTicket(null);
      setMobileTab('queue');
    };

    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, [handleSelectTicket, selectTicket]);

  // Reset URL on workspace change
  const { activeWorkspace } = useAuth();
  const prevWorkspaceRef = React.useRef(activeWorkspace?.workspace_id ?? null);
  React.useEffect(() => {
    const currentId = activeWorkspace?.workspace_id ?? null;
    if (prevWorkspaceRef.current !== currentId) {
      prevWorkspaceRef.current = currentId;
      if (typeof window !== 'undefined') {
        window.history.replaceState({}, '', '/tickets');
      }
    }
  }, [activeWorkspace?.workspace_id]);

  // Keyboard navigation shortcuts: J/K for queue, [/] for panels
  React.useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      if (
        target.tagName === 'INPUT' ||
        target.tagName === 'TEXTAREA' ||
        target.isContentEditable
      ) {
        return;
      }

      if (e.key === 'j' || e.key === 'ArrowDown') {
        e.preventDefault();
        const currentIndex = tickets.findIndex((t) => t.id === selectedTicketId);
        if (currentIndex < tickets.length - 1) {
          void handleSelectTicket(tickets[currentIndex + 1].id);
        }
      } else if (e.key === 'k' || e.key === 'ArrowUp') {
        e.preventDefault();
        const currentIndex = tickets.findIndex((t) => t.id === selectedTicketId);
        if (currentIndex > 0) {
          void handleSelectTicket(tickets[currentIndex - 1].id);
        }
      } else if (e.key === '[') {
        e.preventDefault();
        setLeftCollapsed((prev) => !prev);
      } else if (e.key === ']') {
        e.preventDefault();
        setRightCollapsed((prev) => !prev);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [tickets, selectedTicketId, handleSelectTicket]);

  return (
    <div
      className={cn(
        'flex flex-col h-[calc(100vh-8.5rem)] min-h-[640px] rounded-xl border border-border/80 bg-card overflow-hidden shadow-sm',
        className
      )}
    >
      {/* Top Workspace Environment & Keyboard Shortcuts Bar */}
      <div className="flex items-center justify-between border-b bg-muted/40 px-4 py-2 text-xs">
        <div className="flex items-center gap-2">
          <Badge
            variant="outline"
            className="text-[10px] uppercase font-mono border-primary/40 bg-primary/10 text-primary font-semibold"
          >
            Live Workspace
          </Badge>
          <span className="text-muted-foreground hidden sm:inline text-[11px]">
            Connected to workspace queue
          </span>
        </div>
        {/* Desktop Panel Toggles & Shortcut Hints */}
        <div className="hidden lg:flex items-center gap-3 text-[11px] text-muted-foreground">
          <span className="font-mono text-[10px]">
            Shortcuts: <kbd className="bg-muted px-1 py-0.5 rounded border">J</kbd>/<kbd className="bg-muted px-1 py-0.5 rounded border">K</kbd> tickets, <kbd className="bg-muted px-1 py-0.5 rounded border">[</kbd>/<kbd className="bg-muted px-1 py-0.5 rounded border">]</kbd> panels
          </span>
          <div className="flex items-center gap-1 border-l pl-2">
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setLeftCollapsed((prev) => !prev)}
              className="h-6 px-1.5 text-[11px] text-muted-foreground"
              title="Toggle queue panel ([)"
            >
              <PanelLeftClose className="h-3.5 w-3.5 mr-1" />
              Queue
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setRightCollapsed((prev) => !prev)}
              className="h-6 px-1.5 text-[11px] text-muted-foreground"
              title="Toggle AI investigation panel (])"
            >
              <PanelRightClose className="h-3.5 w-3.5 mr-1" />
              AI Panel
            </Button>
          </div>
        </div>

        {/* Mobile View Segmented Tab Control */}
        <div className="flex md:hidden items-center gap-1">
          <button
            type="button"
            onClick={() => setMobileTab('queue')}
            className={cn(
              'px-2 py-0.5 rounded text-[11px] font-medium transition-colors',
              mobileTab === 'queue'
                ? 'bg-primary text-primary-foreground font-semibold'
                : 'text-muted-foreground'
            )}
          >
            Queue ({tickets.length})
          </button>
          <button
            type="button"
            onClick={() => setMobileTab('conversation')}
            className={cn(
              'px-2 py-0.5 rounded text-[11px] font-medium transition-colors',
              mobileTab === 'conversation'
                ? 'bg-primary text-primary-foreground font-semibold'
                : 'text-muted-foreground'
            )}
          >
            Timeline
          </button>
          <button
            type="button"
            onClick={() => setMobileTab('investigation')}
            className={cn(
              'px-2 py-0.5 rounded text-[11px] font-medium transition-colors',
              mobileTab === 'investigation'
                ? 'bg-primary text-primary-foreground font-semibold'
                : 'text-muted-foreground'
            )}
          >
            AI Evidence
          </button>
        </div>
      </div>

      {/* Main Multi-Panel Body */}
      <div className="flex flex-1 min-h-0 overflow-hidden">
        {/* Left Panel: Ticket Queue */}
        <div
          className={cn(
            'flex flex-col h-full',
            mobileTab === 'queue' ? 'flex flex-1' : 'hidden md:flex'
          )}
        >
          <TicketQueuePanel
            tickets={tickets}
            selectedTicketId={selectedTicketId}
            onSelectTicket={handleSelectTicket}
            isCollapsed={leftCollapsed}
            onToggleCollapse={() => setLeftCollapsed((prev) => !prev)}
            isLoading={isLoading}
            error={error}
            onRetry={refetch}
          />
        </div>

        {/* Center Panel: Conversation Timeline & Composer */}
        <div
          className={cn(
            'flex flex-col flex-1 h-full min-w-0',
            mobileTab === 'conversation' ? 'flex' : 'hidden md:flex'
          )}
        >
          {isLoadingDetail ? (
            <TicketDetailSkeleton />
          ) : selectedTicket ? (
            <ConversationTimelinePanel
              ticket={selectedTicket}
              onSendReply={sendReply}
              onStatusChange={updateStatus}
              onPriorityChange={updatePriority}
              isSendingMessage={isSendingMessage}
              isUpdating={isUpdating}
            />
          ) : error && (detailErrorStatus === 403 || detailErrorStatus === 404) ? (
            <div className="flex-1 flex flex-col items-center justify-center p-8 text-center text-muted-foreground">
              <AlertCircle className="h-12 w-12 mb-4 text-muted-foreground/60" />
              <p className="text-lg font-medium mb-2">
                {detailErrorStatus === 404 ? 'Ticket not found or no longer available.' : 'Access denied to this ticket.'}
              </p>
              <Button
                variant="outline"
                onClick={() => {
                  void selectTicket(null);
                  setMobileTab('queue');

                  if (typeof window !== 'undefined') {
                    window.history.replaceState({}, '', '/tickets');
                  }
                }}
              >
                Return to inbox
              </Button>
              {detailErrorStatus === 404 && (
                <Button className="ml-2" onClick={() => refetch()}>
                  Retry
                </Button>
              )}
            </div>
          ) : (
            <div className="flex-1 flex flex-col items-center justify-center p-8 text-center text-muted-foreground">
              <Inbox className="h-10 w-10 text-muted-foreground/40 mb-3" />
              <p className="text-sm font-medium text-foreground">No ticket selected</p>
              <p className="text-xs text-muted-foreground mt-1 max-w-sm">
                {tickets.length > 0
                  ? 'Select a ticket from the queue to view customer conversation and context.'
                  : 'There are currently no tickets in this workspace queue.'}
              </p>
            </div>
          )}
        </div>

        {/* Right Panel: AI Investigation & Action */}
        <div
          className={cn(
            'flex flex-col h-full',
            mobileTab === 'investigation' ? 'flex flex-1' : 'hidden lg:flex'
          )}
        >
          {isLoadingDetail ? (
            <AiInvestigationSkeleton isCollapsed={rightCollapsed} />
          ) : selectedTicket ? (
            <AiInvestigationPanel
              ticket={selectedTicket}
              isCollapsed={rightCollapsed}
              onToggleCollapse={() => setRightCollapsed((prev) => !prev)}
            />
          ) : null}
        </div>
      </div>
    </div>
  );
}

/**
 * Demo Workspace Component preserving local state simulation and static fixtures.
 */
function TicketResolutionWorkspaceDemo({
  initialTicketId,
  initialTickets = DEMO_TICKETS,
  onTicketSelect,
  className,
}: TicketResolutionWorkspaceProps) {
  // Local state for tickets so user status / reply modifications persist in session
  const [ticketsState, setTicketsState] = React.useState<SupportTicketDetail[]>(initialTickets);

  // Active selected ticket ID with prop change tracking
  const [prevInitialId, setPrevInitialId] = React.useState(initialTicketId);
  const [selectedTicketId, setSelectedTicketId] = React.useState<string>(
    initialTicketId || (initialTickets.length > 0 ? initialTickets[0].id : '')
  );

  // Synchronize state during render when initialTicketId prop updates
  if (initialTicketId && initialTicketId !== prevInitialId) {
    setPrevInitialId(initialTicketId);
    setSelectedTicketId(initialTicketId);
  }

  // Sync with browser back/forward (popstate)
  React.useEffect(() => {
    const handlePopState = (event: PopStateEvent) => {
      if (typeof window === 'undefined') return;

      if (event.state && typeof event.state.ticketId === 'string') {
        setSelectedTicketId(event.state.ticketId);
        return;
      }

      const pathParts = window.location.pathname.split('/').filter(Boolean);
      const ticketsIndex = pathParts.indexOf('tickets');
      if (ticketsIndex !== -1 && pathParts[ticketsIndex + 1]) {
        setSelectedTicketId(pathParts[ticketsIndex + 1]);
      } else if (ticketsIndex !== -1 && initialTicketId) {
        setSelectedTicketId(initialTicketId);
      }
    };

    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, [initialTicketId]);

  // Panel collapse states for desktop
  const [leftCollapsed, setLeftCollapsed] = React.useState(false);
  const [rightCollapsed, setRightCollapsed] = React.useState(false);

  // Mobile view tab selector: 'queue' | 'conversation' | 'investigation'
  const [mobileTab, setMobileTab] = React.useState<'queue' | 'conversation' | 'investigation'>(
    'conversation'
  );

  // Find active ticket (resilient to both ID and displayId)
  const activeTicket = React.useMemo(() => {
    return (
      ticketsState.find(
        (t) =>
          t.id.toLowerCase() === selectedTicketId.toLowerCase() ||
          t.displayId.toLowerCase() === selectedTicketId.toLowerCase()
      ) || ticketsState[0]
    );
  }, [ticketsState, selectedTicketId]);

  // Handle ticket selection with mobile tab switch and URL sync
  const handleSelectTicket = React.useCallback(
    (id: string) => {
      setSelectedTicketId(id);
      setMobileTab('conversation');

      if (onTicketSelect) {
        onTicketSelect(id);
      } else if (typeof window !== 'undefined') {
        const targetPath = `/tickets/${id}`;
        if (window.location.pathname !== targetPath) {
          window.history.pushState({ ticketId: id }, '', targetPath);
        }
      }
    },
    [onTicketSelect]
  );

  // Handle status update
  const handleStatusChange = (newStatus: TicketStatus) => {
    if (!activeTicket) return;
    setTicketsState((prev) =>
      prev.map((t) =>
        t.id === activeTicket.id ? { ...t, status: newStatus } : t
      )
    );
  };

  // Handle priority update
  const handlePriorityChange = (newPriority: TicketPriority) => {
    if (!activeTicket) return;
    setTicketsState((prev) =>
      prev.map((t) =>
        t.id === activeTicket.id ? { ...t, priority: newPriority } : t
      )
    );
  };

  // Handle appending new message in session
  const handleSendReply = (content: string, visibility: 'public' | 'internal') => {
    if (!activeTicket) return;
    const newMessage = {
      id: `msg_${Date.now()}`,
      ticketId: activeTicket.id,
      authorType: 'agent' as const,
      authorName: 'Alex Rivera',
      authorAvatar: 'AR',
      visibility,
      content,
      timestamp: new Date().toISOString(),
    };

    setTicketsState((prev) =>
      prev.map((t) =>
        t.id === activeTicket.id
          ? {
            ...t,
            messages: [...t.messages, newMessage],
            updatedAt: new Date().toISOString(),
          }
          : t
      )
    );
  };

  // Keyboard navigation shortcuts: J/K for queue, [/] for panels
  React.useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      if (
        target.tagName === 'INPUT' ||
        target.tagName === 'TEXTAREA' ||
        target.isContentEditable
      ) {
        return;
      }

      if (e.key === 'j' || e.key === 'ArrowDown') {
        e.preventDefault();
        const currentIndex = ticketsState.findIndex((t) => t.id === selectedTicketId);
        if (currentIndex < ticketsState.length - 1) {
          handleSelectTicket(ticketsState[currentIndex + 1].id);
        }
      } else if (e.key === 'k' || e.key === 'ArrowUp') {
        e.preventDefault();
        const currentIndex = ticketsState.findIndex((t) => t.id === selectedTicketId);
        if (currentIndex > 0) {
          handleSelectTicket(ticketsState[currentIndex - 1].id);
        }
      } else if (e.key === '[') {
        e.preventDefault();
        setLeftCollapsed((prev) => !prev);
      } else if (e.key === ']') {
        e.preventDefault();
        setRightCollapsed((prev) => !prev);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [ticketsState, selectedTicketId, handleSelectTicket]);

  return (
    <div
      className={cn(
        'flex flex-col h-[calc(100vh-8.5rem)] min-h-[640px] rounded-xl border border-border/80 bg-card overflow-hidden shadow-sm',
        className
      )}
    >
      {/* Top Workspace Environment & Keyboard Shortcuts Bar */}
      <div className="flex items-center justify-between border-b bg-muted/40 px-4 py-2 text-xs">
        <div className="flex items-center gap-2">
          <Badge
            variant="outline"
            className="text-[10px] uppercase font-mono border-warning/40 bg-warning/10 text-warning font-semibold"
          >
            Demo Environment
          </Badge>
          <span className="text-muted-foreground hidden sm:inline text-[11px]">
            E-Commerce Resolution Workspace — 6 Deterministic Scenarios
          </span>
        </div>

        {/* Desktop Panel Toggles & Shortcut Hints */}
        <div className="hidden lg:flex items-center gap-3 text-[11px] text-muted-foreground">
          <span className="font-mono text-[10px]">
            Shortcuts: <kbd className="bg-muted px-1 py-0.5 rounded border">J</kbd>/<kbd className="bg-muted px-1 py-0.5 rounded border">K</kbd> tickets, <kbd className="bg-muted px-1 py-0.5 rounded border">[</kbd>/<kbd className="bg-muted px-1 py-0.5 rounded border">]</kbd> panels
          </span>
          <div className="flex items-center gap-1 border-l pl-2">
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setLeftCollapsed((prev) => !prev)}
              className="h-6 px-1.5 text-[11px] text-muted-foreground"
              title="Toggle queue panel ([)"
            >
              <PanelLeftClose className="h-3.5 w-3.5 mr-1" />
              Queue
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setRightCollapsed((prev) => !prev)}
              className="h-6 px-1.5 text-[11px] text-muted-foreground"
              title="Toggle AI investigation panel (])"
            >
              <PanelRightClose className="h-3.5 w-3.5 mr-1" />
              AI Panel
            </Button>
          </div>
        </div>

        {/* Mobile View Segmented Tab Control */}
        <div className="flex md:hidden items-center gap-1">
          <button
            type="button"
            onClick={() => setMobileTab('queue')}
            className={cn(
              'px-2 py-0.5 rounded text-[11px] font-medium transition-colors',
              mobileTab === 'queue'
                ? 'bg-primary text-primary-foreground font-semibold'
                : 'text-muted-foreground'
            )}
          >
            Queue ({ticketsState.length})
          </button>
          <button
            type="button"
            onClick={() => setMobileTab('conversation')}
            className={cn(
              'px-2 py-0.5 rounded text-[11px] font-medium transition-colors',
              mobileTab === 'conversation'
                ? 'bg-primary text-primary-foreground font-semibold'
                : 'text-muted-foreground'
            )}
          >
            Timeline
          </button>
          <button
            type="button"
            onClick={() => setMobileTab('investigation')}
            className={cn(
              'px-2 py-0.5 rounded text-[11px] font-medium transition-colors',
              mobileTab === 'investigation'
                ? 'bg-primary text-primary-foreground font-semibold'
                : 'text-muted-foreground'
            )}
          >
            AI Evidence
          </button>
        </div>
      </div>

      {/* Main Multi-Panel Body */}
      <div className="flex flex-1 min-h-0 overflow-hidden">
        {/* Left Panel: Ticket Queue */}
        <div
          className={cn(
            'flex flex-col h-full',
            mobileTab === 'queue' ? 'flex flex-1' : 'hidden md:flex'
          )}
        >
          <TicketQueuePanel
            tickets={ticketsState}
            selectedTicketId={selectedTicketId}
            onSelectTicket={handleSelectTicket}
            isCollapsed={leftCollapsed}
            onToggleCollapse={() => setLeftCollapsed((prev) => !prev)}
          />
        </div>

        {/* Center Panel: Conversation Timeline & Composer */}
        <div
          className={cn(
            'flex flex-col flex-1 h-full min-w-0',
            mobileTab === 'conversation' ? 'flex' : 'hidden md:flex'
          )}
        >
          {activeTicket ? (
            <ConversationTimelinePanel
              ticket={activeTicket}
              onSendReply={handleSendReply}
              onStatusChange={handleStatusChange}
              onPriorityChange={handlePriorityChange}
            />
          ) : (
            <div className="flex-1 flex items-center justify-center p-8 text-center text-muted-foreground">
              Select a ticket from the queue to view customer conversation.
            </div>
          )}
        </div>

        {/* Right Panel: AI Investigation & Action */}
        <div
          className={cn(
            'flex flex-col h-full',
            mobileTab === 'investigation' ? 'flex flex-1' : 'hidden lg:flex'
          )}
        >
          {activeTicket && (
            <DemoAiInvestigationPanel
              ticket={activeTicket}
              isCollapsed={rightCollapsed}
              onToggleCollapse={() => setRightCollapsed((prev) => !prev)}
              onActionApprove={() => {
                setTicketsState((prev) =>
                  prev.map((t) =>
                    t.id === activeTicket.id && t.aiInvestigation
                      ? {
                        ...t,
                        aiInvestigation: {
                          ...t.aiInvestigation,
                          proposedAction: {
                            ...t.aiInvestigation.proposedAction,
                            status: 'approved',
                          },
                        },
                      }
                      : t
                  )
                );
              }}
            />
          )}
        </div>
      </div>
    </div>
  );
}

/**
 * Main Ticket Resolution Workspace container component.
 * Selects between Live Workspace (useTickets API client) and Demo Workspace (fixtures)
 * based on the explicit `mode` prop or presence of `initialTickets`.
 */
export function TicketResolutionWorkspace(props: TicketResolutionWorkspaceProps) {
  const { mode, initialTickets } = props;
  const isLive = mode === 'live' || (mode !== 'demo' && !initialTickets);

  if (isLive) {
    return <TicketResolutionWorkspaceLive {...props} />;
  }

  return <TicketResolutionWorkspaceDemo {...props} />;
}
