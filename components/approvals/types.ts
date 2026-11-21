import { SupportTicketDetail } from '@/lib/demo/types';

export type ApprovalDecisionType = 'approved' | 'rejected';

export type ApprovalFilterTab = 'pending' | 'approved' | 'rejected' | 'audit' | 'all';

export interface ApprovalAuditEntry {
  id: string;
  ticketId: string;
  ticketDisplayId: string;
  actionId: string;
  decision: ApprovalDecisionType;
  actor: string;
  actorRole: string;
  rationale: string;
  amountMinor?: number;
  currency?: string;
  actionType: string;
  timestamp: string;
  ruleName: string;
}

export interface ApprovalItemState {
  ticket: SupportTicketDetail;
  decisionStatus: 'pending_review' | 'approved' | 'rejected';
  decisionRationale?: string;
  decisionTimestamp?: string;
  decidedBy?: string;
}
