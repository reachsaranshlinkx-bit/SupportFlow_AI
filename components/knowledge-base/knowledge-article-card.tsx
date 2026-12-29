'use client';

import * as React from 'react';
import { FileText, ChevronRight } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { cn } from '@/lib/utils';
import type { KnowledgeDocumentSummary } from '@/lib/types/knowledge';
import { KnowledgeProcessingStatusBadge } from './knowledge-processing-status';

interface KnowledgeArticleCardProps {
  document: KnowledgeDocumentSummary;
  isSelected: boolean;
  onSelect: (documentId: string) => void;
}

const STATUS_BADGE_MAP: Record<
  KnowledgeDocumentSummary['status'],
  { label: string; variant: 'default' | 'secondary' | 'outline' | 'destructive' }
> = {
  published: { label: 'Published', variant: 'default' },
  under_review: { label: 'Under Review', variant: 'secondary' },
  draft: { label: 'Draft', variant: 'outline' },
  archived: { label: 'Archived', variant: 'outline' },
};

export function KnowledgeArticleCard({
  document,
  isSelected,
  onSelect,
}: KnowledgeArticleCardProps) {
  const statusCfg = STATUS_BADGE_MAP[document.status];

  return (
    <button
      type="button"
      onClick={() => onSelect(document.id)}
      className={cn(
        'w-full text-left rounded-xl border p-4 transition-all hover:border-primary/40 hover:bg-accent/30',
        isSelected
          ? 'border-primary bg-primary/5 shadow-sm'
          : 'border-border bg-card'
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <FileText className="h-4 w-4 shrink-0 text-primary" />
          <span className="text-xs font-mono text-muted-foreground">
            {document.display_id}
          </span>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          <Badge variant={statusCfg.variant} className="text-xs">
            {statusCfg.label}
          </Badge>
          <ChevronRight className="h-4 w-4 text-muted-foreground" />
        </div>
      </div>

      <h3 className="mt-2 font-semibold text-sm leading-snug line-clamp-2">
        {document.title}
      </h3>

      {document.summary && (
        <p className="mt-1 text-xs text-muted-foreground line-clamp-2">
          {document.summary}
        </p>
      )}

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge variant="outline" className="text-[11px]">
            {document.category}
          </Badge>
          {document.tags.slice(0, 2).map((tag) => (
            <Badge key={tag} variant="secondary" className="text-[11px]">
              {tag}
            </Badge>
          ))}
        </div>
        <KnowledgeProcessingStatusBadge status={document.processing_status} />
      </div>
    </button>
  );
}
