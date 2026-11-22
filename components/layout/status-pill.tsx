import { cn } from '@/lib/utils';

type Tone = 'success' | 'warning' | 'destructive' | 'info' | 'neutral' | 'primary' | 'ai';

const toneClasses: Record<Tone, string> = {
  success: 'bg-success/10 text-success border-success/20',
  warning: 'bg-warning/10 text-warning border-warning/20',
  destructive: 'bg-destructive/10 text-destructive border-destructive/20',
  info: 'bg-info/10 text-info border-info/20',
  neutral: 'bg-muted text-muted-foreground border-border',
  primary: 'bg-primary/10 text-primary border-primary/20',
  ai: 'bg-ai/10 text-ai border-ai/20',
};

export function StatusPill({
  tone = 'neutral',
  children,
  className,
  dot = false,
}: {
  tone?: Tone;
  children: React.ReactNode;
  className?: string;
  dot?: boolean;
}) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium',
        toneClasses[tone],
        className
      )}
    >
      {dot && (
        <span
          className={cn('h-1.5 w-1.5 rounded-full', {
            'bg-success': tone === 'success',
            'bg-warning': tone === 'warning',
            'bg-destructive': tone === 'destructive',
            'bg-info': tone === 'info',
            'bg-muted-foreground': tone === 'neutral',
            'bg-primary': tone === 'primary',
            'bg-ai': tone === 'ai',
          })}
        />
      )}
      {children}
    </span>
  );
}

export const statusTone = (status: string): Tone => {
  switch (status) {
    case 'resolved':
    case 'success':
    case 'published':
      return 'success';
    case 'pending':
    case 'waiting':
    case 'review':
    case 'running':
      return 'warning';
    case 'escalated':
    case 'failed':
    case 'urgent':
      return 'destructive';
    case 'open':
    case 'active':
    case 'draft':
      return 'info';
    default:
      return 'neutral';
  }
};

export const priorityTone = (priority: string): Tone => {
  switch (priority) {
    case 'urgent':
      return 'destructive';
    case 'high':
      return 'warning';
    case 'medium':
      return 'info';
    case 'low':
      return 'neutral';
    default:
      return 'neutral';
  }
};
