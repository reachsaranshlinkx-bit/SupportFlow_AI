'use client';

import * as React from 'react';
import {
  PanelLeftClose,
  PanelRightClose,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { SupportTicketDetail, TicketStatus, TicketPriority } from '@/lib/demo/types';
import { DEMO_TICKETS } from '@/lib/demo/ecommerce-fixtures';
import { TicketQueuePanel } from './ticket-queue-panel';
import { ConversationTimelinePanel } from './conversation-timeline-panel';
import { AiInvestigationPanel } from './ai-investigation-panel';

interface TicketResolutionWorkspaceProps {
  initialTicketId?: string;
  initialTickets?: SupportTicketDetail[];
  onTicketSelect?: (ticketId: string) => void;
  className?: string;
}

export function TicketResolutionWorkspace({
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
      // Ignore if user is typing in an input or textarea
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
            // Mobile visibility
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
            // Mobile visibility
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
            // Mobile visibility
            mobileTab === 'investigation' ? 'flex flex-1' : 'hidden lg:flex'
          )}
        >
          {activeTicket && (
            <AiInvestigationPanel
              ticket={activeTicket}
              isCollapsed={rightCollapsed}
              onToggleCollapse={() => setRightCollapsed((prev) => !prev)}
              onActionApprove={() => {
                // Update proposed action state to approved in local session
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
