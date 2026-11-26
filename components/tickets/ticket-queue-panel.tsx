'use client';

import * as React from 'react';
import {
  Search,
  ChevronLeft,
  Inbox,
  X,
  SlidersHorizontal,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import { ScrollArea } from '@/components/ui/scroll-area';
import { EmptyState } from '@/components/ui/empty-state';
import { SupportTicketDetail } from '@/lib/demo/types';
import { TicketQueueItem } from './ticket-queue-item';

interface TicketQueuePanelProps {
  tickets: SupportTicketDetail[];
  selectedTicketId: string;
  onSelectTicket: (ticketId: string) => void;
  isCollapsed?: boolean;
  onToggleCollapse?: () => void;
  className?: string;
}

type QuickFilter = 'all' | 'open' | 'pending' | 'urgent' | 'approval_required';

export function TicketQueuePanel({
  tickets,
  selectedTicketId,
  onSelectTicket,
  isCollapsed = false,
  onToggleCollapse,
  className,
}: TicketQueuePanelProps) {
  const [searchQuery, setSearchQuery] = React.useState('');
  const [activeFilter, setActiveFilter] = React.useState<QuickFilter>('all');

  const filteredTickets = React.useMemo(() => {
    const query = searchQuery.trim().toLowerCase();
    return tickets.filter((ticket) => {
      // Filter tab criteria
      if (activeFilter === 'open' && ticket.status !== 'open') return false;
      if (activeFilter === 'pending' && ticket.status !== 'pending') return false;
      if (activeFilter === 'urgent' && ticket.priority !== 'urgent') return false;
      if (
        activeFilter === 'approval_required' &&
        !ticket.aiInvestigation?.proposedAction.requiresSupervisorApproval
      ) {
        return false;
      }

      // Search query criteria
      if (query) {
        const matchSubject = ticket.subject.toLowerCase().includes(query);
        const matchCustomer = ticket.customer.name.toLowerCase().includes(query);
        const matchDisplayId = ticket.displayId.toLowerCase().includes(query);
        const matchOrder = ticket.order?.orderNumber.toLowerCase().includes(query);
        if (!matchSubject && !matchCustomer && !matchDisplayId && !matchOrder) {
          return false;
        }
      }
      return true;
    });
  }, [tickets, searchQuery, activeFilter]);

  if (isCollapsed) {
    return (
      <aside
        className={cn(
          'flex flex-col items-center justify-between border-r bg-card/40 p-2 w-14 shrink-0 transition-all duration-200 select-none',
          className
        )}
      >
        <Button
          variant="ghost"
          size="icon"
          onClick={onToggleCollapse}
          className="h-9 w-9 text-muted-foreground hover:text-foreground"
          aria-label="Expand ticket queue panel"
          title="Expand ticket queue panel"
        >
          <ChevronLeft className="h-4 w-4 rotate-180" />
        </Button>
        <div className="flex flex-col items-center gap-2 py-4">
          <Badge variant="secondary" className="text-[10px] h-5 px-1 font-mono">
            {tickets.length}
          </Badge>
          <span className="text-[10px] text-muted-foreground [writing-mode:vertical-lr] rotate-180 tracking-wider uppercase font-semibold">
            Ticket Queue
          </span>
        </div>
        <div className="h-9" />
      </aside>
    );
  }

  return (
    <aside
      className={cn(
        'flex flex-col border-r bg-card/40 w-full md:w-80 lg:w-[320px] shrink-0 overflow-hidden select-none',
        className
      )}
    >
      {/* Panel Top Header */}
      <div className="flex items-center justify-between border-b px-3.5 py-3 bg-muted/20">
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-semibold text-foreground tracking-tight">
            Ticket Queue
          </h2>
          <Badge variant="outline" className="text-[11px] h-5 px-1.5 font-mono">
            {filteredTickets.length} / {tickets.length}
          </Badge>
        </div>
        {onToggleCollapse && (
          <Button
            variant="ghost"
            size="icon"
            onClick={onToggleCollapse}
            className="h-8 w-8 text-muted-foreground hover:text-foreground hidden md:flex"
            aria-label="Collapse ticket queue panel"
            title="Collapse ticket queue panel"
          >
            <ChevronLeft className="h-4 w-4" />
          </Button>
        )}
      </div>

      {/* Search Input Bar */}
      <div className="border-b p-3 bg-background/50">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search tickets, customers, orders..."
            className="h-8 pl-8 pr-7 text-xs bg-muted/40 border-border/70 focus-visible:bg-background"
            aria-label="Filter queue tickets"
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => setSearchQuery('')}
              className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
              aria-label="Clear search"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>

        {/* Quick Filter Pill Tabs */}
        <div className="flex items-center gap-1 overflow-x-auto scrollbar-thin pt-2.5 pb-0.5">
          <button
            type="button"
            onClick={() => setActiveFilter('all')}
            className={cn(
              'rounded-full px-2.5 py-0.5 text-[11px] font-medium transition-all shrink-0',
              activeFilter === 'all'
                ? 'bg-primary text-primary-foreground shadow-xs'
                : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground'
            )}
          >
            All ({tickets.length})
          </button>
          <button
            type="button"
            onClick={() => setActiveFilter('open')}
            className={cn(
              'rounded-full px-2.5 py-0.5 text-[11px] font-medium transition-all shrink-0',
              activeFilter === 'open'
                ? 'bg-primary text-primary-foreground shadow-xs'
                : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground'
            )}
          >
            Open
          </button>
          <button
            type="button"
            onClick={() => setActiveFilter('pending')}
            className={cn(
              'rounded-full px-2.5 py-0.5 text-[11px] font-medium transition-all shrink-0',
              activeFilter === 'pending'
                ? 'bg-primary text-primary-foreground shadow-xs'
                : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground'
            )}
          >
            Pending
          </button>
          <button
            type="button"
            onClick={() => setActiveFilter('urgent')}
            className={cn(
              'rounded-full px-2.5 py-0.5 text-[11px] font-medium transition-all shrink-0',
              activeFilter === 'urgent'
                ? 'bg-destructive text-destructive-foreground shadow-xs'
                : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground'
            )}
          >
            Urgent
          </button>
          <button
            type="button"
            onClick={() => setActiveFilter('approval_required')}
            className={cn(
              'rounded-full px-2.5 py-0.5 text-[11px] font-medium transition-all shrink-0',
              activeFilter === 'approval_required'
                ? 'bg-warning text-warning-foreground shadow-xs'
                : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground'
            )}
          >
            Approvals
          </button>
        </div>
      </div>

      {/* Queue List of Items */}
      <ScrollArea className="flex-1 p-3">
        {filteredTickets.length > 0 ? (
          <div className="flex flex-col gap-2">
            {filteredTickets.map((ticket) => (
              <TicketQueueItem
                key={ticket.id}
                ticket={ticket}
                isSelected={
                  ticket.id.toLowerCase() === selectedTicketId.toLowerCase() ||
                  ticket.displayId.toLowerCase() === selectedTicketId.toLowerCase()
                }
                onSelect={() => onSelectTicket(ticket.id)}
              />
            ))}
          </div>
        ) : (
          <EmptyState
            icon={Inbox}
            title="No tickets found"
            description={
              searchQuery
                ? `No tickets match "${searchQuery}".`
                : 'No tickets in this filter view.'
            }
            action={
              (searchQuery || activeFilter !== 'all') && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    setSearchQuery('');
                    setActiveFilter('all');
                  }}
                  className="text-xs h-7"
                >
                  <SlidersHorizontal className="mr-1.5 h-3 w-3" />
                  Reset Filters
                </Button>
              )
            }
            className="min-h-[200px] border-none bg-transparent p-4"
          />
        )}
      </ScrollArea>
    </aside>
  );
}
