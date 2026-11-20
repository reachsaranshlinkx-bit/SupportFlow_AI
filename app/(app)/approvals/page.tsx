import { PageHeader } from '@/components/layout/page-header';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { ShieldAlert, CheckCircle2, Clock, FileCheck, Info } from 'lucide-react';

export default function ApprovalsPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        title="Approval Center"
        description="Planned human-in-the-loop review queue for AI-proposed actions, refunds, and policy exceptions."
      >
        <Badge variant="outline" className="border-warning/30 bg-warning/10 text-warning font-mono uppercase text-xs">
          <Clock className="mr-1.5 h-3.5 w-3.5" />
          DEMO PREVIEW
        </Badge>
      </PageHeader>

      {/* Visible notice explaining illustrative nature */}
      <div className="rounded-lg border border-warning/30 bg-warning/5 p-4 text-xs text-muted-foreground flex items-start gap-3">
        <Info className="h-4 w-4 text-warning shrink-0 mt-0.5" />
        <div className="space-y-1">
          <p className="font-semibold text-foreground">
            Illustrative Concept Preview — Milestone 6 Application Shell
          </p>
          <p>
            All information shown here is illustrative. No actual refund, replacement, order modification, or approval action is performed. Real decision workflows and synthetic commerce data will be introduced in Milestone 7.
          </p>
        </div>
      </div>

      <Card className="border-dashed">
        <CardHeader className="text-center pb-2">
          <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-xl bg-primary/10 text-primary">
            <ShieldAlert className="h-6 w-6" />
          </div>
          <CardTitle className="text-xl">Human Decision Workspace</CardTitle>
          <CardDescription className="max-w-md mx-auto">
            Future architecture designed to require explicit supervisor review and authorization before sensitive customer operations can be dispatched.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-6 pt-4">
          <div className="grid gap-4 sm:grid-cols-3 max-w-2xl mx-auto">
            <div className="rounded-lg border bg-card p-4 text-center">
              <FileCheck className="mx-auto mb-2 h-5 w-5 text-primary" />
              <div className="text-sm font-semibold">Evidence Review — Planned</div>
              <div className="text-xs text-muted-foreground mt-1">
                Will present retrieved policy passages and customer order timeline as verifiable context before decisions.
              </div>
            </div>
            <div className="rounded-lg border bg-card p-4 text-center">
              <ShieldAlert className="mx-auto mb-2 h-5 w-5 text-warning" />
              <div className="text-sm font-semibold">Eligibility Checks — Planned</div>
              <div className="text-xs text-muted-foreground mt-1">
                Will evaluate return windows, warranty status, and item conditions against deterministic business rules.
              </div>
            </div>
            <div className="rounded-lg border bg-card p-4 text-center">
              <CheckCircle2 className="mx-auto mb-2 h-5 w-5 text-success" />
              <div className="text-sm font-semibold">Approval Audit Trail — Planned</div>
              <div className="text-xs text-muted-foreground mt-1">
                Will log operator rationales, timestamps, and decision outcomes into an immutable audit history.
              </div>
            </div>
          </div>

          <div className="rounded-lg bg-muted/50 p-4 text-center text-xs text-muted-foreground max-w-lg mx-auto">
            <span className="font-semibold text-foreground">Implementation Status:</span> Backend approval endpoints, LangGraph human-in-the-loop gates, and execution safeguards are planned for future backend milestones. No transactions or actions are triggered in this shell preview.
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
