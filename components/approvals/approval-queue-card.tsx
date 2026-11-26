'use client';

import * as React from 'react';
import {
  ShieldAlert,
  ShieldCheck,
  XCircle,
  Clock,
  AlertCircle,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Badge } from '@/components/ui/badge';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { ApprovalItemState } from './types';
import {
  formatCurrency,
  formatSlaRemaining,
  getTicketCategoryLabel,
} from '@/lib/demo/demo-helpers';

interface ApprovalQueueCardProps {
  item: ApprovalItemState;
  isSelected: boolean;
  onSelect: () => void;
  className?: string;
}

export function ApprovalQueueCard({
  item,
  isSelected,
  onSelect,
  className,
}: ApprovalQueueCardProps) {
  const { ticket, decisionStatus } = item;
  const action = ticket.aiInvestigation?.proposedAction;
  if (!action) return null;
  const slaInfo = formatSlaRemaining(ticket.slaRemainingMinutes);
  const categoryLabel = getTicketCategoryLabel(ticket.category);

  // Derive risk reason from ticket fixture
  const getRiskLabel = () => {
    if (ticket.id === 'tkt_1042') return 'Value > $100 Auto Threshold';
    if (ticket.id === 'tkt_1041') return 'Stalled Transit · $249.00 Value';
    if (ticket.id === 'tkt_1037') return 'Warranty Value > $150 Threshold';
    return 'Policy Exception Threshold';
  };

  return (
    <button
      type="button"
      onClick={onSelect}
      data-selected={isSelected}
      className={cn(
        'group relative flex w-full flex-col gap-2.5 rounded-lg border p-3.5 text-left transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary',
        isSelected
          ? 'border-primary/50 bg-primary/5 shadow-sm'
          : 'border-border/60 bg-card hover:border-border hover:bg-accent/40',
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

      {/* Header: Ticket Display ID, Action Type Badge, and Decision Status */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 font-mono text-xs font-bold text-foreground">
          <span>{ticket.displayId}</span>
          <span className="text-muted-foreground/60">•</span>
          <span className="text-[11px] font-normal text-muted-foreground capitalize">
            {categoryLabel}
          </span>
        </div>

        {decisionStatus === 'pending_review' ? (
          <Badge
            variant="warning"
            className="text-[10px] h-4.5 px-1.5 font-normal flex items-center gap-1"
          >
            <Clock className="h-2.5 w-2.5" />
            Pending Review
          </Badge>
        ) : decisionStatus === 'approved' ? (
          <Badge
            variant="success"
            className="text-[10px] h-4.5 px-1.5 font-normal flex items-center gap-1"
          >
            <ShieldCheck className="h-2.5 w-2.5" />
            Approved
          </Badge>
        ) : (
          <Badge
            variant="destructive"
            className="text-[10px] h-4.5 px-1.5 font-normal flex items-center gap-1"
          >
            <XCircle className="h-2.5 w-2.5" />
            Rejected
          </Badge>
        )}
      </div>

      {/* Customer and Order Snapshot */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 truncate">
          <Avatar className="h-5 w-5 shrink-0">
            <AvatarFallback className="bg-primary/10 text-primary text-[9px] font-semibold">
              {ticket.customer.avatar}
            </AvatarFallback>
          </Avatar>
          <span className="truncate text-xs font-medium text-foreground">
            {ticket.customer.name}
          </span>
          <Badge variant="outline" className="text-[9px] font-mono px-1 py-0 h-3.5">
            {ticket.customer.tier}
          </Badge>
        </div>

        {ticket.order && (
          <span className="font-mono text-[11px] text-muted-foreground shrink-0">
            {ticket.order.orderNumber}
          </span>
        )}
      </div>

      {/* Proposed Action Overview Box */}
      <div className="rounded-md bg-muted/40 p-2 text-xs space-y-1 border border-border/40">
        <div className="flex items-center justify-between">
          <span className="font-semibold text-foreground capitalize">
            Action: {action.type.replace('_', ' ')}
          </span>
          {action.amountMinor !== undefined && action.amountMinor > 0 && (
            <span className="font-mono font-bold text-primary">
              {formatCurrency(action.amountMinor, action.currency)}
            </span>
          )}
        </div>
        <p className="text-[11px] text-muted-foreground line-clamp-2 leading-relaxed">
          {action.rationale}
        </p>
      </div>

      {/* Footer: Risk Warning & SLA Countdown */}
      <div className="flex items-center justify-between pt-1 border-t border-border/40 text-[10px] text-muted-foreground">
        <div className="flex items-center gap-1 text-warning font-medium">
          <ShieldAlert className="h-3 w-3 shrink-0" />
          <span className="truncate max-w-[160px]">{getRiskLabel()}</span>
        </div>

        <div className="flex items-center gap-1 font-mono">
          {slaInfo.isBreached ? (
            <AlertCircle className="h-3 w-3 text-destructive" />
          ) : (
            <Clock className="h-3 w-3 text-muted-foreground" />
          )}
          <span
            className={cn(
              slaInfo.isBreached
                ? 'text-destructive font-semibold'
                : slaInfo.isWarning
                  ? 'text-warning font-semibold'
                  : 'text-muted-foreground'
            )}
          >
            {slaInfo.label}
          </span>
        </div>
      </div>
    </button>
  );
}
