'use client';

import {
  Search,
  Filter,
  Download,
  CheckCircle2,
  XCircle,
  Loader2,
  Workflow,
  Clock,
  Zap,
  TrendingUp,
} from 'lucide-react';

import { PageHeader } from '@/components/layout/page-header';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { Separator } from '@/components/ui/separator';
import { StatCard } from '@/components/layout/stat-card';
import { StatusPill, statusTone } from '@/components/layout/status-pill';
import { workflowLogs } from '@/lib/mock-data';
import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
} from 'recharts';

const runTrend = [
  { hour: '00', runs: 12 },
  { hour: '03', runs: 4 },
  { hour: '06', runs: 18 },
  { hour: '09', runs: 47 },
  { hour: '12', runs: 63 },
  { hour: '15', runs: 52 },
  { hour: '18', runs: 34 },
  { hour: '21', runs: 22 },
];

const statusIcon = {
  success: CheckCircle2,
  failed: XCircle,
  running: Loader2,
};

const tooltipStyle = {
  background: 'hsl(var(--popover))',
  border: '1px solid hsl(var(--border))',
  borderRadius: '8px',
  fontSize: '12px',
};

export default function WorkflowLogsPage() {
  const successCount = workflowLogs.filter((w) => w.status === 'success').length;
  const failedCount = workflowLogs.filter((w) => w.status === 'failed').length;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Workflow Logs"
        description="Monitor automated workflow executions and their outcomes"
      >
        <Button variant="outline" size="sm">
          <Filter className="mr-2 h-4 w-4" />
          Filter
        </Button>
        <Button variant="outline" size="sm">
          <Download className="mr-2 h-4 w-4" />
          Export
        </Button>
      </PageHeader>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Total Runs (24h)" value="252" delta="11%" deltaType="up" icon={Workflow} iconColor="text-primary" />
        <StatCard label="Successful" value={String(successCount)} delta="96%" deltaType="up" icon={CheckCircle2} iconColor="text-success" />
        <StatCard label="Failed" value={String(failedCount)} delta="2%" deltaType="down" icon={XCircle} iconColor="text-destructive" />
        <StatCard label="Avg Duration" value="1.1s" delta="0.3s" deltaType="up" icon={Clock} iconColor="text-warning" />
      </div>

      {/* Run trend */}
      <Card>
        <CardHeader className="flex-row items-center justify-between space-y-0">
          <div>
            <CardTitle className="text-base">Execution Volume</CardTitle>
            <CardDescription className="text-xs">Workflow runs over the last 24 hours</CardDescription>
          </div>
          <div className="flex items-center gap-1 text-xs text-success">
            <TrendingUp className="h-4 w-4" />
            +18%
          </div>
        </CardHeader>
        <CardContent>
          <ResponsiveContainer width="100%" height={200}>
            <AreaChart data={runTrend} margin={{ left: -20, right: 8, top: 8 }}>
              <defs>
                <linearGradient id="gRuns" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="hsl(var(--chart-1))" stopOpacity={0.3} />
                  <stop offset="100%" stopColor="hsl(var(--chart-1))" stopOpacity={0} />
                </linearGradient>
              </defs>
              <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
              <XAxis dataKey="hour" stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
              <YAxis stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
              <Tooltip contentStyle={tooltipStyle} />
              <Area type="monotone" dataKey="runs" stroke="hsl(var(--chart-1))" strokeWidth={2} fill="url(#gRuns)" />
            </AreaChart>
          </ResponsiveContainer>
        </CardContent>
      </Card>

      {/* Logs table */}
      <Card className="overflow-hidden">
        <div className="border-b p-4">
          <div className="relative max-w-sm">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <Input placeholder="Search by workflow or trigger..." className="h-9 pl-9" />
          </div>
        </div>
        <div className="overflow-x-auto scrollbar-thin">
          <table className="w-full text-sm">
            <thead className="border-b bg-muted/40">
              <tr className="text-left text-xs text-muted-foreground">
                <th className="px-4 py-3 font-medium">Run ID</th>
                <th className="px-4 py-3 font-medium">Workflow</th>
                <th className="hidden px-4 py-3 font-medium md:table-cell">Trigger</th>
                <th className="px-4 py-3 font-medium">Status</th>
                <th className="hidden px-4 py-3 font-medium lg:table-cell">Steps</th>
                <th className="hidden px-4 py-3 font-medium lg:table-cell">Duration</th>
                <th className="px-4 py-3 font-medium">Timestamp</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {workflowLogs.map((w) => {
                const Icon = statusIcon[w.status];
                return (
                  <tr key={w.id} className="transition-colors hover:bg-accent/40">
                    <td className="px-4 py-3 font-mono text-xs text-muted-foreground">
                      {w.id}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-2.5">
                        <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary/10 text-primary">
                          <Zap className="h-4 w-4" />
                        </div>
                        <span className="font-medium text-sm">{w.workflow}</span>
                      </div>
                    </td>
                    <td className="hidden px-4 py-3 text-xs text-muted-foreground md:table-cell">
                      {w.trigger}
                    </td>
                    <td className="px-4 py-3">
                      <StatusPill tone={statusTone(w.status)} dot>
                        <Icon
                          className={`h-3 w-3 ${w.status === 'running' ? 'animate-spin' : ''}`}
                        />
                        {w.status}
                      </StatusPill>
                    </td>
                    <td className="hidden px-4 py-3 text-xs text-muted-foreground lg:table-cell">
                      {w.steps} steps
                    </td>
                    <td className="hidden px-4 py-3 text-xs text-muted-foreground lg:table-cell">
                      {w.duration}
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-muted-foreground">
                      {w.timestamp}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
