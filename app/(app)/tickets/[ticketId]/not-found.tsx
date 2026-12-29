import Link from 'next/link';
import { AlertCircle, ArrowLeft } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';

export default function TicketNotFound() {
  return (
    <div className="flex h-[calc(100vh-8.5rem)] min-h-[500px] items-center justify-center p-4">
      <Card className="max-w-md w-full p-6 text-center space-y-4 border-border/80 shadow-md">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-destructive/10 text-destructive">
          <AlertCircle className="h-6 w-6" />
        </div>

        <div className="space-y-1.5">
          <h2 className="text-lg font-bold text-foreground">Ticket Not Found</h2>
          <p className="text-xs text-muted-foreground leading-relaxed">
            The requested ticket could not be found. It may have been moved, deleted,
            or the identifier may be invalid.
          </p>
        </div>

        <div className="pt-2">
          <Button asChild className="w-full text-xs gap-2">
            <Link href="/tickets">
              <ArrowLeft className="h-3.5 w-3.5" />
              <span>Return to Ticket Inbox</span>
            </Link>
          </Button>
        </div>
      </Card>
    </div>
  );
}
