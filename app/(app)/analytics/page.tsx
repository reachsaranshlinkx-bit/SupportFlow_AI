'use client';

import * as React from 'react';
import {
  AreaChart,
  Area,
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
  CheckCircle2,
  Clock,
  Download,
  Inbox,
  Ticket,
} from 'lucide-react';

import { PageHeader } from '@/components/layout/page-header';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card';
import { StatCard } from '@/components/layout/stat-card';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import {
  computeAnalyticsDateRange,
  formatAnalyticsApiError,
  formatResponseDuration,
  type AnalyticsRangePreset,
} from '@/components/analytics/analytics-helpers';
import { getWorkspaceAnalytics } from '@/lib/api/analytics';
import { useAuth } from '@/lib/auth/use-auth';
import type { WorkspaceAnalyticsResponse } from '@/lib/types/analytics';

const tooltipStyle = {
  background: 'hsl(var(--popover))',
  border: '1px solid hsl(var(--border))',
  borderRadius: '8px',
  fontSize: '12px',
};

export default function AnalyticsPage() {
  const { activeWorkspace, isLoading: authLoading } = useAuth();
  const activeWorkspaceId = activeWorkspace?.workspace_id ?? null;

  const [preset, setPreset] = React.useState<AnalyticsRangePreset>('30d');
  const [data, setData] = React.useState<WorkspaceAnalyticsResponse | null>(null);
  const [isLoading, setIsLoading] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const genRef = React.useRef(0);
  const abortRef = React.useRef<AbortController | null>(null);

  const loadAnalytics = React.useCallback(
    (workspaceId: string, rangePreset: AnalyticsRangePreset) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      const gen = ++genRef.current;

      const { startDate, endDate } = computeAnalyticsDateRange(rangePreset);

      Promise.resolve().then(() => {
        if (controller.signal.aborted || genRef.current !== gen) return;
        setData(null);
        setIsLoading(true);
        setError(null);
      });

      getWorkspaceAnalytics(workspaceId, {
        startDate,
        endDate,
        signal: controller.signal,
      })
        .then((res) => {
          if (controller.signal.aborted || genRef.current !== gen) return;
          setData(res);
          setIsLoading(false);
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted || genRef.current !== gen) return;
          setIsLoading(false);
          setError(formatAnalyticsApiError(err));
        });
    },
    []
  );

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

    loadAnalytics(activeWorkspaceId, preset);
    return () => {
      abortRef.current?.abort();
      abortRef.current = null;
    };
  }, [activeWorkspaceId, preset, loadAnalytics]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Analytics"
        description="Workspace ticket cohort metrics and creation trends"
      >
        <Select
          value={preset}
          onValueChange={(val) => setPreset(val as AnalyticsRangePreset)}
          disabled={!activeWorkspaceId || isLoading}
        >
          <SelectTrigger className="h-8 w-[145px] text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="7d">Last 7 days</SelectItem>
            <SelectItem value="30d">Last 30 days</SelectItem>
            <SelectItem value="90d">Last 90 days</SelectItem>
          </SelectContent>
        </Select>
        <Button variant="outline" size="sm" disabled title="Export (Preview — Coming Soon)">
          <Download className="mr-2 h-4 w-4" />
          Export (Coming Soon)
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
              onClick={() => loadAnalytics(activeWorkspaceId, preset)}
              className="font-medium underline underline-offset-2"
            >
              Retry
            </button>
          )}
        </div>
      )}

      {authLoading || isLoading ? (
        <p className="text-sm text-muted-foreground">Loading workspace analytics...</p>
      ) : !activeWorkspaceId ? (
        <p className="text-sm text-muted-foreground">Select a workspace to view analytics.</p>
      ) : !data ? (
        <p className="text-sm text-muted-foreground">
          {error ? 'Analytics are currently unavailable.' : 'No analytics data available.'}
        </p>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard
              label="Tickets Created"
              value={String(data?.total_tickets ?? 0)}
              icon={Ticket}
              iconColor="text-primary"
            />
            <StatCard
              label="Currently Open (Cohort)"
              value={String(data?.open_tickets ?? 0)}
              icon={Inbox}
              iconColor="text-warning"
            />
            <StatCard
              label="Currently Resolved (Cohort)"
              value={String(data?.resolved_tickets ?? 0)}
              icon={CheckCircle2}
              iconColor="text-success"
            />
            <StatCard
              label="Avg First Public Agent Response"
              value={formatResponseDuration(data?.avg_first_response_seconds ?? null)}
              icon={Clock}
              iconColor="text-info"
            />
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Daily Ticket Creation Volume</CardTitle>
                <CardDescription className="text-xs">
                  Tickets created per day in the selected period
                </CardDescription>
              </CardHeader>
              <CardContent>
                {!data || data.daily_volume.length === 0 ? (
                  <p className="py-12 text-center text-xs text-muted-foreground">
                    No tickets created in this period.
                  </p>
                ) : (
                  <ResponsiveContainer width="100%" height={260}>
                    <AreaChart data={data.daily_volume} margin={{ left: -20, right: 8, top: 8 }}>
                      <defs>
                        <linearGradient id="gTraffic" x1="0" y1="0" x2="0" y2="1">
                          <stop offset="0%" stopColor="hsl(var(--chart-1))" stopOpacity={0.3} />
                          <stop offset="100%" stopColor="hsl(var(--chart-1))" stopOpacity={0} />
                        </linearGradient>
                      </defs>
                      <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
                      <XAxis dataKey="date" stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                      <YAxis allowDecimals={false} stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                      <Tooltip contentStyle={tooltipStyle} />
                      <Area type="monotone" dataKey="count" stroke="hsl(var(--chart-1))" strokeWidth={2} fill="url(#gTraffic)" />
                    </AreaChart>
                  </ResponsiveContainer>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="text-base">Ticket Category Distribution</CardTitle>
                <CardDescription className="text-xs">
                  Breakdown by category for tickets created in the selected period
                </CardDescription>
              </CardHeader>
              <CardContent>
                {!data || data.category_distribution.length === 0 ? (
                  <p className="py-12 text-center text-xs text-muted-foreground">
                    No category data in this period.
                  </p>
                ) : (
                  <ResponsiveContainer width="100%" height={260}>
                    <BarChart data={data.category_distribution} margin={{ left: -20, right: 8, top: 8 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
                      <XAxis dataKey="category" stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                      <YAxis allowDecimals={false} stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                      <Tooltip contentStyle={tooltipStyle} />
                      <Bar dataKey="count" fill="hsl(var(--chart-2))" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                )}
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <Card className="opacity-75">
              <CardHeader>
                <CardTitle className="text-sm">CSAT & Satisfaction (Preview — Coming Soon)</CardTitle>
                <CardDescription className="text-xs">
                  Customer satisfaction surveys are not yet tracked in the database.
                </CardDescription>
              </CardHeader>
            </Card>
            <Card className="opacity-75">
              <CardHeader>
                <CardTitle className="text-sm">AI Resolution & Accuracy (Preview — Coming Soon)</CardTitle>
                <CardDescription className="text-xs">
                  AI resolution attribution is not yet tracked on tickets.
                </CardDescription>
              </CardHeader>
            </Card>
            <Card className="opacity-75">
              <CardHeader>
                <CardTitle className="text-sm">SLA Compliance (Preview — Coming Soon)</CardTitle>
                <CardDescription className="text-xs">
                  SLA compliance requires historical resolution timestamps.
                </CardDescription>
              </CardHeader>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
