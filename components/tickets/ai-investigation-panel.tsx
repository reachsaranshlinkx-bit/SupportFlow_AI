'use client';

import * as React from 'react';
import Link from 'next/link';
import {
  Sparkles,
  ChevronRight,
  ShieldAlert,
  ShieldCheck,
  CheckCircle2,
  FileText,
  Wrench,
  User,
  ExternalLink,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { ScrollArea } from '@/components/ui/scroll-area';
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from '@/components/ui/accordion';
import { SupportTicketDetail } from '@/lib/demo/types';
import {
  formatCurrency,
  getTicketCategoryLabel,
} from '@/lib/demo/demo-helpers';

interface AiInvestigationPanelProps {
  ticket: SupportTicketDetail;
  onActionApprove?: () => void;
  isCollapsed?: boolean;
  onToggleCollapse?: () => void;
  className?: string;
}

/**
 * Reusable Customer & Commerce context section displaying factual order and customer data.
 */
function CommerceContextAccordionItem({
  customer,
  order,
}: {
  customer: SupportTicketDetail['customer'];
  order?: SupportTicketDetail['order'];
}) {
  return (
    <AccordionItem value="context" className="border-b border-border/60">
      <AccordionTrigger className="text-xs font-semibold py-2.5 hover:no-underline">
        <div className="flex items-center gap-2">
          <User className="h-3.5 w-3.5 text-muted-foreground" />
          <span>Customer & Commerce Context</span>
        </div>
      </AccordionTrigger>
      <AccordionContent className="space-y-3 pt-1 text-xs">
        {/* Customer facts */}
        <div className="rounded-lg bg-muted/40 p-2.5 space-y-1.5">
          <div className="flex items-center justify-between">
            <span className="font-semibold text-foreground">
              {customer.name}
            </span>
            <Badge variant="outline" className="text-[10px] font-mono">
              {customer.tier} Tier
            </Badge>
          </div>
          <div className="grid grid-cols-2 gap-1 text-[11px] text-muted-foreground">
            <div>
              Orders: <span className="font-medium text-foreground">{customer.lifetimeOrders}</span>
            </div>
            <div>
              Spend: <span className="font-medium text-foreground">{formatCurrency(customer.lifetimeSpendMinor, customer.currency)}</span>
            </div>
            {customer.memberSince && (
              <div className="col-span-2 text-[10px] text-muted-foreground pt-0.5">
                Member since: <span className="font-medium text-foreground">{customer.memberSince.split('T')[0]}</span>
              </div>
            )}
          </div>
        </div>

        {/* Order facts */}
        {order && (
          <div className="rounded-lg border border-border/60 p-2.5 space-y-2 bg-background/50">
            <div className="flex items-center justify-between text-xs">
              <span className="font-semibold font-mono text-primary">
                {order.orderNumber}
              </span>
              <Badge variant="secondary" className="text-[10px] uppercase font-mono">
                {order.status}
              </Badge>
            </div>

            <div className="text-[11px] space-y-0.5 text-muted-foreground">
              <div>
                Tracking: <span className="font-mono text-foreground">{order.trackingNumber}</span> ({order.carrier})
              </div>
              <div>
                Total: <span className="font-semibold text-foreground">{formatCurrency(order.totalMinor, order.currency)}</span>
              </div>
              {order.shippingAddress && (
                <div className="text-[10px] text-muted-foreground pt-0.5">
                  Ship to: <span className="font-medium text-foreground">{order.shippingAddress.name}</span> ({order.shippingAddress.city}, {order.shippingAddress.state})
                </div>
              )}
            </div>

            {/* Order Items */}
            <div className="pt-1 space-y-1.5 border-t border-border/40">
              <span className="text-[10px] uppercase font-mono tracking-wider text-muted-foreground block">
                Order Items ({order.items.length})
              </span>
              {order.items.map((item) => (
                <div
                  key={item.id ?? item.sku}
                  className="flex items-start justify-between gap-2 p-1.5 rounded bg-muted/30 text-[11px]"
                >
                  <div className="min-w-0">
                    <p className="font-medium text-foreground truncate">
                      {item.title}
                    </p>
                    <p className="text-[10px] text-muted-foreground">
                      {item.variant} • Qty {item.quantity}
                    </p>
                  </div>
                  <span className="font-mono font-medium shrink-0">
                    {formatCurrency(item.unitPriceMinor * item.quantity, order.currency)}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}
      </AccordionContent>
    </AccordionItem>
  );
}

export function AiInvestigationPanel({
  ticket,
  onActionApprove,
  isCollapsed = false,
  onToggleCollapse,
  className,
}: AiInvestigationPanelProps) {
  const [actionSimulated, setActionSimulated] = React.useState(false);
  const investigation = ticket.aiInvestigation;
  const isAvailable = investigation !== null;
  const proposedAction = investigation?.proposedAction;
  const order = ticket.order;
  const customer = ticket.customer;

  const confidencePct = isAvailable ? Math.round(investigation.confidenceScore * 100) : 0;
  const categoryLabel = isAvailable ? getTicketCategoryLabel(investigation.intent) : '';

  const handleSimulateAction = () => {
    if (!isAvailable || !proposedAction) return;
    setActionSimulated(true);
    if (onActionApprove) {
      onActionApprove();
    }
  };

  if (isCollapsed) {
    return (
      <aside
        className={cn(
          'flex flex-col items-center justify-between border-l bg-card/40 p-2 w-14 shrink-0 transition-all duration-200 select-none',
          className
        )}
      >
        <Button
          variant="ghost"
          size="icon"
          onClick={onToggleCollapse}
          className="h-9 w-9 text-muted-foreground hover:text-foreground"
          aria-label="Expand AI investigation panel"
          title="Expand AI investigation panel"
        >
          <ChevronRight className="h-4 w-4 rotate-180" />
        </Button>
        <div className="flex flex-col items-center gap-2 py-4">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-ai/15 text-ai">
            <Sparkles className="h-4 w-4" />
          </div>
          <span className="text-[10px] text-muted-foreground [writing-mode:vertical-lr] rotate-180 tracking-wider uppercase font-semibold">
            AI Investigation
          </span>
        </div>
        <div className="h-9" />
      </aside>
    );
  }

  return (
    <aside
      className={cn(
        'flex flex-col border-l bg-card/40 w-full md:w-80 lg:w-[380px] shrink-0 overflow-hidden select-none',
        className
      )}
    >
      {/* Panel Top Header */}
      <div className="flex items-center justify-between border-b px-4 py-3 bg-muted/20">
        <div className="flex items-center gap-2">
          <div className="flex h-6 w-6 items-center justify-center rounded-md bg-ai/15 text-ai">
            <Sparkles className="h-3.5 w-3.5" />
          </div>
          <h2 className="text-sm font-semibold text-foreground tracking-tight">
            AI Investigation
          </h2>
          {isAvailable ? (
            <Badge
              variant="outline"
              className="text-[10px] h-5 px-1.5 font-mono text-ai border-ai/30 bg-ai/10 font-semibold"
            >
              {confidencePct}% Confidence
            </Badge>
          ) : (
            <Badge
              variant="outline"
              className="text-[10px] h-5 px-1.5 font-mono text-muted-foreground border-border bg-muted/30"
            >
              Unavailable
            </Badge>
          )}
        </div>

        {onToggleCollapse && (
          <Button
            variant="ghost"
            size="icon"
            onClick={onToggleCollapse}
            className="h-8 w-8 text-muted-foreground hover:text-foreground hidden md:flex"
            aria-label="Collapse AI investigation panel"
            title="Collapse AI investigation panel"
          >
            <ChevronRight className="h-4 w-4" />
          </Button>
        )}
      </div>

      {/* Panel Sub-Banner */}
      {isAvailable ? (
        <div className="bg-muted/40 px-3.5 py-1.5 border-b text-[10px] text-muted-foreground text-center">
          <span className="font-semibold text-foreground">Demo Preview:</span> Grounded in synthetic store policies and order telemetry.
        </div>
      ) : (
        <div className="bg-muted/30 px-3.5 py-1.5 border-b text-[10px] text-muted-foreground text-center">
          <span className="font-semibold text-foreground">Live Ticket:</span> Autonomous AI investigation offline.
        </div>
      )}

      {/* Scrollable Content */}
      <ScrollArea className="flex-1 p-4">
        <div className="flex flex-col gap-4">
          {!isAvailable ? (
            /* Clear Neutral Unavailable State */
            <>
              <div className="rounded-xl border border-border/80 bg-card/80 p-5 space-y-2.5 text-center">
                <div className="flex h-10 w-10 items-center justify-center rounded-full bg-muted/60 mx-auto text-muted-foreground">
                  <Sparkles className="h-5 w-5 opacity-40" />
                </div>
                <div className="space-y-1.5">
                  <h3 className="text-xs font-semibold text-foreground">
                    AI Investigation Unavailable
                  </h3>
                  <p className="text-[11px] text-muted-foreground leading-relaxed">
                    AI investigation is not yet available for this ticket. No automated recommendation or policy evaluation has been generated.
                  </p>
                </div>
              </div>

              {/* Collapsible Customer & Commerce Context */}
              <Accordion type="multiple" defaultValue={['context']}>
                <CommerceContextAccordionItem customer={customer} order={order} />
              </Accordion>
            </>
          ) : (
            /* Active Demo Investigation Display */
            <>
              {/* Section 1: Classification & Urgency Card */}
              <div className="rounded-xl border border-border/80 bg-card/80 p-3.5 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-foreground">
                    Triage Classification
                  </span>
                  <Badge variant="outline" className="text-[10px] capitalize font-mono">
                    {investigation.sentiment} Sentiment
                  </Badge>
                </div>

                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div className="rounded-lg bg-muted/40 p-2">
                    <span className="text-[10px] uppercase font-mono text-muted-foreground block">
                      Detected Intent
                    </span>
                    <span className="font-semibold text-foreground text-xs mt-0.5 block truncate">
                      {categoryLabel}
                    </span>
                  </div>
                  <div className="rounded-lg bg-muted/40 p-2">
                    <span className="text-[10px] uppercase font-mono text-muted-foreground block">
                      Model Confidence
                    </span>
                    <span className="font-semibold text-primary text-xs mt-0.5 block">
                      {confidencePct}% (Grounded)
                    </span>
                  </div>
                </div>
              </div>

              {/* Section 2: Proposed Action & Approval Gate (High Importance) */}
              {proposedAction && (
                <div
                  className={cn(
                    'rounded-xl border p-4 space-y-3 transition-colors',
                    proposedAction.requiresSupervisorApproval
                      ? 'border-warning/40 bg-warning/5'
                      : 'border-primary/30 bg-primary/5'
                  )}
                >
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-1.5">
                      {proposedAction.requiresSupervisorApproval ? (
                        <ShieldAlert className="h-4 w-4 text-warning shrink-0" />
                      ) : (
                        <ShieldCheck className="h-4 w-4 text-success shrink-0" />
                      )}
                      <span className="text-xs font-semibold text-foreground">
                        Recommended Action
                      </span>
                    </div>
                    <Badge
                      variant={
                        proposedAction.requiresSupervisorApproval
                          ? 'warning'
                          : 'success'
                      }
                      className="text-[10px] uppercase font-mono"
                    >
                      {proposedAction.requiresSupervisorApproval
                        ? 'Supervisor Approval Req.'
                        : 'Autonomous Eligible'}
                    </Badge>
                  </div>

                  <div className="space-y-1 text-xs">
                    <div className="flex items-center justify-between font-medium text-foreground">
                      <span className="capitalize">
                        Action: {proposedAction.type.replace('_', ' ')}
                      </span>
                      {proposedAction.amountMinor !== undefined && proposedAction.amountMinor > 0 && (
                        <span className="font-mono font-bold text-primary">
                          {formatCurrency(proposedAction.amountMinor, proposedAction.currency)}
                        </span>
                      )}
                    </div>
                    <p className="text-[11px] text-muted-foreground leading-relaxed">
                      {proposedAction.rationale}
                    </p>
                  </div>

                  {/* Eligibility Rule Evaluation Block */}
                  <div className="rounded-lg border border-border/60 bg-background/80 p-2.5 text-[11px] space-y-1">
                    <div className="flex items-center gap-1 font-semibold text-foreground">
                      <CheckCircle2 className="h-3.5 w-3.5 text-success shrink-0" />
                      <span>{proposedAction.eligibilityCheck.ruleName}</span>
                    </div>
                    <p className="text-muted-foreground text-[10px]">
                      {proposedAction.eligibilityCheck.details}
                    </p>
                  </div>

                  {/* Action Simulator Button */}
                  <div className="pt-1">
                    {actionSimulated ? (
                      <div className="flex items-center justify-center gap-1.5 py-1.5 rounded-lg bg-success/15 border border-success/30 text-success text-xs font-medium">
                        <CheckCircle2 className="h-4 w-4" />
                        <span>Action Authorized & Logged (Demo)</span>
                      </div>
                    ) : (
                      <Button
                        size="sm"
                        onClick={handleSimulateAction}
                        className={cn(
                          'w-full text-xs h-8 font-medium gap-1.5',
                          proposedAction.requiresSupervisorApproval
                            ? 'bg-warning text-warning-foreground hover:bg-warning/90'
                            : 'bg-primary text-primary-foreground hover:bg-primary/90'
                        )}
                      >
                        <ShieldCheck className="h-3.5 w-3.5" />
                        {proposedAction.requiresSupervisorApproval
                          ? 'Sign Off as Supervisor (Demo)'
                          : 'Authorize Action (Demo)'}
                      </Button>
                    )}
                  </div>
                </div>
              )}

              {/* Collapsible Deep-Dive Sections */}
              <Accordion type="multiple" defaultValue={['context', 'citations', 'tools']}>
                {/* Section 3: Customer Profile & Order Context */}
                <CommerceContextAccordionItem customer={customer} order={order} />

                {/* Section 4: Policy Evidence Citations */}
                <AccordionItem value="citations" className="border-b border-border/60">
                  <AccordionTrigger className="text-xs font-semibold py-2.5 hover:no-underline">
                    <div className="flex items-center gap-2">
                      <FileText className="h-3.5 w-3.5 text-muted-foreground" />
                      <span>Policy Citations ({investigation.citations.length})</span>
                    </div>
                  </AccordionTrigger>
                  <AccordionContent className="space-y-2 pt-1 text-xs">
                    {investigation.citations.map((cite) => (
                      <div
                        key={cite.articleId}
                        className="rounded-lg border border-border/60 bg-muted/20 p-2.5 space-y-1.5"
                      >
                        <div className="flex items-center justify-between text-xs">
                          <Link
                            href={`/knowledge-base?article=${cite.articleId}`}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="font-semibold text-foreground hover:text-primary hover:underline truncate max-w-[220px] flex items-center gap-1 group"
                            title={`View ${cite.articleTitle} in Knowledge Base`}
                          >
                            <span className="truncate">{cite.articleTitle}</span>
                            <ExternalLink className="h-3 w-3 shrink-0 opacity-0 group-hover:opacity-100 transition-opacity text-primary" />
                          </Link>
                          <Badge variant="outline" className="text-[10px] text-primary border-primary/30 font-mono">
                            {Math.round(cite.relevanceScore * 100)}% match
                          </Badge>
                        </div>
                        <p className="text-[10px] font-mono text-muted-foreground">
                          {cite.section} (v{cite.version})
                        </p>
                        <blockquote className="border-l-2 border-primary/40 pl-2 text-[11px] text-muted-foreground italic leading-relaxed">
                          &ldquo;{cite.excerpt}&rdquo;
                        </blockquote>
                      </div>
                    ))}
                  </AccordionContent>
                </AccordionItem>

                {/* Section 5: Tool Execution Traces */}
                <AccordionItem value="tools" className="border-b border-border/60">
                  <AccordionTrigger className="text-xs font-semibold py-2.5 hover:no-underline">
                    <div className="flex items-center gap-2">
                      <Wrench className="h-3.5 w-3.5 text-muted-foreground" />
                      <span>Tool Execution Traces ({investigation.toolTraces.length})</span>
                    </div>
                  </AccordionTrigger>
                  <AccordionContent className="space-y-2 pt-1 text-xs">
                    {investigation.toolTraces.map((trace) => (
                      <div
                        key={trace.id}
                        className="rounded-lg border border-border/60 bg-background/70 p-2.5 space-y-1 text-xs"
                      >
                        <div className="flex items-center justify-between">
                          <span className="font-mono text-xs font-semibold text-foreground">
                            {trace.toolName}
                          </span>
                          <div className="flex items-center gap-1.5">
                            <span className="text-[10px] font-mono text-muted-foreground">
                              {trace.durationMs}ms
                            </span>
                            <Badge variant="success" className="text-[9px] h-3.5 px-1 uppercase font-mono">
                              {trace.status}
                            </Badge>
                          </div>
                        </div>
                        <p className="text-[10px] font-mono text-muted-foreground truncate">
                          in: {trace.inputSummary}
                        </p>
                        <p className="text-[11px] text-foreground/90 bg-muted/30 p-1.5 rounded text-[10px] leading-relaxed">
                          {trace.outputSummary}
                        </p>
                      </div>
                    ))}
                  </AccordionContent>
                </AccordionItem>
              </Accordion>
            </>
          )}
        </div>
      </ScrollArea>
    </aside>
  );
}
