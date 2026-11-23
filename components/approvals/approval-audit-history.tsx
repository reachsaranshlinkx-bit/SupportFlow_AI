'use client';

import * as React from 'react';
import Link from 'next/link';
import {
  ShieldCheck,
  XCircle,
  Clock,
  History,
  Info,
  ExternalLink,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardHeader } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { cn } from '@/lib/utils';
import { ApprovalAuditEntry } from './types';
import { formatCurrency } from '@/lib/demo/demo-helpers';

interface ApprovalAuditHistoryProps {
  entries: ApprovalAuditEntry[];
  className?: string;
}

export function ApprovalAuditHistory({
  entries,
  className,
}: ApprovalAuditHistoryProps) {
  if (entries.length === 0) {
    return (
      <div className={cn('flex h-full items-center justify-center p-8', className)}>
        <EmptyState
          icon={History}
          title="No Audit Records Yet"
          description="Supervisor review decisions made during this session will appear here with an immutable rationale and timestamp trail."
        />
      </div>
    );
  }

  return (
    <div className={cn('space-y-4 p-5 max-w-4xl mx-auto', className)}>
      {/* Notice Disclaimer */}
      <div className="rounded-lg border border-primary/20 bg-primary/5 p-3 text-xs text-muted-foreground flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Info className="h-4 w-4 text-primary shrink-0" />
          <span>
            Session Audit Log — All records are client-side simulated demonstrations for evaluation.
          </span>
        </div>
        <Badge variant="outline" className="text-[10px] font-mono uppercase bg-background/50">
          {entries.length} {entries.length === 1 ? 'Record' : 'Records'}
        </Badge>
      </div>

      {/* Audit Entries List */}
      <div className="space-y-3">
        {entries.map((entry) => (
          <Card key={entry.id} className="border-border/70 overflow-hidden shadow-xs">
            <CardHeader className="py-3 px-4 bg-muted/20 border-b border-border/40 flex flex-row items-center justify-between space-y-0">
              <div className="flex items-center gap-2">
                {entry.decision === 'approved' ? (
                  <Badge variant="success" className="text-[10px] font-mono uppercase flex items-center gap-1">
                    <ShieldCheck className="h-3 w-3" />
                    Approved
                  </Badge>
                ) : (
                  <Badge variant="destructive" className="text-[10px] font-mono uppercase flex items-center gap-1">
                    <XCircle className="h-3 w-3" />
                    Rejected
                  </Badge>
                )}

                <Link
                  href={`/tickets/${entry.ticketId}`}
                  className="font-mono text-xs font-bold text-foreground hover:text-primary flex items-center gap-1"
                >
                  <span>{entry.ticketDisplayId}</span>
                  <ExternalLink className="h-3 w-3 text-muted-foreground" />
                </Link>

                <span className="text-muted-foreground/60 text-xs">•</span>
                <span className="text-xs text-muted-foreground capitalize">
                  {entry.actionType.replace('_', ' ')}
                </span>
                {entry.amountMinor !== undefined && entry.amountMinor > 0 && (
                  <span className="font-mono text-xs font-semibold text-primary">
                    ({formatCurrency(entry.amountMinor, entry.currency)})
                  </span>
                )}
              </div>

              <div className="flex items-center gap-1 text-[11px] font-mono text-muted-foreground">
                <Clock className="h-3 w-3" />
                <span>{new Date(entry.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</span>
              </div>
            </CardHeader>

            <CardContent className="py-3 px-4 text-xs space-y-2">
              <div>
                <span className="text-[10px] font-mono text-muted-foreground uppercase tracking-wider block">
                  Supervisor Rationale:
                </span>
                <p className="text-foreground/90 font-medium leading-relaxed italic bg-muted/30 p-2.5 rounded-md mt-1">
                  &ldquo;{entry.rationale}&rdquo;
                </p>
              </div>

              <div className="flex flex-wrap items-center justify-between text-[11px] text-muted-foreground pt-1 border-t border-border/40">
                <div>
                  Actor: <strong className="text-foreground">{entry.actor}</strong> ({entry.actorRole})
                </div>
                <div>
                  Evaluated Rule: <span className="font-mono text-foreground">{entry.ruleName}</span>
                </div>
              </div>
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}
