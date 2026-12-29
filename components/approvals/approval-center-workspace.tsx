'use client';

import * as React from 'react';
import Link from 'next/link';
import {
  ShieldAlert,
  ShieldCheck,
  XCircle,
  Clock,
  Search,
  History,
  Inbox,
  ArrowRight,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { PageHeader } from '@/components/layout/page-header';
import { StatCard } from '@/components/layout/stat-card';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import { EmptyState } from '@/components/ui/empty-state';
import {
  ApprovalItemState,
  ApprovalAuditEntry,
  ApprovalDecisionType,
  ApprovalFilterTab,
} from './types';
import { ApprovalQueueCard } from './approval-queue-card';
import { ApprovalDetailView } from './approval-detail-view';
import { ApprovalAuditHistory } from './approval-audit-history';
import {
  getDashboardMetrics,
  formatCurrency,
} from '@/lib/demo/demo-helpers';

export function ApprovalCenterWorkspace() {
  // Get the 3 fixture tickets that require supervisor approval
  const initialTickets = React.useMemo(() => {
    return getDashboardMetrics().approvalPendingTickets;
  }, []);

  // Map initial items state
  const [items, setItems] = React.useState<Record<string, ApprovalItemState>>(() => {
    const map: Record<string, ApprovalItemState> = {};
    initialTickets.forEach((t) => {
      map[t.id] = {
        ticket: t,
        decisionStatus: 'pending_review',
      };
    });
    return map;
  });

  // Simulated audit log entries
  const [auditLog, setAuditLog] = React.useState<ApprovalAuditEntry[]>([]);

  // Active filter tab
  const [activeTab, setActiveTab] = React.useState<ApprovalFilterTab>('pending');

  // Search filter
  const [searchQuery, setSearchQuery] = React.useState('');

  // Selected ticket ID
  const [selectedTicketId, setSelectedTicketId] = React.useState<string>(() => {
    return initialTickets.length > 0 ? initialTickets[0].id : '';
  });

  // Derived counts
  const itemsList = React.useMemo(() => Object.values(items), [items]);
  const pendingCount = itemsList.filter((i) => i.decisionStatus === 'pending_review').length;
  const approvedCount = itemsList.filter((i) => i.decisionStatus === 'approved').length;
  const rejectedCount = itemsList.filter((i) => i.decisionStatus === 'rejected').length;

  // Total financial value under review across all 3 fixture actions
  const totalReviewValueMinor = React.useMemo(() => {
    return itemsList.reduce((acc, item) => {
      return acc + (item.ticket.aiInvestigation?.proposedAction.amountMinor || 0);
    }, 0);
  }, [itemsList]);

  // Filtered queue items
  const filteredItems = React.useMemo(() => {
    const query = searchQuery.trim().toLowerCase();

    return itemsList.filter((item) => {
      // Tab filter
      if (activeTab === 'pending' && item.decisionStatus !== 'pending_review') {
        return false;
      }
      if (activeTab === 'approved' && item.decisionStatus !== 'approved') {
        return false;
      }
      if (activeTab === 'rejected' && item.decisionStatus !== 'rejected') {
        return false;
      }

      // Search query
      if (query) {
        const matchId = item.ticket.id.toLowerCase().includes(query);
        const matchDisplayId = item.ticket.displayId.toLowerCase().includes(query);
        const matchCustomer = item.ticket.customer.name.toLowerCase().includes(query);
        const matchSubject = item.ticket.subject.toLowerCase().includes(query);
        if (!matchId && !matchDisplayId && !matchCustomer && !matchSubject) {
          return false;
        }
      }

      return true;
    });
  }, [itemsList, activeTab, searchQuery]);

  // Active selected item
  const activeItem = React.useMemo(() => {
    if (items[selectedTicketId]) {
      return items[selectedTicketId];
    }
    return filteredItems.length > 0 ? filteredItems[0] : itemsList[0];
  }, [items, selectedTicketId, filteredItems, itemsList]);

  // Decision submit handler
  const handleDecisionSubmit = (
    ticketId: string,
    decision: ApprovalDecisionType,
    rationale: string
  ) => {
    const current = items[ticketId];
    if (!current) return;

    const action = current.ticket.aiInvestigation?.proposedAction;
    if (!action) return;
    const timestamp = new Date().toISOString();
    const actor = 'Alex Rivera';
    const actorRole = 'Customer Operations Supervisor';

    // Update item decision status
    setItems((prev) => ({
      ...prev,
      [ticketId]: {
        ...prev[ticketId],
        decisionStatus: decision,
        decisionRationale: rationale,
        decisionTimestamp: timestamp,
        decidedBy: `${actor} (${actorRole})`,
      },
    }));

    // Append to simulated session audit log
    const auditEntry: ApprovalAuditEntry = {
      id: `audit_${Date.now()}`,
      ticketId,
      ticketDisplayId: current.ticket.displayId,
      actionId: action.id,
      decision,
      actor,
      actorRole,
      rationale,
      amountMinor: action.amountMinor,
      currency: action.currency,
      actionType: action.type,
      timestamp,
      ruleName: action.eligibilityCheck.ruleName,
    };

    setAuditLog((prev) => [auditEntry, ...prev]);
  };

  // Reset decision handler (for testing sandbox)
  const handleResetDecision = (ticketId: string) => {
    setItems((prev) => ({
      ...prev,
      [ticketId]: {
        ...prev[ticketId],
        decisionStatus: 'pending_review',
        decisionRationale: undefined,
        decisionTimestamp: undefined,
        decidedBy: undefined,
      },
    }));
  };

  return (
    <div className="space-y-6">
      {/* Top Header */}
      <PageHeader
        title="Approval Center"
        description="Three-stage human-in-the-loop review queue for AI-proposed actions, high-value replacements, and warranty exceptions."
      >
        <div className="flex flex-wrap items-center gap-2">
          <Badge
            variant="outline"
            className="text-[10px] uppercase font-mono border-warning/40 bg-warning/10 text-warning font-semibold h-7 px-2"
          >
            Demo Environment
          </Badge>
          <Badge
            variant="outline"
            className="text-[10px] uppercase font-mono border-primary/40 bg-primary/10 text-primary font-semibold h-7 px-2"
          >
            Simulated Human-in-the-Loop
          </Badge>
          <Button asChild size="sm" variant="outline" className="h-7 text-xs font-medium gap-1">
            <Link href="/tickets">
              <span>Resolution Workspace</span>
              <ArrowRight className="h-3 w-3" />
            </Link>
          </Button>
        </div>
      </PageHeader>

      {/* KPI Stats Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Pending Review"
          value={pendingCount.toString()}
          delta="Awaiting supervisor sign-off"
          deltaType="neutral"
          icon={Clock}
          iconColor="text-warning"
        />
        <StatCard
          label="Approved in Session"
          value={approvedCount.toString()}
          delta="Simulated authorization"
          deltaType="neutral"
          icon={ShieldCheck}
          iconColor="text-success"
        />
        <StatCard
          label="Rejected in Session"
          value={rejectedCount.toString()}
          delta="Denials with audit rationale"
          deltaType="neutral"
          icon={XCircle}
          iconColor="text-destructive"
        />
        <StatCard
          label="Value Under Review"
          value={formatCurrency(totalReviewValueMinor, 'USD')}
          delta="3 high-value actions"
          deltaType="neutral"
          icon={ShieldAlert}
          iconColor="text-primary"
        />
      </div>

      {/* Main Approval Workspace Container */}
      <div className="flex flex-col h-[calc(100vh-14rem)] min-h-[640px] rounded-xl border border-border/80 bg-card overflow-hidden shadow-sm">
        {/* Navigation & Filter Bar */}
        <div className="flex flex-wrap items-center justify-between border-b bg-muted/40 px-4 py-2.5 gap-2 text-xs">
          {/* Filter Tabs */}
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => setActiveTab('pending')}
              className={cn(
                'rounded-lg px-3 py-1 font-medium text-xs transition-colors',
                activeTab === 'pending'
                  ? 'bg-warning text-warning-foreground font-semibold shadow-xs'
                  : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground'
              )}
            >
              Pending Review ({pendingCount})
            </button>

            <button
              type="button"
              onClick={() => setActiveTab('approved')}
              className={cn(
                'rounded-lg px-3 py-1 font-medium text-xs transition-colors',
                activeTab === 'approved'
                  ? 'bg-success text-success-foreground font-semibold shadow-xs'
                  : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground'
              )}
            >
              Approved ({approvedCount})
            </button>

            <button
              type="button"
              onClick={() => setActiveTab('rejected')}
              className={cn(
                'rounded-lg px-3 py-1 font-medium text-xs transition-colors',
                activeTab === 'rejected'
                  ? 'bg-destructive text-destructive-foreground font-semibold shadow-xs'
                  : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground'
              )}
            >
              Rejected ({rejectedCount})
            </button>

            <button
              type="button"
              onClick={() => setActiveTab('audit')}
              className={cn(
                'rounded-lg px-3 py-1 font-medium text-xs transition-colors flex items-center gap-1',
                activeTab === 'audit'
                  ? 'bg-primary text-primary-foreground font-semibold shadow-xs'
                  : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground'
              )}
            >
              <History className="h-3.5 w-3.5" />
              <span>Audit History ({auditLog.length})</span>
            </button>
          </div>

          {/* Search box for queue */}
          {activeTab !== 'audit' && (
            <div className="relative w-48 sm:w-64">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Filter by ticket or customer..."
                className="h-7 pl-8 text-xs bg-background/80"
              />
            </div>
          )}
        </div>

        {/* Content Body: Split View or Audit History */}
        {activeTab === 'audit' ? (
          <div className="flex-1 overflow-y-auto">
            <ApprovalAuditHistory entries={auditLog} />
          </div>
        ) : (
          <div className="flex flex-1 min-h-0 overflow-hidden">
            {/* Left Column: Queue List */}
            <div className="w-full md:w-80 lg:w-96 border-r flex flex-col h-full bg-muted/10 overflow-hidden shrink-0">
              <div className="p-3 overflow-y-auto flex-1 space-y-2">
                {filteredItems.length > 0 ? (
                  filteredItems.map((item) => (
                    <ApprovalQueueCard
                      key={item.ticket.id}
                      item={item}
                      isSelected={item.ticket.id === activeItem?.ticket.id}
                      onSelect={() => setSelectedTicketId(item.ticket.id)}
                    />
                  ))
                ) : (
                  <div className="h-48 flex items-center justify-center p-4">
                    <EmptyState
                      icon={Inbox}
                      title="No matching approvals"
                      description={
                        searchQuery
                          ? `No items match "${searchQuery}".`
                          : `No items in ${activeTab} review queue.`
                      }
                      action={
                        searchQuery ? (
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => setSearchQuery('')}
                            className="h-7 text-xs"
                          >
                            Clear search
                          </Button>
                        ) : undefined
                      }
                    />
                  </div>
                )}
              </div>
            </div>

            {/* Right Column: Detail Inspection & Decision Form */}
            <div className="flex-1 flex flex-col h-full overflow-hidden">
              {activeItem ? (
                <ApprovalDetailView
                  key={activeItem.ticket.id}
                  item={activeItem}
                  onDecisionSubmit={handleDecisionSubmit}
                  onResetDecision={handleResetDecision}
                />
              ) : (
                <div className="flex-1 flex items-center justify-center p-8 text-center text-muted-foreground text-xs">
                  Select an approval candidate from the queue to inspect policy citations and evaluate the proposed action.
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
