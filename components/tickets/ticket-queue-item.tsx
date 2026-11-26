'use client';

import * as React from 'react';
import {
  Mail,
  MessageSquare,
  Globe,
  Phone,
  Clock,
  AlertCircle,
  ShieldAlert,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { Badge } from '@/components/ui/badge';
import {
  SupportTicketDetail,
  TicketSummary,
  CommunicationChannel,
} from '@/lib/demo/types';
import {
  formatSlaRemaining,
  getTicketPriorityBadge,
  getTicketStatusBadge,
  getTicketCategoryLabel,
} from '@/lib/demo/demo-helpers';

interface TicketQueueItemProps {
  ticket: SupportTicketDetail | TicketSummary;
  isSelected: boolean;
  onSelect: () => void;
  className?: string;
}

const channelIcons: Record<CommunicationChannel, React.ComponentType<{ className?: string }>> = {
  email: Mail,
  chat: MessageSquare,
  web: Globe,
  phone: Phone,
};

function isTicketDetail(
  ticket: SupportTicketDetail | TicketSummary
): ticket is SupportTicketDetail {
  return 'customer' in ticket;
}

export function TicketQueueItem({
  ticket,
  isSelected,
  onSelect,
  className,
}: TicketQueueItemProps) {
  const ChannelIcon = channelIcons[ticket.channel] || MessageSquare;
  const statusInfo = getTicketStatusBadge(ticket.status);
  const priorityInfo = getTicketPriorityBadge(ticket.priority);
  const slaInfo = formatSlaRemaining(ticket.slaRemainingMinutes);
  const categoryLabel = getTicketCategoryLabel(ticket.category);

  // Normalize customer name and avatar whether full detail or summary
  const isDetail = isTicketDetail(ticket);
  const customerName = isDetail ? ticket.customer.name : ticket.customerName;
  const customerAvatar = isDetail ? ticket.customer.avatar : ticket.customerAvatar;
  const requiresApproval = isDetail
    ? ticket.aiInvestigation?.proposedAction.requiresSupervisorApproval ?? false
    : ticket.requiresApproval;
  const orderNumber = isDetail ? ticket.order?.orderNumber : ticket.orderNumber;

  return (
    <button
      type="button"
      onClick={onSelect}
      data-selected={isSelected}
      className={cn(
        'group relative flex w-full flex-col gap-2 rounded-lg border p-3 text-left transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary',
        isSelected
          ? 'border-primary/50 bg-primary/5 shadow-sm'
          : 'border-border/60 bg-card/60 hover:border-border hover:bg-accent/40',
        className
      )}
    >
      {/* Active Left Indicator Bar */}
      {isSelected && (
        <span
          className="absolute left-0 top-2 bottom-2 w-1 rounded-r-full bg-primary"
          aria-hidden="true"
        />
      )}

      {/* Top Header: Avatar, Customer Name, Display ID, Relative Time */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 truncate">
          <Avatar className="h-6 w-6 shrink-0">
            <AvatarFallback className="bg-primary/10 text-primary text-[10px] font-semibold">
              {customerAvatar}
            </AvatarFallback>
          </Avatar>
          <span className="truncate text-xs font-semibold text-foreground">
            {customerName}
          </span>
        </div>
        <div className="flex items-center gap-1.5 shrink-0 text-[11px] text-muted-foreground font-mono">
          <span>{ticket.displayId}</span>
          <ChannelIcon className="h-3 w-3 text-muted-foreground/80" />
        </div>
      </div>

      {/* Subject Line */}
      <p className="line-clamp-2 text-xs font-medium text-foreground/90 leading-snug">
        {ticket.subject}
      </p>

      {/* Metadata Badges: Category, Status, SLA Timer */}
      <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
        <Badge
          variant="secondary"
          className="text-[10px] h-4.5 px-1.5 font-normal truncate max-w-[120px]"
        >
          {categoryLabel}
        </Badge>

        <Badge
          variant={
            priorityInfo.tone === 'destructive'
              ? 'destructive'
              : priorityInfo.tone === 'warning'
                ? 'warning'
                : 'outline'
          }
          className="text-[10px] h-4.5 px-1.5 font-normal"
        >
          {priorityInfo.label}
        </Badge>

        <Badge
          variant={
            statusInfo.tone === 'success'
              ? 'success'
              : statusInfo.tone === 'warning'
                ? 'warning'
                : 'secondary'
          }
          className="text-[10px] h-4.5 px-1.5 font-normal"
        >
          {statusInfo.label}
        </Badge>

        {requiresApproval && (
          <Badge
            variant="warning"
            className="text-[10px] h-4.5 px-1.5 font-normal flex items-center gap-1 ml-auto"
            title="Proposed action requires supervisor approval"
          >
            <ShieldAlert className="h-2.5 w-2.5" />
            Approval Req.
          </Badge>
        )}
      </div>

      {/* SLA Countdown Footer */}
      <div className="flex items-center justify-between text-[11px] text-muted-foreground pt-1 border-t border-border/40">
        <div className="flex items-center gap-1 text-[10px]">
          {slaInfo.isBreached ? (
            <AlertCircle className="h-3 w-3 text-destructive" />
          ) : (
            <Clock className="h-3 w-3 text-muted-foreground" />
          )}
          <span
            className={cn(
              'font-mono',
              slaInfo.isBreached
                ? 'text-destructive font-semibold'
                : slaInfo.isWarning
                  ? 'text-warning font-medium'
                  : 'text-muted-foreground'
            )}
          >
            {slaInfo.label}
          </span>
        </div>
        {orderNumber && (
          <span className="text-[10px] text-muted-foreground/70">
            {orderNumber}
          </span>
        )}
      </div>
    </button>
  );
}
