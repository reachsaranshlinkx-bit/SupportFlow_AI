'use client';

import * as React from 'react';
import {
  Sparkles,
  Clock,
  ChevronRight,
  ShieldCheck,
  AlertCircle,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Badge } from '@/components/ui/badge';
import { PolicyDocument } from '@/lib/demo/types';

interface KnowledgeArticleCardProps {
  document: PolicyDocument;
  isSelected?: boolean;
  citationCount?: number;
  onSelect: (doc: PolicyDocument) => void;
  className?: string;
}

export function KnowledgeArticleCard({
  document,
  isSelected = false,
  citationCount = 0,
  onSelect,
  className,
}: KnowledgeArticleCardProps) {
  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => onSelect(document)}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onSelect(document);
        }
      }}
      className={cn(
        'group relative flex flex-col text-left rounded-xl border p-4 transition-all duration-150 cursor-pointer select-none outline-none focus-visible:ring-2 focus-visible:ring-primary',
        isSelected
          ? 'border-primary bg-primary/5 shadow-sm ring-1 ring-primary/40'
          : 'border-border/80 bg-card hover:border-border hover:bg-muted/30 hover:shadow-xs',
        className
      )}
    >
      {/* Top Header: ID, Category, Status */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 flex-wrap">
          <span className="font-mono text-xs font-bold text-primary">
            {document.id}
          </span>
          <span className="text-muted-foreground/40">•</span>
          <Badge variant="secondary" className="text-[10px] h-5 px-1.5 font-medium">
            {document.categoryLabel}
          </Badge>
          <span className="text-[10px] font-mono text-muted-foreground">
            v{document.version}
          </span>
        </div>

        <Badge
          variant="outline"
          className={cn(
            'text-[10px] h-5 px-2 font-medium capitalize',
            document.status === 'published'
              ? 'border-success/30 bg-success/10 text-success'
              : 'border-warning/30 bg-warning/10 text-warning'
          )}
        >
          {document.status === 'published' ? (
            <span className="flex items-center gap-1">
              <ShieldCheck className="h-2.5 w-2.5" />
              Published
            </span>
          ) : (
            <span className="flex items-center gap-1">
              <AlertCircle className="h-2.5 w-2.5" />
              Under Review
            </span>
          )}
        </Badge>
      </div>

      {/* Document Title */}
      <h3
        className={cn(
          'mt-2 text-sm font-semibold leading-snug line-clamp-2 transition-colors',
          isSelected ? 'text-primary' : 'text-foreground group-hover:text-primary'
        )}
      >
        {document.title}
      </h3>

      {/* Summary Excerpt */}
      <p className="mt-1.5 text-xs text-muted-foreground line-clamp-2 leading-relaxed">
        {document.summary}
      </p>

      {/* Active Citations Indicator */}
      {citationCount > 0 && (
        <div className="mt-2.5 flex items-center gap-1.5 rounded-md bg-ai/10 border border-ai/20 px-2 py-1 text-[11px] font-medium text-ai">
          <Sparkles className="h-3 w-3 shrink-0" />
          <span>
            Cited in {citationCount} active demo ticket{citationCount > 1 ? 's' : ''}
          </span>
        </div>
      )}

      {/* Tags Chips */}
      <div className="mt-3 flex flex-wrap gap-1">
        {document.tags.slice(0, 3).map((tag) => (
          <span
            key={tag}
            className="rounded bg-muted px-1.5 py-0.5 text-[10px] font-mono text-muted-foreground"
          >
            #{tag}
          </span>
        ))}
        {document.tags.length > 3 && (
          <span className="rounded bg-muted/60 px-1.5 py-0.5 text-[10px] text-muted-foreground">
            +{document.tags.length - 3}
          </span>
        )}
      </div>

      {/* Footer: Author & Date */}
      <div className="mt-3.5 pt-2.5 border-t border-border/50 flex items-center justify-between text-[11px] text-muted-foreground">
        <span className="truncate max-w-[180px]">{document.author}</span>
        <div className="flex items-center gap-1 shrink-0 font-mono text-[10px]">
          <Clock className="h-3 w-3" />
          <span>{document.effectiveDate}</span>
          <ChevronRight className="h-3 w-3 text-muted-foreground/60 transition-transform group-hover:translate-x-0.5" />
        </div>
      </div>
    </div>
  );
}
