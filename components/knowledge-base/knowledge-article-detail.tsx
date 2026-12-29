'use client';

import * as React from 'react';
import { FileText, Calendar, Layers, Tag, Loader2, AlertCircle } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Separator } from '@/components/ui/separator';
import type {
  KnowledgeDocumentDetail,
  KnowledgeDocumentTransitionResponse,
} from '@/lib/types/knowledge';
import { KnowledgeProcessingStatusBadge } from './knowledge-processing-status';
import { KnowledgePublishingActions } from './knowledge-publishing-actions';

interface KnowledgeArticleDetailProps {
  document: KnowledgeDocumentDetail | null;
  workspaceId?: string | null;
  knowledgeBaseId?: string | null;
  workspaceRole?: string | null;
  onTransitionSuccess?: (response: KnowledgeDocumentTransitionResponse) => void;
  onConflictRefresh?: (documentId: string) => void;
  loading?: boolean;
  error?: string | null;
  pollLimitReached?: boolean;
  onManualRefresh?: () => void;
  isRefreshing?: boolean;
}

const STATUS_LABELS: Record<KnowledgeDocumentDetail['status'], string> = {
  published: 'Published',
  under_review: 'Under Review',
  draft: 'Draft',
  archived: 'Archived',
};

export function KnowledgeArticleDetail({
  document,
  workspaceId,
  knowledgeBaseId,
  workspaceRole,
  onTransitionSuccess,
  onConflictRefresh,
  loading = false,
  error = null,
  pollLimitReached = false,
  onManualRefresh,
  isRefreshing = false,
}: KnowledgeArticleDetailProps) {
  if (loading) {
    return (
      <div className="flex h-full min-h-[360px] items-center justify-center rounded-xl border bg-card p-8">
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          <span>Loading document details...</span>
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex h-full min-h-[360px] items-center justify-center rounded-xl border bg-card p-8">
        <div className="flex items-center gap-2 text-sm text-destructive">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      </div>
    );
  }

  if (!document) {
    return (
      <div className="flex h-full min-h-[360px] flex-col items-center justify-center rounded-xl border bg-card p-8 text-center">
        <FileText className="h-10 w-10 text-muted-foreground/50 mb-3" />
        <p className="text-sm font-medium">No document selected</p>
        <p className="text-xs text-muted-foreground mt-1">
          Select a document from the list to inspect its metadata and ingestion status.
        </p>
      </div>
    );
  }

  const ver = document.current_version;

  return (
    <div className="rounded-xl border bg-card p-6 space-y-5">
      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs font-mono text-muted-foreground">
            {document.display_id} · {document.slug}
          </span>
          <Badge variant="outline">{STATUS_LABELS[document.status]}</Badge>
        </div>
        <h2 className="text-xl font-semibold tracking-tight">{document.title}</h2>
        {document.summary && (
          <p className="text-sm text-muted-foreground">{document.summary}</p>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <Badge variant="secondary">{document.category}</Badge>
        {document.tags.map((tag) => (
          <Badge key={tag} variant="outline" className="inline-flex items-center gap-1">
            <Tag className="h-3 w-3" />
            {tag}
          </Badge>
        ))}
        <span className="inline-flex items-center gap-1 ml-auto">
          <Calendar className="h-3.5 w-3.5" />
          Rev {document.revision} · Updated{' '}
          {new Date(document.updated_at).toLocaleString()}
        </span>
      </div>

      {document.published_at && (
        <p className="text-xs text-muted-foreground">
          Published {new Date(document.published_at).toLocaleString()}
        </p>
      )}

      {workspaceId && knowledgeBaseId && onTransitionSuccess && (
        <KnowledgePublishingActions
          document={document}
          workspaceId={workspaceId}
          knowledgeBaseId={knowledgeBaseId}
          workspaceRole={workspaceRole}
          onTransitionSuccess={onTransitionSuccess}
          onConflictRefresh={onConflictRefresh}
        />
      )}

      <Separator />

      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold flex items-center gap-2">
            <Layers className="h-4 w-4 text-primary" />
            Current Version &amp; Ingestion Status
          </h3>
          <KnowledgeProcessingStatusBadge
            status={ver?.processing_status}
            pollLimitReached={pollLimitReached}
            onManualRefresh={onManualRefresh}
            isRefreshing={isRefreshing}
          />
        </div>

        {ver ? (
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 rounded-lg border bg-muted/30 p-4 text-xs">
            <div>
              <span className="text-muted-foreground block">Version</span>
              <span className="font-medium">
                {ver.version_label} (#{ver.version_number})
              </span>
            </div>
            <div>
              <span className="text-muted-foreground block">Source</span>
              <span className="font-medium capitalize">{ver.source_type}</span>
            </div>
            <div>
              <span className="text-muted-foreground block">Filename</span>
              <span className="font-medium truncate block">
                {ver.original_filename ?? '—'}
              </span>
            </div>
            <div>
              <span className="text-muted-foreground block">MIME Type</span>
              <span className="font-medium truncate block">
                {ver.mime_type ?? '—'}
              </span>
            </div>
            <div>
              <span className="text-muted-foreground block">Created</span>
              <span className="font-medium truncate block">
                {new Date(ver.created_at).toLocaleString()}
              </span>
            </div>
            <div>
              <span className="text-muted-foreground block">Size</span>
              <span className="font-medium">
                {ver.size_bytes !== null
                  ? `${Math.max(1, Math.round(ver.size_bytes / 1024))} KB`
                  : '—'}
              </span>
            </div>
          </div>
        ) : (
          <p className="text-xs text-muted-foreground">
            No version metadata is attached to this document yet.
          </p>
        )}
      </div>
    </div>
  );
}
