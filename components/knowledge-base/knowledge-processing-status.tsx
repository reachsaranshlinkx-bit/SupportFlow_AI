'use client';

import * as React from 'react';
import { CheckCircle2, AlertCircle, Loader2, RefreshCw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import type { KnowledgeProcessingStatus } from '@/lib/types/knowledge';

export const PROCESSING_POLL_INTERVAL_MS = 3000;
export const PROCESSING_POLL_MAX_ATTEMPTS = 40;

export function hasReachedPollLimit(
  attempts: number,
  maxAttempts: number = PROCESSING_POLL_MAX_ATTEMPTS
): boolean {
  return attempts >= maxAttempts;
}

export function isTerminalProcessingStatus(
  status: KnowledgeProcessingStatus | null | undefined
): boolean {
  return status === 'indexed' || status === 'failed';
}

const STATUS_CONFIG: Record<
  KnowledgeProcessingStatus,
  { label: string; variant: 'default' | 'secondary' | 'destructive' | 'outline'; spinning?: boolean }
> = {
  pending: { label: 'Pending', variant: 'secondary', spinning: true },
  extracting: { label: 'Extracting', variant: 'secondary', spinning: true },
  chunking: { label: 'Chunking', variant: 'secondary', spinning: true },
  embedding: { label: 'Embedding', variant: 'secondary', spinning: true },
  indexed: { label: 'Indexed', variant: 'default' },
  failed: { label: 'Failed', variant: 'destructive' },
};

export interface KnowledgeProcessingStatusBadgeProps {
  status: KnowledgeProcessingStatus | null | undefined;
  pollLimitReached?: boolean;
  onManualRefresh?: () => void;
  isRefreshing?: boolean;
}

export function KnowledgeProcessingStatusBadge({
  status,
  pollLimitReached = false,
  onManualRefresh,
  isRefreshing = false,
}: KnowledgeProcessingStatusBadgeProps) {
  if (!status) {
    return (
      <Badge variant="outline" className="text-xs">
        No version
      </Badge>
    );
  }

  const cfg = STATUS_CONFIG[status];

  return (
    <div className="inline-flex items-center gap-2">
      <Badge variant={cfg.variant} className="inline-flex items-center gap-1.5 text-xs">
        {cfg.spinning && <Loader2 className="h-3 w-3 animate-spin" />}
        {status === 'indexed' && <CheckCircle2 className="h-3 w-3" />}
        {status === 'failed' && <AlertCircle className="h-3 w-3" />}
        <span>{cfg.label}</span>
      </Badge>
      {pollLimitReached && !isTerminalProcessingStatus(status) && onManualRefresh && (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={onManualRefresh}
          disabled={isRefreshing}
          className="h-6 px-2 text-xs"
        >
          <RefreshCw className={`h-3 w-3 mr-1 ${isRefreshing ? 'animate-spin' : ''}`} />
          Refresh status
        </Button>
      )}
    </div>
  );
}
