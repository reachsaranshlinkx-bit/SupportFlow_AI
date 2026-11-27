'use client';

import * as React from 'react';
import {
  Sparkles,
  Lock,
  Send,
  Paperclip,
  Trash2,
  CheckCircle2,
  FileCheck,
  AlertCircle,
  Loader2,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { Badge } from '@/components/ui/badge';
import { SupportTicketDetail } from '@/lib/demo/types';

export interface TicketReplyComposerProps {
  ticket: SupportTicketDetail;
  onSendReply?: (content: string, visibility: 'public' | 'internal') => Promise<void> | void;
  isSending?: boolean;
  className?: string;
}

export function TicketReplyComposer({
  ticket,
  onSendReply,
  isSending = false,
  className,
}: TicketReplyComposerProps) {
  const [mode, setMode] = React.useState<'public' | 'internal'>('public');
  const [content, setContent] = React.useState('');
  const [aiDraftApplied, setAiDraftApplied] = React.useState(false);
  const [feedbackMessage, setFeedbackMessage] = React.useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = React.useState(false);
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);

  const textareaRef = React.useRef<HTMLTextAreaElement>(null);

  const MAX_CHAR_COUNT = 2000;
  const isInternal = mode === 'internal';
  const isSendingActive = isSubmitting || isSending;

  // Handle "Use AI Draft" interaction
  const handleApplyAiDraft = React.useCallback(() => {
    const draft = ticket.aiInvestigation?.suggestedDraftReply;
    if (draft) {
      setContent(draft);
      setMode('public');
      setAiDraftApplied(true);
      setFeedbackMessage('AI suggested draft applied to composer.');
      setTimeout(() => {
        textareaRef.current?.focus();
        setFeedbackMessage(null);
      }, 3000);
    }
  }, [ticket.aiInvestigation?.suggestedDraftReply]);

  // Handle send submission with draft preservation on error
  const handleSend = async () => {
    const trimmed = content.trim();
    if (!trimmed || isSendingActive) return;

    setIsSubmitting(true);
    setErrorMessage(null);

    try {
      if (onSendReply) {
        await onSendReply(trimmed, mode);
      }

      setFeedbackMessage(
        isInternal
          ? 'Internal staff note recorded.'
          : 'Customer reply recorded.'
      );
      setContent('');
      setAiDraftApplied(false);

      setTimeout(() => {
        setFeedbackMessage(null);
      }, 4000);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to send message. Please try again.';
      setErrorMessage(msg);
      // NOTE: User's draft is preserved in `content`!
    } finally {
      setIsSubmitting(false);
    }
  };

  // Keyboard shortcut: Ctrl/Cmd + Enter to send
  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault();
      handleSend();
    }
  };

  return (
    <div
      className={cn(
        'rounded-xl border transition-all duration-200 shadow-sm',
        isInternal
          ? 'border-warning/40 bg-warning/5'
          : 'border-border/80 bg-card/80',
        className
      )}
    >
      {/* Top Header: Mode Switcher & AI Draft Button */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 px-3.5 py-2.5 bg-muted/20">
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setMode('public')}
            className={cn(
              'rounded-md px-3 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary',
              !isInternal
                ? 'bg-background text-foreground shadow-xs border border-border/80'
                : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground'
            )}
          >
            Public Customer Reply
          </button>
          <button
            type="button"
            onClick={() => setMode('internal')}
            className={cn(
              'flex items-center gap-1.5 rounded-md px-3 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-warning',
              isInternal
                ? 'bg-warning/15 text-warning font-semibold border border-warning/40 shadow-xs'
                : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground'
            )}
          >
            <Lock className="h-3 w-3" />
            Internal Staff Note
          </button>
        </div>

        {/* AI Draft Quick Button */}
        {!isInternal && !!ticket.aiInvestigation?.suggestedDraftReply && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={handleApplyAiDraft}
            className="h-7 text-xs border-primary/30 text-primary bg-primary/5 hover:bg-primary/10 hover:text-primary gap-1.5"
            title="Pre-fill composer with AI suggested policy-grounded draft"
          >
            <Sparkles className="h-3.5 w-3.5" />
            Use AI Suggested Response
          </Button>
        )}
      </div>

      {/* Internal Note Warning Banner */}
      {isInternal && (
        <div className="flex items-center gap-1.5 px-3.5 py-1.5 bg-warning/10 border-b border-warning/20 text-[11px] text-warning font-medium">
          <Lock className="h-3 w-3 shrink-0" />
          <span>
            Internal Note Mode: Content is strictly private to workspace staff and will never be shared with the customer.
          </span>
        </div>
      )}

      {/* AI Draft Applied Feedback Banner */}
      {aiDraftApplied && (
        <div className="flex items-center justify-between px-3.5 py-1.5 bg-primary/10 border-b border-primary/20 text-[11px] text-primary">
          <div className="flex items-center gap-1.5">
            <FileCheck className="h-3.5 w-3.5" />
            <span>AI suggested draft inserted based on policy evidence citations.</span>
          </div>
          <Badge variant="outline" className="text-[10px] uppercase font-mono">
            Grounding Verified
          </Badge>
        </div>
      )}

      {/* Error feedback banner preserving draft */}
      {errorMessage && (
        <div className="flex items-center justify-between px-3.5 py-1.5 bg-destructive/10 border-b border-destructive/20 text-[11px] text-destructive">
          <div className="flex items-center gap-1.5">
            <AlertCircle className="h-3.5 w-3.5 shrink-0" />
            <span>{errorMessage} (your draft has been preserved)</span>
          </div>
          <button
            type="button"
            onClick={() => setErrorMessage(null)}
            className="text-destructive font-semibold hover:underline text-[10px]"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Composer Textarea */}
      <div className="p-3">
        <Textarea
          ref={textareaRef}
          value={content}
          onChange={(e) => setContent(e.target.value.slice(0, MAX_CHAR_COUNT))}
          onKeyDown={handleKeyDown}
          placeholder={
            isInternal
              ? 'Add an internal investigation note, courier reference, or supervisor handoff note...'
              : `Draft a response to ${ticket.customer.name}...`
          }
          className={cn(
            'min-h-[110px] text-xs resize-none border-0 bg-transparent p-0 focus-visible:ring-0 placeholder:text-muted-foreground/70 leading-relaxed'
          )}
          aria-label={
            isInternal ? 'Internal staff note input' : 'Customer reply input'
          }
        />
      </div>

      {/* Action Footer Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border/60 px-3.5 py-2.5 bg-background/50">
        <div className="flex items-center gap-2">
          {/* Simulated Attachment Button */}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() =>
              alert(
                'Demo Environment: File upload is simulated. In Milestone 8, files attach via multipart upload.'
              )
            }
            className="h-8 px-2 text-xs text-muted-foreground hover:text-foreground gap-1.5"
            title="Attach file (Demo)"
            aria-label="Attach file"
          >
            <Paperclip className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Attach</span>
          </Button>

          {/* Clear Button */}
          {content && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => {
                setContent('');
                setAiDraftApplied(false);
              }}
              className="h-8 px-2 text-xs text-muted-foreground hover:text-destructive gap-1"
              title="Clear draft"
              aria-label="Clear draft"
            >
              <Trash2 className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Clear</span>
            </Button>
          )}

          {/* Character Counter */}
          <span className="text-[11px] text-muted-foreground/70 font-mono">
            {content.length} / {MAX_CHAR_COUNT}
          </span>
        </div>

        {/* Send Button & Keyboard Hint */}
        <div className="flex items-center gap-2">
          <kbd
            className="hidden sm:inline-flex items-center text-[10px] font-mono text-muted-foreground/70 bg-muted px-1.5 py-0.5 rounded border border-border"
            title="Press Command/Ctrl + Enter to dispatch"
          >
            ⌘Enter
          </kbd>

          <Button
            type="button"
            size="sm"
            disabled={!content.trim() || isSendingActive}
            onClick={handleSend}
            className={cn(
              'h-8 px-3 text-xs gap-1.5 font-medium',
              isInternal
                ? 'bg-warning text-warning-foreground hover:bg-warning/90'
                : 'bg-primary text-primary-foreground hover:bg-primary/90'
            )}
          >
            {isSendingActive ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                <span>{isInternal ? 'Saving Note...' : 'Sending Reply...'}</span>
              </>
            ) : (
              <>
                <Send className="h-3 w-3" />
                <span>{isInternal ? 'Save Internal Note' : 'Send Customer Reply'}</span>
              </>
            )}
          </Button>
        </div>
      </div>

      {/* Confirmation Feedback Notice */}
      {feedbackMessage && (
        <div className="flex items-center gap-1.5 px-3.5 py-2 bg-success/10 border-t border-success/20 text-success text-[11px] animate-in fade-in-0">
          <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
          <span>{feedbackMessage}</span>
        </div>
      )}
    </div>
  );
}
