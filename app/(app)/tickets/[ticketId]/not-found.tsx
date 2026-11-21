import Link from 'next/link';
import { AlertCircle, ArrowLeft } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';

export default function TicketNotFound() {
  return (
    <div className="flex h-[calc(100vh-8.5rem)] min-h-[500px] items-center justify-center p-4">
      <Card className="max-w-md w-full p-6 text-center space-y-4 border-border/80 shadow-md">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-destructive/10 text-destructive">
          <AlertCircle className="h-6 w-6" />
        </div>

        <div className="space-y-1.5">
          <div className="flex items-center justify-center gap-2">
            <h2 className="text-lg font-bold text-foreground">Ticket Not Found</h2>
            <Badge
              variant="outline"
              className="text-[10px] font-mono border-warning/40 text-warning bg-warning/10"
            >
              DEMO
            </Badge>
          </div>
          <p className="text-xs text-muted-foreground leading-relaxed">
            The requested ticket identifier could not be found in the synthetic e-commerce dataset.
          </p>
        </div>

        <div className="rounded-lg bg-muted/40 p-3 text-left space-y-1 border text-xs">
          <span className="font-semibold text-foreground text-[11px] block">
            Available Demo Tickets:
          </span>
          <div className="grid grid-cols-2 gap-1 text-[11px] font-mono text-muted-foreground">
            <span>• TKT-1042 (Damaged Item)</span>
            <span>• TKT-1041 (Lost in Transit)</span>
            <span>• TKT-1040 (Size Exchange)</span>
            <span>• TKT-1039 (Duplicate Charge)</span>
            <span>• TKT-1038 (Order Cancellation)</span>
            <span>• TKT-1037 (Warranty Claim)</span>
          </div>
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
