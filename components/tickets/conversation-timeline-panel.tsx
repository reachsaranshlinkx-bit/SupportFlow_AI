'use client';

import * as React from 'react';
import {
  Clock,
  AlertCircle,
  Package,
  User,
  ChevronDown,
  Check,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { ScrollArea } from '@/components/ui/scroll-area';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import {
  SupportTicketDetail,
  TicketStatus,
  TicketPriority,
} from '@/lib/demo/types';
import {
  formatSlaRemaining,
  getTicketPriorityBadge,
  getTicketStatusBadge,
  getTicketCategoryLabel,
  getChannelLabel,
} from '@/lib/demo/demo-helpers';
import { TicketMessageBubble } from './ticket-message-bubble';
import { TicketReplyComposer } from './ticket-reply-composer';

interface ConversationTimelinePanelProps {
  ticket: SupportTicketDetail;
  onSendReply?: (content: string, visibility: 'public' | 'internal') => Promise<void> | void;
  onStatusChange?: (newStatus: TicketStatus) => Promise<void> | void;
  onPriorityChange?: (newPriority: TicketPriority) => Promise<void> | void;
  isSendingMessage?: boolean;
  isUpdating?: boolean;
  className?: string;
}

const statusOptions: TicketStatus[] = ['open', 'pending', 'resolved', 'closed'];
const priorityOptions: TicketPriority[] = ['low', 'normal', 'high', 'urgent'];

// Date formatter — module scope, outside React component
function formatTicketDate(value: string): string {
  const date = new Date(value);

  if (Number.isNaN(date.getTime())) {
    return 'Unknown date';
  }

  const day = String(date.getUTCDate()).padStart(2, '0');
  const month = String(date.getUTCMonth() + 1).padStart(2, '0');
  const year = date.getUTCFullYear();

  return `${day}/${month}/${year}`;
}

export function ConversationTimelinePanel({
  ticket,
  onSendReply,
  onStatusChange,
  onPriorityChange,
  isSendingMessage = false,
  isUpdating = false,
  className,
}: ConversationTimelinePanelProps) {
  const [mutationError, setMutationError] = React.useState<string | null>(null);

  const statusInfo = getTicketStatusBadge(ticket.status);
  const priorityInfo = getTicketPriorityBadge(ticket.priority);
  const slaInfo = formatSlaRemaining(ticket.slaRemainingMinutes);
  const categoryLabel = getTicketCategoryLabel(ticket.category);
  const channelLabel = getChannelLabel(ticket.channel);

  const messagesEndRef = React.useRef<HTMLDivElement>(null);

  const handleStatusSelect = async (st: TicketStatus) => {
    if (st === ticket.status || isUpdating) return;
    setMutationError(null);
    try {
      if (onStatusChange) {
        await onStatusChange(st);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to update ticket status';
      setMutationError(msg);
      setTimeout(() => setMutationError(null), 5000);
    }
  };

  const handlePrioritySelect = async (pr: TicketPriority) => {
    if (pr === ticket.priority || isUpdating) return;
    setMutationError(null);
    try {
      if (onPriorityChange) {
        await onPriorityChange(pr);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to update ticket priority';
      setMutationError(msg);
      setTimeout(() => setMutationError(null), 5000);
    }
  };

  return (
    <section
      className={cn(
        'flex flex-col flex-1 min-w-0 bg-background/50 overflow-hidden',
        className
      )}
      aria-label="Conversation timeline and ticket details"
    >
      {/* Ticket Details Header */}
      <div className="border-b bg-card/60 px-5 py-4 backdrop-blur-sm">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1 min-w-0 max-w-2xl">
            {/* Top identifier row */}
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="font-mono font-bold text-foreground">
                {ticket.displayId}
              </span>
              <span className="text-muted-foreground/60">•</span>
              <span className="text-muted-foreground">{channelLabel}</span>
              <span className="text-muted-foreground/60">•</span>
              <span className="text-muted-foreground">{categoryLabel}</span>

              {ticket.order && (
                <>
                  <span className="text-muted-foreground/60">•</span>
                  <div className="flex items-center gap-1 font-mono text-primary font-medium hover:underline cursor-pointer">
                    <Package className="h-3 w-3" />
                    <span>{ticket.order.orderNumber}</span>
                  </div>
                </>
              )}
            </div>

            {/* Subject Title */}
            <h1 className="text-base font-semibold text-foreground tracking-tight leading-snug">
              {ticket.subject}
            </h1>

            {/* Customer & Assignee line */}
            <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground pt-0.5">
              <div className="flex items-center gap-1.5">
                <User className="h-3.5 w-3.5" />
                <span className="font-medium text-foreground">
                  {ticket.customer.name}
                </span>
                <span className="text-muted-foreground">({ticket.customer.email})</span>
              </div>
              <span>•</span>
              <div>
                Assigned: <span className="font-medium text-foreground">{ticket.assignedAgent || 'Unassigned'}</span>
              </div>
            </div>
          </div>

          {/* Quick Action Status & Priority Selectors */}
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            {/* Status Dropdown */}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={isUpdating}
                  className="h-8 gap-1.5 text-xs font-medium border-border/80"
                  aria-label="Change ticket status"
                >
                  <span
                    className={cn(
                      'h-2 w-2 rounded-full',
                      statusInfo.tone === 'success'
                        ? 'bg-success'
                        : statusInfo.tone === 'warning'
                          ? 'bg-warning'
                          : 'bg-primary'
                    )}
                  />
                  <span>Status: {statusInfo.label}</span>
                  <ChevronDown className="h-3 w-3 text-muted-foreground" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-36 text-xs">
                <DropdownMenuLabel>Ticket Status</DropdownMenuLabel>
                <DropdownMenuSeparator />
                {statusOptions.map((st) => (
                  <DropdownMenuItem
                    key={st}
                    onClick={() => void handleStatusSelect(st)}
                    className="flex items-center justify-between cursor-pointer capitalize"
                  >
                    <span>{st}</span>
                    {ticket.status === st && <Check className="h-3.5 w-3.5 text-primary" />}
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>

            {/* Priority Dropdown */}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={isUpdating}
                  className="h-8 gap-1.5 text-xs font-medium border-border/80"
                  aria-label="Change ticket priority"
                >
                  <span
                    className={cn(
                      'h-2 w-2 rounded-full',
                      priorityInfo.tone === 'destructive'
                        ? 'bg-destructive'
                        : priorityInfo.tone === 'warning'
                          ? 'bg-warning'
                          : 'bg-muted-foreground'
                    )}
                  />
                  <span>Priority: {priorityInfo.label}</span>
                  <ChevronDown className="h-3 w-3 text-muted-foreground" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-36 text-xs">
                <DropdownMenuLabel>Ticket Priority</DropdownMenuLabel>
                <DropdownMenuSeparator />
                {priorityOptions.map((pr) => (
                  <DropdownMenuItem
                    key={pr}
                    onClick={() => void handlePrioritySelect(pr)}
                    className="flex items-center justify-between cursor-pointer capitalize"
                  >
                    <span>{pr}</span>
                    {ticket.priority === pr && <Check className="h-3.5 w-3.5 text-primary" />}
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>

            {/* SLA Timer Pill */}
            <div
              className={cn(
                'flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-mono font-medium border',
                slaInfo.isBreached
                  ? 'border-destructive/30 bg-destructive/10 text-destructive'
                  : slaInfo.isWarning
                    ? 'border-warning/30 bg-warning/10 text-warning'
                    : 'border-border bg-muted/40 text-muted-foreground'
              )}
              title="Time until SLA target response limit"
            >
              {slaInfo.isBreached ? (
                <AlertCircle className="h-3.5 w-3.5" />
              ) : (
                <Clock className="h-3.5 w-3.5" />
              )}
              <span>{slaInfo.label}</span>
            </div>
          </div>
        </div>
      </div>

      {/* Mutation Error Notification Banner */}
      {mutationError && (
        <div className="flex items-center justify-between px-5 py-2 bg-destructive/10 border-b border-destructive/20 text-xs text-destructive">
          <div className="flex items-center gap-1.5">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{mutationError}</span>
          </div>
          <button
            type="button"
            onClick={() => setMutationError(null)}
            className="text-xs font-semibold hover:underline"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Scrollable Message Timeline */}
      <ScrollArea className="flex-1 p-5">
        <div className="flex flex-col gap-4 max-w-3xl mx-auto pb-4">

          {/* Timeline start marker */}
          <div className="flex items-center justify-center my-1">
            <span className="text-[10px] uppercase font-mono tracking-wider text-muted-foreground/70 bg-muted/50 px-2 py-0.5 rounded-full border border-border/50">
              Conversation Started on {formatTicketDate(ticket.createdAt)}
            </span>
          </div>

          {/* Chronological Messages */}
          {ticket.messages.map((message) => (
            <TicketMessageBubble
              key={message.id}
              message={message}
            />
          ))}

          <div ref={messagesEndRef} />
        </div>
      </ScrollArea>

      {/* Composer at Bottom */}
      <div className="border-t bg-card/60 p-4 backdrop-blur-sm">
        <div className="max-w-3xl mx-auto">
          <TicketReplyComposer
            ticket={ticket}
            onSendReply={onSendReply}
            isSending={isSendingMessage}
          />
        </div>
      </div>
    </section>
  );
}
