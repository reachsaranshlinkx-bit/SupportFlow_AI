'use client';

import * as React from 'react';
import Link from 'next/link';
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
} from 'recharts';
import {
  AlertCircle,
  ArrowRight,
  Clock,
  Flame,
  Inbox,
  Timer,
} from 'lucide-react';

import { PageHeader } from '@/components/layout/page-header';
import { StatCard } from '@/components/layout/stat-card';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  CardDescription,
} from '@/components/ui/card';
import {
  buildPriorityDistribution,
  buildStatusDistribution,
  formatDashboardApiError,
  formatSlaLabel,
  isActionableAttentionTicket,
  type DistributionPoint,
} from '@/components/dashboard/dashboard-helpers';
import { getWorkspaceAnalytics } from '@/lib/api/analytics';
import { listTickets } from '@/lib/api/tickets';
import { useAuth } from '@/lib/auth/use-auth';
import type { CategoryDistributionPoint } from '@/lib/types/analytics';
import type { TicketResponse } from '@/lib/types/tickets';

const tooltipStyle = {
  background: 'hsl(var(--popover))',
  border: '1px solid hsl(var(--border))',
  borderRadius: '8px',
  fontSize: '12px',
};

interface DashboardData {
  totalTickets: number;
  openTickets: number;
  pendingTickets: number;
  urgentTickets: number;
  highPriorityTickets: number;
  priorityDistribution: DistributionPoint[];
  statusDistribution: DistributionPoint[];
  categoryDistribution: CategoryDistributionPoint[];
  queuePreview: TicketResponse[];
}

export default function DashboardPage() {
  const { activeWorkspace, isLoading: authLoading } = useAuth();
  const activeWorkspaceId = activeWorkspace?.workspace_id ?? null;

  const [data, setData] = React.useState<DashboardData | null>(null);
  const [isLoading, setIsLoading] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const genRef = React.useRef(0);
  const abortRef = React.useRef<AbortController | null>(null);

  const loadDashboard = React.useCallback((workspaceId: string) => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const gen = ++genRef.current;

    Promise.resolve().then(() => {
      if (controller.signal.aborted || genRef.current !== gen) return;
      setData(null);
      setIsLoading(true);
      setError(null);
    });

    Promise.all([
      listTickets(workspaceId, { limit: 20, signal: controller.signal }),
      listTickets(workspaceId, { limit: 1, status: 'open', signal: controller.signal }),
      listTickets(workspaceId, { limit: 1, status: 'pending', signal: controller.signal }),
      listTickets(workspaceId, { limit: 1, status: 'resolved', signal: controller.signal }),
      listTickets(workspaceId, { limit: 1, status: 'closed', signal: controller.signal }),
      listTickets(workspaceId, { limit: 1, priority: 'urgent', signal: controller.signal }),
      listTickets(workspaceId, { limit: 1, priority: 'high', signal: controller.signal }),
      listTickets(workspaceId, { limit: 1, priority: 'normal', signal: controller.signal }),
      listTickets(workspaceId, { limit: 1, priority: 'low', signal: controller.signal }),
      getWorkspaceAnalytics(workspaceId, { signal: controller.signal }),
    ])
      .then(
        ([
          queueRes,
          openRes,
          pendingRes,
          resolvedRes,
          closedRes,
          urgentRes,
          highRes,
          normalRes,
          lowRes,
          analyticsRes,
        ]) => {
          if (controller.signal.aborted || genRef.current !== gen) return;

          setData({
            totalTickets: queueRes.total,
            openTickets: openRes.total,
            pendingTickets: pendingRes.total,
            urgentTickets: urgentRes.total,
            highPriorityTickets: highRes.total,
            priorityDistribution: buildPriorityDistribution({
              urgent: urgentRes.total,
              high: highRes.total,
              normal: normalRes.total,
              low: lowRes.total,
            }),
            statusDistribution: buildStatusDistribution({
              open: openRes.total,
              pending: pendingRes.total,
              resolved: resolvedRes.total,
              closed: closedRes.total,
            }),
            categoryDistribution: analyticsRes.category_distribution,
            queuePreview: queueRes.items,
          });
          setIsLoading(false);
        }
      )
      .catch((err: unknown) => {
        if (controller.signal.aborted || genRef.current !== gen) return;
        setIsLoading(false);
        setError(formatDashboardApiError(err));
      });
  }, []);

  React.useEffect(() => {
    if (!activeWorkspaceId) {
      abortRef.current?.abort();
      abortRef.current = null;
      genRef.current += 1;
      Promise.resolve().then(() => {
        setData(null);
        setIsLoading(false);
        setError(null);
      });
      return;
    }

    loadDashboard(activeWorkspaceId);
    return () => {
      abortRef.current?.abort();
      abortRef.current = null;
    };
  }, [activeWorkspaceId, loadDashboard]);

  const urgentOrHighTotal = data
    ? data.urgentTickets + data.highPriorityTickets
    : 0;
  const openPct =
    data && data.totalTickets > 0
      ? Math.round((data.openTickets / data.totalTickets) * 100)
      : 0;
  const previewAttentionTickets = React.useMemo(() => {
    if (!data) return [];
    const now = new Date();
    return data.queuePreview.filter((t) => isActionableAttentionTicket(t, now));
  }, [data]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Operations Dashboard"
        description="Live workspace ticket queue, priority breakdown, and 30-day category analytics"
      >
        <Button asChild size="sm" className="gap-1.5 h-8 text-xs font-medium">
          <Link href="/tickets">
            <span>Open Resolution Workspace</span>
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </Button>
      </PageHeader>

      {error && (
        <div className="flex items-center justify-between rounded-lg border border-destructive/40 bg-destructive/10 px-4 py-2.5 text-xs text-destructive">
          <span className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            {error}
          </span>
          {activeWorkspaceId && (
            <button
              type="button"
              onClick={() => loadDashboard(activeWorkspaceId)}
              className="font-medium underline underline-offset-2"
            >
              Retry
            </button>
          )}
        </div>
      )}

      {authLoading || isLoading ? (
        <p className="text-sm text-muted-foreground">Loading workspace dashboard...</p>
      ) : !activeWorkspaceId ? (
        <p className="text-sm text-muted-foreground">Select a workspace to view the dashboard.</p>
      ) : !data ? (
        <p className="text-sm text-muted-foreground">
          {error ? 'Dashboard data is currently unavailable.' : 'No dashboard data available.'}
        </p>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard
              label="Total Queue Volume"
              value={String(data.totalTickets)}
              delta="All non-deleted tickets"
              deltaType="neutral"
              icon={Inbox}
              iconColor="text-primary"
            />
            <StatCard
              label="Open Tickets"
              value={String(data.openTickets)}
              delta={`${openPct}% of queue`}
              deltaType="neutral"
              icon={Clock}
              iconColor="text-blue-500"
            />
            <StatCard
              label="Pending Tickets"
              value={String(data.pendingTickets)}
              delta="Awaiting response"
              deltaType="neutral"
              icon={AlertCircle}
              iconColor="text-amber-500"
            />
            <StatCard
              label="Urgent & High Priority"
              value={String(urgentOrHighTotal)}
              delta={`${data.urgentTickets} urgent · ${data.highPriorityTickets} high`}
              deltaType={urgentOrHighTotal > 0 ? 'down' : 'neutral'}
              icon={Flame}
              iconColor="text-rose-500"
            />
          </div>

          <Card className="border-warning/30 bg-warning/5">
            <CardHeader className="pb-2">
              <CardTitle className="flex items-center gap-2 text-base">
                <Timer className="h-4 w-4 text-warning" />
                Operational Attention (Displayed Queue — Top {data.queuePreview.length})
              </CardTitle>
              <CardDescription className="text-xs">
                SLA at-risk/breached or urgent tickets within the currently loaded queue preview
              </CardDescription>
            </CardHeader>
            <CardContent>
              {previewAttentionTickets.length === 0 ? (
                <p className="text-xs text-muted-foreground">
                  No SLA breaches, at-risk deadlines, or urgent tickets in the displayed queue.
                </p>
              ) : (
                <ul className="divide-y">
                  {previewAttentionTickets.slice(0, 5).map((t) => (
                    <li key={t.id} className="flex items-center justify-between py-2 text-xs">
                      <Link href={`/tickets/${t.id}`} className="font-medium hover:underline">
                        {t.display_id} · {t.subject}
                      </Link>
                      <Badge variant="outline" className="text-[10px]">
                        {formatSlaLabel(t.sla_deadline)}
                      </Badge>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Priority Distribution</CardTitle>
                <CardDescription className="text-xs">Workspace-wide ticket totals</CardDescription>
              </CardHeader>
              <CardContent>
                <ResponsiveContainer width="100%" height={220}>
                  <BarChart data={data.priorityDistribution} margin={{ left: -20, right: 8, top: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
                    <XAxis dataKey="name" stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                    <YAxis allowDecimals={false} stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                    <Tooltip contentStyle={tooltipStyle} />
                    <Bar dataKey="count" fill="hsl(var(--chart-1))" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="text-base">Status Distribution</CardTitle>
                <CardDescription className="text-xs">Workspace-wide ticket totals</CardDescription>
              </CardHeader>
              <CardContent>
                <ResponsiveContainer width="100%" height={220}>
                  <BarChart data={data.statusDistribution} margin={{ left: -20, right: 8, top: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
                    <XAxis dataKey="name" stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                    <YAxis allowDecimals={false} stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                    <Tooltip contentStyle={tooltipStyle} />
                    <Bar dataKey="count" fill="hsl(var(--chart-2))" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="text-base">Category Distribution (Last 30 days)</CardTitle>
                <CardDescription className="text-xs">Tickets created in the last 30 days</CardDescription>
              </CardHeader>
              <CardContent>
                {data.categoryDistribution.length === 0 ? (
                  <p className="py-12 text-center text-xs text-muted-foreground">
                    No tickets created in the last 30 days.
                  </p>
                ) : (
                  <ResponsiveContainer width="100%" height={220}>
                    <BarChart data={data.categoryDistribution} margin={{ left: -20, right: 8, top: 8 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
                      <XAxis dataKey="category" stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                      <YAxis allowDecimals={false} stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                      <Tooltip contentStyle={tooltipStyle} />
                      <Bar dataKey="count" fill="hsl(var(--chart-3))" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                )}
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader>
                <CardTitle className="text-base">Ticket Queue Preview</CardTitle>
                <CardDescription className="text-xs">
                  Showing up to 20 recent workspace tickets
                </CardDescription>
              </CardHeader>
              <CardContent>
                {data.queuePreview.length === 0 ? (
                  <p className="py-8 text-center text-xs text-muted-foreground">
                    No tickets found in this workspace.
                  </p>
                ) : (
                  <ul className="divide-y">
                    {data.queuePreview.map((t) => (
                      <li key={t.id} className="flex items-center justify-between gap-4 py-2.5 text-sm">
                        <div className="min-w-0">
                          <Link href={`/tickets/${t.id}`} className="font-medium hover:underline truncate block">
                            {t.display_id} · {t.subject}
                          </Link>
                          <p className="text-xs text-muted-foreground">
                            {t.category} · {t.assigned_agent?.full_name ?? 'Unassigned'} · {new Date(t.created_at).toLocaleDateString()}
                          </p>
                        </div>
                        <div className="flex shrink-0 items-center gap-1.5">
                          <Badge variant="outline" className="text-[10px] capitalize">{t.priority}</Badge>
                          <Badge variant="secondary" className="text-[10px] capitalize">{t.status}</Badge>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>

            <Card className="opacity-75">
              <CardHeader>
                <CardTitle className="text-base">Activity, Approvals & Workflows (Preview — Coming Soon)</CardTitle>
                <CardDescription className="text-xs">
                  Unified recent activity, pending approvals, and workflow execution logs are not yet backed by workspace APIs.
                </CardDescription>
              </CardHeader>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
