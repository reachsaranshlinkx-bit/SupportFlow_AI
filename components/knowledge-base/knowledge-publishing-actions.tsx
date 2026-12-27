'use client';

import * as React from 'react';
import {
  CheckCircle2,
  EyeOff,
  Archive,
  RotateCcw,
  Loader2,
  AlertCircle,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { ApiError } from '@/lib/api/client';
import {
  archiveKnowledgeDocument,
  publishKnowledgeDocument,
  returnKnowledgeDocumentToDraft,
  unpublishKnowledgeDocument,
} from '@/lib/api/knowledge';
import type {
  KnowledgeDocumentDetail,
  KnowledgeDocumentTransitionResponse,
} from '@/lib/types/knowledge';

export type PublishingAction = 'publish' | 'unpublish' | 'return_to_draft' | 'archive';

export function canPublishRole(role: string | null | undefined): boolean {
  return role === 'admin' || role === 'owner';
}

export function getAllowedPublishingActions(
  doc: Pick<KnowledgeDocumentDetail, 'status'>
): PublishingAction[] {
  switch (doc.status) {
    case 'draft':
      return ['publish', 'archive'];
    case 'under_review':
      return ['publish', 'return_to_draft', 'archive'];
    case 'published':
      return ['unpublish', 'archive'];
    case 'archived':
      return [];
  }
}

export function canExecutePublish(
  doc: Pick<KnowledgeDocumentDetail, 'status' | 'revision' | 'current_version'>
): boolean {
  return (
    (doc.status === 'draft' || doc.status === 'under_review') &&
    typeof doc.revision === 'number' &&
    doc.revision >= 1 &&
    doc.current_version !== null &&
    doc.current_version.processing_status === 'indexed'
  );
}

export interface KnowledgePublishingActionsProps {
  document: KnowledgeDocumentDetail;
  workspaceId: string;
  knowledgeBaseId: string;
  workspaceRole: string | null | undefined;
  onTransitionSuccess: (response: KnowledgeDocumentTransitionResponse) => void;
  onConflictRefresh?: (documentId: string) => void;
}

const ACTION_META: Record<
  PublishingAction,
  {
    label: string;
    title: string;
    variant: 'default' | 'outline' | 'destructive' | 'secondary';
  }
> = {
  publish: {
    label: 'Publish',
    title: 'Publish Document',
    variant: 'default',
  },
  unpublish: {
    label: 'Unpublish',
    title: 'Unpublish Document',
    variant: 'outline',
  },
  return_to_draft: {
    label: 'Return to Draft',
    title: 'Return Document to Draft',
    variant: 'secondary',
  },
  archive: {
    label: 'Archive',
    title: 'Archive Document',
    variant: 'destructive',
  },
};

export function KnowledgePublishingActions({
  document,
  workspaceId,
  knowledgeBaseId,
  workspaceRole,
  onTransitionSuccess,
  onConflictRefresh,
}: KnowledgePublishingActionsProps) {
  const [confirmAction, setConfirmAction] = React.useState<PublishingAction | null>(null);
  const [submitting, setSubmitting] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  if (!canPublishRole(workspaceRole)) {
    return null;
  }

  const allowedActions = getAllowedPublishingActions(document);
  if (allowedActions.length === 0) {
    return null;
  }

  const publishEnabled = canExecutePublish(document);

  const handleConfirm = async () => {
    if (!confirmAction || submitting) return;
    setSubmitting(true);
    setError(null);

    try {
      let response: KnowledgeDocumentTransitionResponse;
      if (confirmAction === 'publish') {
        if (!document.current_version) {
          setError('Cannot publish without an indexed current version.');
          return;
        }
        response = await publishKnowledgeDocument(
          workspaceId,
          knowledgeBaseId,
          document.id,
          {
            expected_version_id: document.current_version.id,
            expected_revision: document.revision,
          }
        );
      } else if (confirmAction === 'unpublish') {
        response = await unpublishKnowledgeDocument(
          workspaceId,
          knowledgeBaseId,
          document.id,
          { expected_revision: document.revision }
        );
      } else if (confirmAction === 'return_to_draft') {
        response = await returnKnowledgeDocumentToDraft(
          workspaceId,
          knowledgeBaseId,
          document.id,
          { expected_revision: document.revision }
        );
      } else {
        response = await archiveKnowledgeDocument(
          workspaceId,
          knowledgeBaseId,
          document.id,
          { expected_revision: document.revision }
        );
      }

      setConfirmAction(null);
      onTransitionSuccess(response);
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 409) {
          setError(
            'This document was modified by another request. The latest state has been refreshed—please review before trying again.'
          );
          onConflictRefresh?.(document.id);
        } else if (err.status === 403) {
          setError('You do not have permission to perform this publishing action.');
        } else {
          setError(err.message);
        }
      } else {
        setError('Publishing action failed. Please try again.');
      }
    } finally {
      setSubmitting(false);
    }
  };

  const renderDescription = (action: PublishingAction) => {
    if (action === 'publish') {
      const ver = document.current_version;
      return (
        <>
          Publish <strong>{document.title}</strong> using version{' '}
          <strong>
            {ver?.version_label} (#{ver?.version_number})
          </strong>
          . This indexed version will become the active published version for retrieval
          and RAG answers.
        </>
      );
    }
    if (action === 'unpublish') {
      return (
        <>
          Unpublish <strong>{document.title}</strong>. It will be removed from published
          retrieval and RAG answers, while all existing document versions are preserved.
        </>
      );
    }
    if (action === 'return_to_draft') {
      return (
        <>
          Return <strong>{document.title}</strong> from Under Review back to Draft.
        </>
      );
    }
    return (
      <>
        Archive <strong>{document.title}</strong>. Archival is terminal in the
        document lifecycle and removes the document from published retrieval.
      </>
    );
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        {allowedActions.map((action) => {
          const meta = ACTION_META[action];
          const disabled =
            submitting || (action === 'publish' && !publishEnabled);
          return (
            <Button
              key={action}
              type="button"
              size="sm"
              variant={meta.variant}
              disabled={disabled}
              onClick={() => {
                setError(null);
                setConfirmAction(action);
              }}
            >
              {action === 'publish' && <CheckCircle2 className="h-3.5 w-3.5 mr-1.5" />}
              {action === 'unpublish' && <EyeOff className="h-3.5 w-3.5 mr-1.5" />}
              {action === 'return_to_draft' && (
                <RotateCcw className="h-3.5 w-3.5 mr-1.5" />
              )}
              {action === 'archive' && <Archive className="h-3.5 w-3.5 mr-1.5" />}
              {meta.label}
            </Button>
          );
        })}
      </div>

      {allowedActions.includes('publish') && !publishEnabled && (
        <p className="text-xs text-muted-foreground">
          Publishing requires an indexed current version.
        </p>
      )}

      <Dialog
        open={confirmAction !== null}
        onOpenChange={(open) => {
          if (!submitting && !open) {
            setConfirmAction(null);
            setError(null);
          }
        }}
      >
        <DialogContent className="sm:max-w-md">
          {confirmAction && (
            <>
              <DialogHeader>
                <DialogTitle>{ACTION_META[confirmAction].title}</DialogTitle>
                <DialogDescription>
                  {renderDescription(confirmAction)}
                </DialogDescription>
              </DialogHeader>

              {error && (
                <div className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
                  <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />
                  <span>{error}</span>
                </div>
              )}

              <DialogFooter>
                <Button
                  type="button"
                  variant="outline"
                  disabled={submitting}
                  onClick={() => setConfirmAction(null)}
                >
                  Cancel
                </Button>
                <Button
                  type="button"
                  variant={ACTION_META[confirmAction].variant}
                  disabled={submitting}
                  onClick={() => void handleConfirm()}
                >
                  {submitting ? (
                    <>
                      <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                      Processing...
                    </>
                  ) : (
                    ACTION_META[confirmAction].label
                  )}
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
