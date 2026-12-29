'use client';

import * as React from 'react';
import {
  Lock,
  FileImage,
  FileText,
  CheckCheck,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { Badge } from '@/components/ui/badge';
import { TicketMessage, MessageAttachment } from '@/lib/demo/types';

interface TicketMessageBubbleProps {
  message: TicketMessage;
  className?: string;
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function AttachmentCard({ attachment }: { attachment: MessageAttachment }) {
  const mimeType = attachment.mimeType || 'application/octet-stream';
  const isImage = mimeType.startsWith('image/');
  const sizeLabel =
    typeof attachment.sizeBytes === 'number'
      ? formatFileSize(attachment.sizeBytes)
      : '—';

  return (
    <div className="flex items-center gap-3 rounded-lg border border-border/80 bg-background/80 p-2.5 max-w-sm">
      <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-md bg-muted text-muted-foreground">
        {isImage ? (
          <FileImage className="h-5 w-5 text-primary" />
        ) : (
          <FileText className="h-5 w-5" />
        )}
      </div>
      <div className="min-w-0 flex-1 truncate">
        <p className="truncate text-xs font-medium text-foreground">
          {attachment.name || 'Unnamed attachment'}
        </p>
        <p className="text-[10px] text-muted-foreground">
          {sizeLabel} • {mimeType}
        </p>
      </div>
      <Badge variant="outline" className="shrink-0 text-[10px]">
        Preview — Coming Soon
      </Badge>
    </div>
  );
}

export function TicketMessageBubble({
  message,
  className,
}: TicketMessageBubbleProps) {
  const isInternal = message.visibility === 'internal';
  const isCustomer = message.authorType === 'customer';
  const isAgent = message.authorType === 'agent';

  // Format ISO timestamp into human readable time
  const formattedTime = React.useMemo(() => {
    const date = new Date(message.timestamp);

    if (Number.isNaN(date.getTime())) {
      return 'Unknown time';
    }

    return new Intl.DateTimeFormat('en-GB', {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
      timeZone: 'UTC',
    }).format(date);
  }, [message.timestamp]);

  // 1. Internal Note Visual Treatment (Amber Card with Lock)
  if (isInternal) {
    return (
      <div
        className={cn(
          'rounded-xl border border-warning/35 bg-warning/5 p-4 text-xs transition-colors',
          className
        )}
      >
        <div className="flex items-center justify-between pb-2 mb-2 border-b border-warning/20">
          <div className="flex items-center gap-2">
            <div className="flex h-6 w-6 items-center justify-center rounded-full bg-warning/20 text-warning">
              <Lock className="h-3 w-3" />
            </div>
            <span className="font-semibold text-foreground">
              {message.authorName}
            </span>
            <Badge
              variant="outline"
              className="text-[10px] border-warning/30 bg-warning/10 text-warning font-medium uppercase font-mono px-1 py-0"
            >
              Private Staff Note
            </Badge>
          </div>
          <span className="text-[11px] text-muted-foreground font-mono">
            {formattedTime}
          </span>
        </div>
        <p className="whitespace-pre-wrap leading-relaxed text-foreground/90">
          {message.content}
        </p>
      </div>
    );
  }

  // 2. Public Messages (Customer vs. Support Agent)
  return (
    <div
      className={cn(
        'flex flex-col gap-1.5 rounded-xl border p-4 transition-colors',
        isCustomer
          ? 'border-border/70 bg-card/70'
          : 'border-primary/20 bg-primary/5',
        className
      )}
    >
      {/* Message Header: Author, Role Badge, Timestamp */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <Avatar className="h-7 w-7">
            <AvatarFallback
              className={cn(
                'text-xs font-semibold',
                isCustomer
                  ? 'bg-muted text-foreground'
                  : 'bg-primary/20 text-primary'
              )}
            >
              {message.authorAvatar || (isCustomer ? 'C' : 'A')}
            </AvatarFallback>
          </Avatar>
          <div className="flex items-center gap-1.5">
            <span className="text-xs font-semibold text-foreground">
              {message.authorName}
            </span>
            <Badge
              variant={isCustomer ? 'secondary' : 'default'}
              className="text-[10px] h-4 px-1 font-normal leading-none"
            >
              {isCustomer ? 'Customer' : 'Support Agent'}
            </Badge>
          </div>
        </div>
        <div className="flex items-center gap-1 text-[11px] text-muted-foreground font-mono">
          <span>{formattedTime}</span>
          {isAgent && <CheckCheck className="h-3.5 w-3.5 text-primary" />}
        </div>
      </div>

      {/* Message Text Content */}
      <div className="whitespace-pre-wrap text-xs text-foreground/90 leading-relaxed pt-1">
        {message.content}
      </div>

      {/* Message Attachments (e.g. photos of damaged goods) */}
      {message.attachments && message.attachments.length > 0 && (
        <div className="flex flex-col gap-2 pt-2 border-t border-border/40 mt-1">
          <span className="text-[10px] uppercase font-semibold tracking-wider text-muted-foreground">
            Attached Files ({message.attachments.length})
          </span>
          <div className="flex flex-wrap gap-2">
            {message.attachments.map((att) => (
              <AttachmentCard key={att.id} attachment={att} />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
