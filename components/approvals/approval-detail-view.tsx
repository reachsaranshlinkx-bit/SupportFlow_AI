'use client';

import * as React from 'react';
import Link from 'next/link';
import {
  ShieldAlert,
  ShieldCheck,
  XCircle,
  FileText,
  CheckCircle2,
  ExternalLink,
  Package,
  RotateCcw,
  AlertTriangle,
  Info,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Textarea } from '@/components/ui/textarea';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import { ScrollArea } from '@/components/ui/scroll-area';
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from '@/components/ui/accordion';
import { ApprovalItemState, ApprovalDecisionType } from './types';
import {
  formatCurrency,
  formatSlaRemaining,
  getTicketCategoryLabel,
} from '@/lib/demo/demo-helpers';

interface ApprovalDetailViewProps {
  item: ApprovalItemState;
  onDecisionSubmit: (
    ticketId: string,
    decision: ApprovalDecisionType,
    rationale: string
  ) => void;
  onResetDecision?: (ticketId: string) => void;
  className?: string;
}

export function ApprovalDetailView({
  item,
  onDecisionSubmit,
  onResetDecision,
  className,
}: ApprovalDetailViewProps) {
  const { ticket, decisionStatus, decisionRationale, decisionTimestamp, decidedBy } = item;
  const investigation = ticket.aiInvestigation;
  const proposedAction = investigation?.proposedAction;
  const order = ticket.order;
  const customer = ticket.customer;

  // Decision form state
  const [selectedDecision, setSelectedDecision] = React.useState<ApprovalDecisionType>('approved');
  const [rationale, setRationale] = React.useState('');
  const [acknowledged, setAcknowledged] = React.useState(false);
  const [validationError, setValidationError] = React.useState<string | null>(null);

  if (!investigation || !proposedAction) {
    return (
      <div className={cn('flex flex-col h-full items-center justify-center p-6 text-center text-muted-foreground', className)}>
        <p className="text-sm">No action requiring approval found for this ticket.</p>
      </div>
    );
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();

    if (!rationale.trim() || rationale.trim().length < 10) {
      setValidationError('Please provide a meaningful supervisor rationale of at least 10 characters.');
      return;
    }

    if (!acknowledged) {
      setValidationError('You must acknowledge that this decision complies with authorization policy.');
      return;
    }

    setValidationError(null);
    onDecisionSubmit(ticket.id, selectedDecision, rationale.trim());
  };

  const slaInfo = formatSlaRemaining(ticket.slaRemainingMinutes);
  const categoryLabel = getTicketCategoryLabel(ticket.category);

  return (
    <div className={cn('flex flex-col h-full bg-card/60 overflow-hidden', className)}>
      {/* Top Header */}
      <div className="border-b bg-muted/30 px-5 py-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1 max-w-xl">
            <div className="flex items-center gap-2 text-xs">
              <span className="font-mono font-bold text-foreground">
                {ticket.displayId}
              </span>
              <span className="text-muted-foreground/60">•</span>
              <span className="text-muted-foreground">{categoryLabel}</span>
              {order && (
                <>
                  <span className="text-muted-foreground/60">•</span>
                  <span className="font-mono text-primary font-medium">
                    {order.orderNumber}
                  </span>
                </>
              )}
            </div>

            <h2 className="text-base font-semibold text-foreground leading-snug">
              {ticket.subject}
            </h2>

            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <span>Customer: <strong className="text-foreground">{customer.name}</strong> ({customer.tier} Tier)</span>
              <span>•</span>
              <span>SLA: <strong className={slaInfo.isBreached ? 'text-destructive' : slaInfo.isWarning ? 'text-warning' : 'text-foreground'}>{slaInfo.label}</strong></span>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <Button asChild variant="outline" size="sm" className="h-8 text-xs gap-1.5">
              <Link href={`/tickets/${ticket.id}`} target="_blank" rel="noopener noreferrer">
                <span>Open in Workspace</span>
                <ExternalLink className="h-3.5 w-3.5 text-muted-foreground" />
              </Link>
            </Button>
          </div>
        </div>
      </div>

      {/* Main Scrollable Content */}
      <ScrollArea className="flex-1 p-5">
        <div className="space-y-5 max-w-3xl mx-auto">
          {/* Decision Status Banner (if decided) */}
          {decisionStatus !== 'pending_review' && (
            <div
              className={cn(
                'rounded-lg border p-4 space-y-2',
                decisionStatus === 'approved'
                  ? 'border-success/40 bg-success/10 text-success'
                  : 'border-destructive/40 bg-destructive/10 text-destructive'
              )}
            >
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 font-semibold text-sm">
                  {decisionStatus === 'approved' ? (
                    <ShieldCheck className="h-5 w-5" />
                  ) : (
                    <XCircle className="h-5 w-5" />
                  )}
                  <span>
                    Action {decisionStatus === 'approved' ? 'Authorized & Approved' : 'Rejected by Supervisor'}
                  </span>
                </div>
                <Badge variant="outline" className="text-[10px] font-mono uppercase bg-background/50">
                  Simulated Session Record
                </Badge>
              </div>

              <div className="text-xs text-foreground/90 bg-background/60 p-3 rounded-md space-y-1">
                <p>
                  <strong>Supervisor Rationale:</strong> &ldquo;{decisionRationale}&rdquo;
                </p>
                <div className="text-[11px] text-muted-foreground pt-1 flex items-center justify-between border-t border-border/40">
                  <span>Decided by: {decidedBy || 'Alex Rivera (Ops Supervisor)'}</span>
                  <span>{decisionTimestamp || new Date().toISOString()}</span>
                </div>
              </div>

              {onResetDecision && (
                <div className="pt-1 flex justify-end">
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => onResetDecision(ticket.id)}
                    className="h-7 text-xs text-muted-foreground hover:text-foreground gap-1"
                  >
                    <RotateCcw className="h-3 w-3" />
                    <span>Reset Decision (Test Sandbox)</span>
                  </Button>
                </div>
              )}
            </div>
          )}

          {/* Section 1: Proposed Action Summary Card */}
          <div className="rounded-xl border border-warning/40 bg-warning/5 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-warning" />
                <h3 className="text-sm font-semibold text-foreground">
                  Proposed Autonomous Action Requiring Sign-Off
                </h3>
              </div>
              <Badge variant="outline" className="text-[10px] font-mono border-warning/40 text-warning uppercase">
                Supervisor Authorization Gated
              </Badge>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
              <div className="rounded-lg bg-card/80 p-3 border space-y-1">
                <span className="text-muted-foreground text-[11px]">Proposed Operation:</span>
                <p className="font-semibold text-foreground capitalize text-sm">
                  {proposedAction.type.replace('_', ' ')}
                </p>
                {proposedAction.amountMinor !== undefined && proposedAction.amountMinor > 0 && (
                  <p className="font-mono font-bold text-primary text-base">
                    {formatCurrency(proposedAction.amountMinor, proposedAction.currency)}
                  </p>
                )}
              </div>

              <div className="rounded-lg bg-card/80 p-3 border space-y-1">
                <span className="text-muted-foreground text-[11px]">Eligibility Rule Evaluation:</span>
                <div className="flex items-center gap-1.5 font-semibold text-foreground">
                  <CheckCircle2 className="h-3.5 w-3.5 text-success" />
                  <span>{proposedAction.eligibilityCheck.ruleName}</span>
                </div>
                <p className="text-[11px] text-muted-foreground leading-relaxed">
                  {proposedAction.eligibilityCheck.details}
                </p>
              </div>
            </div>

            <div className="text-xs text-muted-foreground bg-card/60 p-3 rounded-lg border">
              <strong className="text-foreground">AI System Rationale:</strong> {proposedAction.rationale}
            </div>
          </div>

          {/* Section 2: Grounded Policy Evidence Citations */}
          <div className="rounded-xl border bg-card p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <FileText className="h-4 w-4 text-primary" />
                <h3 className="text-sm font-semibold text-foreground">
                  Grounded Policy Citations ({investigation.citations.length})
                </h3>
              </div>
              <span className="text-[11px] font-mono text-muted-foreground">
                Verified against active store terms
              </span>
            </div>

            <div className="space-y-2.5">
              {investigation.citations.map((cite) => (
                <div
                  key={cite.articleId}
                  className="rounded-lg border border-border/80 bg-muted/20 p-3 space-y-1.5 text-xs"
                >
                  <div className="flex items-center justify-between">
                    <Link
                      href={`/knowledge-base?article=${cite.articleId}`}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="font-semibold text-foreground hover:text-primary hover:underline flex items-center gap-1.5 group"
                      title={`View ${cite.articleTitle} in Knowledge Base`}
                    >
                      <span>{cite.articleTitle}</span>
                      <ExternalLink className="h-3.5 w-3.5 shrink-0 opacity-0 group-hover:opacity-100 transition-opacity text-primary" />
                    </Link>
                    <Badge variant="outline" className="text-[10px] text-primary border-primary/30 font-mono">
                      {Math.round(cite.relevanceScore * 100)}% match
                    </Badge>
                  </div>
                  <div className="text-[10px] font-mono text-muted-foreground">
                    Section {cite.section} (Version {cite.version})
                  </div>
                  <blockquote className="border-l-2 border-primary/40 pl-2.5 text-[11px] text-muted-foreground italic leading-relaxed">
                    &ldquo;{cite.excerpt}&rdquo;
                  </blockquote>
                </div>
              ))}
            </div>
          </div>

          {/* Section 3: Customer & Order Context Accordion */}
          <Accordion type="single" collapsible defaultValue="context" className="rounded-xl border bg-card px-4">
            <AccordionItem value="context" className="border-b-0">
              <AccordionTrigger className="text-xs font-semibold py-3 hover:no-underline">
                <div className="flex items-center gap-2">
                  <Package className="h-3.5 w-3.5 text-muted-foreground" />
                  <span>Order Items & Customer Profile Details</span>
                </div>
              </AccordionTrigger>
              <AccordionContent className="space-y-3 pt-1 pb-3 text-xs">
                {order && (
                  <div className="rounded-lg border p-3 space-y-2 bg-muted/10">
                    <div className="flex items-center justify-between">
                      <span className="font-mono font-bold text-primary">{order.orderNumber}</span>
                      <Badge variant="secondary" className="text-[10px] uppercase font-mono">
                        {order.status}
                      </Badge>
                    </div>
                    <div className="grid grid-cols-2 gap-2 text-[11px] text-muted-foreground">
                      <div>Carrier: <span className="font-medium text-foreground">{order.carrier}</span></div>
                      <div>Tracking: <span className="font-mono text-foreground">{order.trackingNumber}</span></div>
                      <div>Total: <span className="font-bold text-foreground">{formatCurrency(order.totalMinor, order.currency)}</span></div>
                      <div>Ordered: <span className="font-mono text-foreground">{order.orderDate.split('T')[0]}</span></div>
                    </div>

                    <div className="pt-2 border-t border-border/40 space-y-1">
                      <span className="text-[10px] uppercase tracking-wider font-mono text-muted-foreground block">
                        Line Items:
                      </span>
                      {order.items.map((item) => (
                        <div key={item.id ?? item.sku} className="flex items-center justify-between text-[11px] py-1 border-b border-border/20 last:border-b-0">
                          <div>
                            <span className="font-medium text-foreground">{item.title}</span>
                            <span className="text-muted-foreground ml-1.5">({item.variant})</span>
                          </div>
                          <span className="font-mono font-medium">
                            {formatCurrency(item.unitPriceMinor * item.quantity, order.currency)}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Tool audit traces */}
                <div className="space-y-1.5 pt-1">
                  <span className="text-[10px] uppercase tracking-wider font-mono text-muted-foreground block">
                    Execution Traces ({investigation.toolTraces.length}):
                  </span>
                  {investigation.toolTraces.map((trace) => (
                    <div key={trace.id} className="rounded border bg-background/60 p-2 text-[11px] space-y-0.5">
                      <div className="flex items-center justify-between">
                        <span className="font-mono font-semibold text-foreground">{trace.toolName}</span>
                        <span className="font-mono text-[10px] text-muted-foreground">{trace.durationMs}ms</span>
                      </div>
                      <p className="text-[10px] text-muted-foreground truncate">in: {trace.inputSummary}</p>
                      <p className="text-[10px] text-foreground/80">out: {trace.outputSummary}</p>
                    </div>
                  ))}
                </div>
              </AccordionContent>
            </AccordionItem>
          </Accordion>

          {/* Section 4: Interactive Human Decision Form */}
          {decisionStatus === 'pending_review' ? (
            <form onSubmit={handleSubmit} className="rounded-xl border bg-card p-5 space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <h3 className="text-sm font-semibold text-foreground">
                    Supervisor Decision Authorization
                  </h3>
                  <p className="text-xs text-muted-foreground">
                    Record your formal supervisor sign-off or denial.
                  </p>
                </div>
                <Badge variant="outline" className="text-[10px] font-mono uppercase border-warning/40 text-warning">
                  Required Action
                </Badge>
              </div>

              {/* Decision Choice Radio Cards */}
              <div className="grid grid-cols-2 gap-3">
                <button
                  type="button"
                  onClick={() => setSelectedDecision('approved')}
                  className={cn(
                    'flex items-center gap-2.5 p-3 rounded-lg border text-left transition-all',
                    selectedDecision === 'approved'
                      ? 'border-success bg-success/10 text-success'
                      : 'border-border/60 hover:bg-accent/40 text-muted-foreground'
                  )}
                >
                  <ShieldCheck className="h-4 w-4 shrink-0" />
                  <div>
                    <p className="text-xs font-semibold text-foreground">Approve Action</p>
                    <p className="text-[10px] text-muted-foreground">Authorize fulfillment of replacement/refund</p>
                  </div>
                </button>

                <button
                  type="button"
                  onClick={() => setSelectedDecision('rejected')}
                  className={cn(
                    'flex items-center gap-2.5 p-3 rounded-lg border text-left transition-all',
                    selectedDecision === 'rejected'
                      ? 'border-destructive bg-destructive/10 text-destructive'
                      : 'border-border/60 hover:bg-accent/40 text-muted-foreground'
                  )}
                >
                  <XCircle className="h-4 w-4 shrink-0" />
                  <div>
                    <p className="text-xs font-semibold text-foreground">Reject Action</p>
                    <p className="text-[10px] text-muted-foreground">Deny proposal and request re-triage</p>
                  </div>
                </button>
              </div>

              {/* Supervisor Rationale Input */}
              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-xs">
                  <Label htmlFor="supervisor-rationale" className="font-medium text-foreground">
                    Supervisor Justification & Audit Rationale <span className="text-destructive">*</span>
                  </Label>
                  <span className="text-[10px] text-muted-foreground font-mono">
                    {rationale.length}/10 chars min
                  </span>
                </div>
                <Textarea
                  id="supervisor-rationale"
                  value={rationale}
                  onChange={(e) => {
                    setRationale(e.target.value);
                    if (validationError) setValidationError(null);
                  }}
                  placeholder={
                    selectedDecision === 'approved'
                      ? 'Example: Verified photo damage and confirmed replacement inventory in stock per Damaged Goods Policy §3.2...'
                      : 'Example: Denied replacement due to insufficient proof or customer abuse flags; request operator contact carrier...'
                  }
                  className="min-h-[85px] text-xs resize-y"
                />
              </div>

              {/* Policy Compliance Acknowledgment Checkbox */}
              <div className="flex items-start gap-2 pt-1">
                <Checkbox
                  id="policy-ack"
                  checked={acknowledged}
                  onCheckedChange={(checked) => {
                    setAcknowledged(!!checked);
                    if (validationError) setValidationError(null);
                  }}
                />
                <Label htmlFor="policy-ack" className="text-xs text-muted-foreground font-normal leading-snug cursor-pointer">
                  I confirm that I have reviewed the customer timeline, verified policy terms, and authorize this decision within supervisor delegation limits.
                </Label>
              </div>

              {/* Validation Error Message */}
              {validationError && (
                <div className="rounded-md bg-destructive/10 border border-destructive/30 p-2.5 text-xs text-destructive flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4 shrink-0" />
                  <span>{validationError}</span>
                </div>
              )}

              {/* Action Buttons */}
              <div className="pt-2 flex items-center justify-between border-t border-border/40">
                <span className="text-[11px] text-muted-foreground italic flex items-center gap-1">
                  <Info className="h-3 w-3" />
                  Simulated session decision only — no external APIs called.
                </span>

                <Button
                  type="submit"
                  size="sm"
                  className={cn(
                    'text-xs font-semibold gap-1.5 h-8',
                    selectedDecision === 'approved'
                      ? 'bg-success text-success-foreground hover:bg-success/90'
                      : 'bg-destructive text-destructive-foreground hover:bg-destructive/90'
                  )}
                >
                  {selectedDecision === 'approved' ? (
                    <>
                      <ShieldCheck className="h-3.5 w-3.5" />
                      <span>Confirm Approval (Simulated)</span>
                    </>
                  ) : (
                    <>
                      <XCircle className="h-3.5 w-3.5" />
                      <span>Confirm Rejection (Simulated)</span>
                    </>
                  )}
                </Button>
              </div>
            </form>
          ) : (
            <div className="rounded-xl border bg-muted/20 p-4 text-center text-xs text-muted-foreground">
              <span>Decision submitted. Duplicate modifications are locked for this item.</span>
            </div>
          )}
        </div>
      </ScrollArea>
    </div>
  );
}
