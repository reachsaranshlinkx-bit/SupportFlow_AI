'use client';

import * as React from 'react';
import { Upload, AlertCircle, Loader2 } from 'lucide-react';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { ApiError } from '@/lib/api/client';
import { uploadKnowledgeDocument } from '@/lib/api/knowledge';
import type { KnowledgeDocumentUploadResponse } from '@/lib/types/knowledge';

export const ALLOWED_UPLOAD_EXTENSIONS = ['.pdf', '.docx', '.doc', '.txt', '.md'] as const;

/**
 * Maximum upload file size in bytes (25 MiB).
 * Must remain synchronized with backend `DOCUMENT_STORAGE_MAX_FILE_BYTES = 26214400`.
 * Backend validation remains the security authority.
 */
export const MAX_UPLOAD_FILE_BYTES = 26_214_400;

export function slugifyTitle(title: string): string {
  return title
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 120);
}

export function validateUploadInputs(params: {
  file: File | null;
  title: string;
  slug: string;
  category: string;
  versionLabel: string;
}): string | null {
  if (!params.file) {
    return 'Please select a document file to upload.';
  }
  const lowerName = params.file.name.toLowerCase();
  const hasAllowedExt = ALLOWED_UPLOAD_EXTENSIONS.some((ext) => lowerName.endsWith(ext));
  if (!hasAllowedExt) {
    return `Unsupported file type. Allowed: ${ALLOWED_UPLOAD_EXTENSIONS.join(', ')}.`;
  }
  if (params.file.size <= 0) {
    return 'Selected file is empty.';
  }
  if (params.file.size > MAX_UPLOAD_FILE_BYTES) {
    return 'File exceeds the 25 MiB maximum upload size.';
  }
  if (!params.title.trim()) {
    return 'Title is required.';
  }
  if (!params.slug.trim() || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(params.slug.trim())) {
    return 'Slug must contain lowercase letters, numbers, and hyphens only.';
  }
  if (!params.category.trim()) {
    return 'Category is required.';
  }
  if (!params.versionLabel.trim()) {
    return 'Version label is required.';
  }
  return null;
}

export interface KnowledgeUploadDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaceId: string;
  knowledgeBaseId: string;
  onUploaded: (response: KnowledgeDocumentUploadResponse) => void;
}

export function KnowledgeUploadDialog({
  open,
  onOpenChange,
  workspaceId,
  knowledgeBaseId,
  onUploaded,
}: KnowledgeUploadDialogProps) {
  const [file, setFile] = React.useState<File | null>(null);
  const [title, setTitle] = React.useState('');
  const [slug, setSlug] = React.useState('');
  const [slugManuallyEdited, setSlugManuallyEdited] = React.useState(false);
  const [category, setCategory] = React.useState('general');
  const [versionLabel, setVersionLabel] = React.useState('v1.0');
  const [summary, setSummary] = React.useState('');
  const [tags, setTags] = React.useState('');
  const [changeSummary, setChangeSummary] = React.useState('');
  const [submitting, setSubmitting] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const resetForm = React.useCallback(() => {
    setFile(null);
    setTitle('');
    setSlug('');
    setSlugManuallyEdited(false);
    setCategory('general');
    setVersionLabel('v1.0');
    setSummary('');
    setTags('');
    setChangeSummary('');
    setError(null);
  }, []);

  const handleTitleChange = (value: string) => {
    setTitle(value);
    if (!slugManuallyEdited) {
      setSlug(slugifyTitle(value));
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;

    const validationError = validateUploadInputs({
      file,
      title,
      slug,
      category,
      versionLabel,
    });
    if (validationError) {
      setError(validationError);
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const response = await uploadKnowledgeDocument(workspaceId, knowledgeBaseId, {
        file: file!,
        title: title.trim(),
        slug: slug.trim(),
        category: category.trim(),
        version_label: versionLabel.trim(),
        summary: summary.trim() || undefined,
        tags: tags.trim() || undefined,
        change_summary: changeSummary.trim() || undefined,
      });
      resetForm();
      onOpenChange(false);
      onUploaded(response);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError('Failed to upload document. Please try again.');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!submitting) {
          if (!nextOpen) resetForm();
          onOpenChange(nextOpen);
        }
      }}
    >
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Upload Knowledge Document</DialogTitle>
          <DialogDescription>
            Upload a PDF, DOCX, DOC, TXT, or Markdown document for ingestion.
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit} className="space-y-4">
          {error && (
            <div className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
              <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          <div className="space-y-1.5">
            <label className="text-sm font-medium">Document File *</label>
            <Input
              type="file"
              accept=".pdf,.docx,.doc,.txt,.md"
              disabled={submitting}
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <label className="text-sm font-medium">Title *</label>
              <Input
                value={title}
                onChange={(e) => handleTitleChange(e.target.value)}
                placeholder="Refund Policy"
                disabled={submitting}
                required
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-sm font-medium">Slug *</label>
              <Input
                value={slug}
                onChange={(e) => {
                  setSlugManuallyEdited(true);
                  setSlug(e.target.value);
                }}
                placeholder="refund-policy"
                disabled={submitting}
                required
              />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <label className="text-sm font-medium">Category *</label>
              <Input
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                placeholder="general"
                disabled={submitting}
                required
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-sm font-medium">Version Label *</label>
              <Input
                value={versionLabel}
                onChange={(e) => setVersionLabel(e.target.value)}
                placeholder="v1.0"
                disabled={submitting}
                required
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <label className="text-sm font-medium">Summary</label>
            <Input
              value={summary}
              onChange={(e) => setSummary(e.target.value)}
              placeholder="Optional short summary"
              disabled={submitting}
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <label className="text-sm font-medium">Tags</label>
              <Input
                value={tags}
                onChange={(e) => setTags(e.target.value)}
                placeholder="billing, refunds"
                disabled={submitting}
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-sm font-medium">Change Summary</label>
              <Input
                value={changeSummary}
                onChange={(e) => setChangeSummary(e.target.value)}
                placeholder="Initial upload"
                disabled={submitting}
              />
            </div>
          </div>

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={submitting}
              onClick={() => onOpenChange(false)}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={submitting}>
              {submitting ? (
                <>
                  <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                  Uploading...
                </>
              ) : (
                <>
                  <Upload className="h-4 w-4 mr-2" />
                  Upload Document
                </>
              )}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
