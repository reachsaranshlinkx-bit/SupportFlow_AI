'use client';

import * as React from 'react';
import {
  CheckCircle2,
  ChevronRight,
  FileText,
  ShieldAlert,
  Sparkles,
  User,
  Wrench,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ScrollArea } from '@/components/ui/scroll-area';
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from '@/components/ui/accordion';
import type { SupportTicketDetail } from '@/lib/demo/types';
import { formatCurrency, getTicketCategoryLabel } from '@/lib/demo/demo-helpers';

interface DemoAiInvestigationPanelProps {
  ticket: SupportTicketDetail;
  onActionApprove?: () => void;
  isCollapsed?: boolean;
  onToggleCollapse?: () => void;
  className?: string;
}

export function DemoAiInvestigationPanel({
  ticket,
  onActionApprove,
  isCollapsed = false,
  onToggleCollapse,
  className,
}: DemoAiInvestigationPanelProps) {
  if (isCollapsed) {
    return (
      <aside
        className={cn(
          'flex w-14 shrink-0 flex-col items-center border-l bg-card/50 py-3 transition-all',
          className
        )}
      >
        <Button
          variant="ghost"
          size="icon"
          onClick={onToggleCollapse}
          aria-label="Expand AI Investigation Panel"
          className="h-8 w-8"
        >
          <Sparkles className="h-4 w-4 text-primary" />
        </Button>
      </aside>
    );
  }

  return (
    <aside
      className={cn(
        'flex h-full w-full shrink-0 flex-col overflow-hidden border-l bg-card/50 md:w-80 lg:w-[380px]',
        className
      )}
    >
      <div className="flex items-center justify-between border-b px-4 py-3">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-primary" />
          <span className="text-sm font-semibold">AI Investigation</span>
          <Badge variant="outline" className="text-[10px] font-mono uppercase">
            Demo
          </Badge>
        </div>
        {onToggleCollapse && (
          <Button
            variant="ghost"
            size="icon"
            onClick={onToggleCollapse}
            aria-label="Collapse AI Investigation Panel"
            className="h-7 w-7"
          >
            <ChevronRight className="h-4 w-4" />
          </Button>
        )}
      </div>

      <ScrollArea className="flex-1 px-4">
        <div className="mt-3 rounded-lg border border-warning/30 bg-warning/5 p-2.5 text-[11px] text-muted-foreground">
          <span className="font-semibold text-foreground">Demo Preview:</span>{' '}
          Grounded in synthetic store policies and order telemetry.
        </div>

        <Accordion
          type="multiple"
          defaultValue={['triage', 'context', 'recommendation']}
          className="py-2"
        >
          <AccordionItem value="triage" className="border-b border-border/60">
            <AccordionTrigger className="py-2.5 text-xs font-semibold hover:no-underline">
              <div className="flex items-center gap-2">
                <ShieldAlert className="h-3.5 w-3.5 text-primary" />
                <span>Triage Classification</span>
              </div>
            </AccordionTrigger>
            <AccordionContent className="space-y-2 pt-1 text-xs">
              <div className="rounded-lg bg-muted/40 p-2.5 space-y-1">
                <p className="text-[11px] font-medium text-muted-foreground">
                  Detected Intent
                </p>
                <p className="font-medium text-foreground">
                  {getTicketCategoryLabel(ticket.category)} · {ticket.priority} priority
                </p>
              </div>
            </AccordionContent>
          </AccordionItem>

          <AccordionItem value="context" className="border-b border-border/60">
            <AccordionTrigger className="py-2.5 text-xs font-semibold hover:no-underline">
              <div className="flex items-center gap-2">
                <User className="h-3.5 w-3.5 text-muted-foreground" />
                <span>Customer & Commerce Context</span>
              </div>
            </AccordionTrigger>
            <AccordionContent className="space-y-2 pt-1 text-xs">
              <div className="rounded-lg bg-muted/40 p-2.5 space-y-1">
                <p className="font-medium">{ticket.customer.name}</p>
                <p className="text-muted-foreground">{ticket.customer.email}</p>
              </div>
              {ticket.order && (
                <div className="rounded-lg bg-muted/40 p-2.5 space-y-1">
                  <p className="font-medium">Order {ticket.order.orderNumber}</p>
                  <p className="text-muted-foreground">
                    Total: {formatCurrency(ticket.order.totalMinor, ticket.order.currency)} ·{' '}
                    {ticket.order.status}
                  </p>
                </div>
              )}
            </AccordionContent>
          </AccordionItem>

          <AccordionItem value="recommendation" className="border-b-0">
            <AccordionTrigger className="py-2.5 text-xs font-semibold hover:no-underline">
              <div className="flex items-center gap-2">
                <Wrench className="h-3.5 w-3.5 text-primary" />
                <span>Simulated Recommendation (Demo)</span>
              </div>
            </AccordionTrigger>
            <AccordionContent className="space-y-2.5 pt-1 text-xs">
              <div className="rounded-lg border bg-background/60 p-2.5 space-y-1.5">
                <p className="flex items-center gap-1.5 font-medium text-foreground">
                  <FileText className="h-3.5 w-3.5 text-primary" />
                  Demo Policy Citation: Standard Return & Replacement Policy
                </p>
                <p className="text-muted-foreground">
                  Verify order eligibility and issue a simulated replacement or refund in demo mode.
                </p>
              </div>
              {ticket.aiInvestigation?.proposedAction?.status === 'approved' ? (
                <div className="flex items-center justify-center gap-1.5 rounded-md border border-emerald-500/40 bg-emerald-500/10 py-1.5 text-xs font-medium text-emerald-400">
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  <span>Action Approved (Demo)</span>
                </div>
              ) : (
                onActionApprove && (
                  <Button
                    type="button"
                    size="sm"
                    onClick={onActionApprove}
                    className="w-full text-xs"
                  >
                    <CheckCircle2 className="mr-1.5 h-3.5 w-3.5" />
                    Simulate Action Approval (Demo)
                  </Button>
                )
              )}
            </AccordionContent>
          </AccordionItem>
        </Accordion>
      </ScrollArea>
    </aside>
  );
}
