'use client';
import { RecentActivityFeed } from '@/components/dashboard/recent-activity-feed';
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
  PieChart,
  Pie,
  Cell,
} from 'recharts';
import {
  Inbox,
  Clock,
  AlertCircle,
  ShieldAlert,
  ArrowRight,
  Flame,
  Timer,
  ChevronRight,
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
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import {
  getAllTickets,
  getDashboardMetrics,
  formatCurrency,
  formatSlaRemaining,
  getTicketStatusBadge,
  getTicketPriorityBadge,
  getTicketCategoryLabel,
} from '@/lib/demo/demo-helpers';

export default function DashboardPage() {
  const mounted = React.useSyncExternalStore(
    () => () => { },
    () => true,
    () => false
  );

  const metrics = React.useMemo(() => getDashboardMetrics(), []);
  const tickets = React.useMemo(() => getAllTickets(), []);

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <PageHeader
        title="Operations Dashboard"
        description="Operational overview and investigation workloads derived from synthetic e-commerce scenario fixtures."
      >
        <div className="flex flex-wrap items-center gap-2">
          <Badge
            variant="outline"
            className="text-[10px] uppercase font-mono border-warning/40 bg-warning/10 text-warning font-semibold h-7 px-2"
          >
            Demo Environment
          </Badge>
          <Button asChild size="sm" className="gap-1.5 h-8 text-xs font-medium">
            <Link href="/tickets">
              <span>Open Resolution Workspace</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </Button>
        </div>
      </PageHeader>

      {/* Operational KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Total Queue Volume"
          value={metrics.totalTickets.toString()}
          delta="100% in triage"
          deltaType="neutral"
          icon={Inbox}
          iconColor="text-primary"
        />
        <StatCard
          label="Open Tickets"
          value={metrics.openTickets.toString()}
          delta={`${Math.round((metrics.openTickets / metrics.totalTickets) * 100)}% of queue`}
          deltaType="neutral"
          icon={Clock}
          iconColor="text-blue-500"
        />
        <StatCard
          label="Pending Tickets"
          value={metrics.pendingTickets.toString()}
          delta="Awaiting carrier/customer"
          deltaType="neutral"
          icon={AlertCircle}
          iconColor="text-amber-500"
        />
        <StatCard
          label="Urgent & High Priority"
          value={metrics.urgentOrHighTickets.toString()}
          delta={`${metrics.urgentTickets} urgent · ${metrics.highPriorityTickets} high`}
          deltaType="down"
          icon={Flame}
          iconColor="text-rose-500"
        />
      </div>

      {/* Operational Attention & Insights Alert Box */}
      <div className="rounded-xl border border-warning/30 bg-warning/5 p-4 md:p-5">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              <ShieldAlert className="h-4 w-4 text-warning" />
              <h2 className="text-sm font-semibold text-foreground">
                Attention Required: Critical SLA & Supervisor Approvals
              </h2>
              <Badge variant="outline" className="text-[10px] font-mono border-warning/40 text-warning">
                Action Items ({metrics.atRiskSlaTickets + metrics.requiresApprovalTickets})
              </Badge>
            </div>
            <p className="text-xs text-muted-foreground leading-relaxed">
              {metrics.atRiskSlaTickets} tickets are nearing their SLA
              deadlines and {metrics.requiresApprovalTickets} high-value
              resolution actions require supervisor review before execution.
            </p>
          </div>
          <Button asChild variant="outline" size="sm" className="h-8 text-xs shrink-0 border-warning/40 hover:bg-warning/10">
            <Link href="/tickets/tkt_1041">
              <span>View Most Urgent (TKT-1041)</span>
              <ArrowRight className="h-3.5 w-3.5 ml-1.5" />
            </Link>
          </Button>
        </div>

        {/* Quick action alert cards */}
        <div className="mt-3.5 grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
          {/* Item 1: TKT-1041 */}
          <Link
            href="/tickets/tkt_1041"
            className="group flex flex-col justify-between rounded-lg border border-border/70 bg-card/80 p-3 hover:border-warning hover:bg-card transition-all"
          >
            <div className="flex items-start justify-between gap-2">
              <span className="font-mono text-xs font-bold text-foreground group-hover:text-primary">
                TKT-1041
              </span>
              <Badge variant="destructive" className="text-[9px] px-1.5 py-0 h-4 font-mono uppercase">
                18m SLA Remaining
              </Badge>
            </div>
            <p className="text-xs text-foreground/90 font-medium line-clamp-1 mt-1">
              Espresso machine tracking stalled 5 days
            </p>
            <div className="flex items-center justify-between text-[11px] text-muted-foreground pt-2 mt-1 border-t border-border/40">
              <span>Marcus Vance · $249.00</span>
              <span className="text-primary font-medium flex items-center gap-0.5">
                Investigate <ChevronRight className="h-3 w-3" />
              </span>
            </div>
          </Link>

          {/* Item 2: TKT-1042 */}
          <Link
            href="/tickets/tkt_1042"
            className="group flex flex-col justify-between rounded-lg border border-border/70 bg-card/80 p-3 hover:border-warning hover:bg-card transition-all"
          >
            <div className="flex items-start justify-between gap-2">
              <span className="font-mono text-xs font-bold text-foreground group-hover:text-primary">
                TKT-1042
              </span>
              <Badge variant="warning" className="text-[9px] px-1.5 py-0 h-4 font-mono uppercase">
                Approval Required
              </Badge>
            </div>
            <p className="text-xs text-foreground/90 font-medium line-clamp-1 mt-1">
              Torn collar seam on cashmere sweater
            </p>
            <div className="flex items-center justify-between text-[11px] text-muted-foreground pt-2 mt-1 border-t border-border/40">
              <span>Emily Watson · $148.00 Replacement</span>
              <span className="text-primary font-medium flex items-center gap-0.5">
                Review <ChevronRight className="h-3 w-3" />
              </span>
            </div>
          </Link>

          {/* Item 3: TKT-1037 */}
          <Link
            href="/tickets/tkt_1037"
            className="group flex flex-col justify-between rounded-lg border border-border/70 bg-card/80 p-3 hover:border-warning hover:bg-card transition-all"
          >
            <div className="flex items-start justify-between gap-2">
              <span className="font-mono text-xs font-bold text-foreground group-hover:text-primary">
                TKT-1037
              </span>
              <Badge variant="secondary" className="text-[9px] px-1.5 py-0 h-4 font-mono uppercase">
                Warranty RMA
              </Badge>
            </div>
            <p className="text-xs text-foreground/90 font-medium line-clamp-1 mt-1">
              Studio headphones left ear cup failure
            </p>
            <div className="flex items-center justify-between text-[11px] text-muted-foreground pt-2 mt-1 border-t border-border/40">
              <span>James Wilson · Replacement</span>
              <span className="text-primary font-medium flex items-center gap-0.5">
                Review <ChevronRight className="h-3 w-3" />
              </span>
            </div>
          </Link>
        </div>
      </div>

      {/* Distribution Charts Row */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {/* Category Breakdown (2 Cols) */}
        <Card className="lg:col-span-2">
          <CardHeader className="flex-row items-center justify-between space-y-0 pb-2">
            <div>
              <CardTitle className="text-base font-semibold">
                Ticket Category Breakdown
              </CardTitle>
              <CardDescription className="text-xs">
                Distribution across 6 synthetic e-commerce operational issue types
              </CardDescription>
            </div>
            <Badge variant="outline" className="text-[10px] font-mono">
              6 Categories
            </Badge>
          </CardHeader>
          <CardContent>
            {mounted ? (
              <ResponsiveContainer width="100%" height={260}>
                <BarChart
                  data={metrics.categoryDistribution}
                  layout="vertical"
                  margin={{ left: 24, right: 16, top: 12, bottom: 4 }}
                >
                  <CartesianGrid
                    strokeDasharray="3 3"
                    stroke="hsl(var(--border))"
                    horizontal={false}
                  />
                  <XAxis
                    type="number"
                    domain={[0, 2]}
                    stroke="hsl(var(--muted-foreground))"
                    fontSize={11}
                    tickLine={false}
                    axisLine={false}
                    allowDecimals={false}
                  />
                  <YAxis
                    type="category"
                    dataKey="label"
                    stroke="hsl(var(--muted-foreground))"
                    fontSize={11}
                    tickLine={false}
                    axisLine={false}
                    width={110}
                  />
                  <Tooltip
                    cursor={{ fill: 'hsl(var(--accent)/0.3)' }}
                    contentStyle={{
                      background: 'hsl(var(--popover))',
                      border: '1px solid hsl(var(--border))',
                      borderRadius: '8px',
                      fontSize: '12px',
                    }}
                    formatter={(value) => [
                      `${value} Ticket (${Math.round((Number(value) / metrics.totalTickets) * 100)}%)`,
                      'Count',
                    ]}
                  />
                  <Bar
                    dataKey="count"
                    radius={[0, 4, 4, 0]}
                    barSize={18}
                  >
                    {metrics.categoryDistribution.map((entry) => (
                      <Cell key={entry.key} fill={entry.color} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-[260px] flex items-center justify-center text-xs text-muted-foreground">
                Loading category chart...
              </div>
            )}
          </CardContent>
        </Card>

        {/* Communication Channel Mix (1 Col) */}
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base font-semibold">
              Channel Distribution
            </CardTitle>
            <CardDescription className="text-xs">
              Incoming ticket sources across channels
            </CardDescription>
          </CardHeader>
          <CardContent>
            {mounted ? (
              <ResponsiveContainer width="100%" height={170}>
                <PieChart>
                  <Pie
                    data={metrics.channelDistribution}
                    dataKey="count"
                    nameKey="label"
                    innerRadius={46}
                    outerRadius={68}
                    paddingAngle={4}
                    strokeWidth={0}
                  >
                    {metrics.channelDistribution.map((entry) => (
                      <Cell key={entry.key} fill={entry.color} />
                    ))}
                  </Pie>
                  <Tooltip
                    contentStyle={{
                      background: 'hsl(var(--popover))',
                      border: '1px solid hsl(var(--border))',
                      borderRadius: '8px',
                      fontSize: '12px',
                    }}
                    formatter={(val, name) => [
                      `${val} (${Math.round((Number(val) / metrics.totalTickets) * 100)}%)`,
                      String(name),
                    ]}
                  />
                </PieChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-[170px] flex items-center justify-center text-xs text-muted-foreground">
                Loading channel mix...
              </div>
            )}

            <div className="mt-2 space-y-1.5 border-t border-border/40 pt-2.5">
              {metrics.channelDistribution.map((c) => (
                <div key={c.key} className="flex items-center justify-between text-xs">
                  <div className="flex items-center gap-2">
                    <span
                      className="h-2.5 w-2.5 rounded-sm shrink-0"
                      style={{ background: c.color }}
                    />
                    <span className="text-muted-foreground">{c.label}</span>
                  </div>
                  <span className="font-mono font-medium text-foreground">
                    {c.count} ({c.percentage}%)
                  </span>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      </div>

      {/* SLA Health Snapshot & Commerce Context Cards */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {/* SLA Health Snapshot Card */}
        <Card className="lg:col-span-2">
          <CardHeader className="flex-row items-center justify-between space-y-0 pb-2">
            <div>
              <CardTitle className="text-base font-semibold">
                SLA Health & Resolution Status
              </CardTitle>
              <CardDescription className="text-xs">
                Fixture countdown snapshots across active tickets
              </CardDescription>
            </div>
            <Badge variant="outline" className="text-[10px] font-mono">
              Snapshot Only
            </Badge>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-center">
                <span className="text-xl font-bold font-mono text-destructive">1</span>
                <p className="text-[11px] font-medium text-foreground mt-0.5">Critical (&le; 30m)</p>
                <p className="text-[10px] text-muted-foreground">TKT-1041 (18m)</p>
              </div>
              <div className="rounded-lg border border-warning/30 bg-warning/5 p-3 text-center">
                <span className="text-xl font-bold font-mono text-warning">1</span>
                <p className="text-[11px] font-medium text-foreground mt-0.5">Warning (31-60m)</p>
                <p className="text-[10px] text-muted-foreground">TKT-1042 (48m)</p>
              </div>
              <div className="rounded-lg border border-blue-500/30 bg-blue-500/5 p-3 text-center">
                <span className="text-xl font-bold font-mono text-blue-500">4</span>
                <p className="text-[11px] font-medium text-foreground mt-0.5">Healthy (&gt; 60m)</p>
                <p className="text-[10px] text-muted-foreground">72m to 215m</p>
              </div>
              <div className="rounded-lg border border-border/80 bg-muted/20 p-3 text-center">
                <span className="text-xl font-bold font-mono text-muted-foreground">0</span>
                <p className="text-[11px] font-medium text-foreground mt-0.5">Breached</p>
                <p className="text-[10px] text-muted-foreground">No missed SLAs</p>
              </div>
            </div>

            <p className="text-[11px] text-muted-foreground italic leading-relaxed border-t border-border/40 pt-2.5">
              * Note: SLA remaining values reflect deterministic timestamps captured in the synthetic fixtures. They demonstrate SLA countdown presentation and are not connected to a live streaming polling cron.
            </p>
          </CardContent>
        </Card>

        {/* Associated Order Value Context Card */}
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base font-semibold">
              Associated Order Value
            </CardTitle>
            <CardDescription className="text-xs">
              Total order value associated with the demo ticket queue
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3.5">
            <div className="rounded-lg bg-primary/5 border border-primary/20 p-3.5 space-y-1">
              <span className="text-[11px] font-medium text-muted-foreground">
                Total Order Value in Demo Queue
              </span>
              <div className="text-2xl font-bold font-mono text-primary">
                {formatCurrency(metrics.totalOrderValueMinor, 'USD')}
              </div>
              <span className="text-[10px] text-muted-foreground block">
                Across {metrics.uniqueOrderCount} unique orders (ORD-86102 through ORD-89350)
              </span>
            </div>

            <div className="space-y-2 text-xs">
              <div className="flex items-center justify-between text-muted-foreground">
                <span>Supervisor Review Gated:</span>
                <span className="font-semibold text-foreground">
                  {metrics.requiresApprovalTickets} of {metrics.totalTickets} Tickets
                </span>
              </div>
              <div className="flex items-center justify-between text-muted-foreground">
                <span>Autonomous Action Eligible:</span>
                <span className="font-semibold text-success">
                  {metrics.totalTickets - metrics.requiresApprovalTickets} Tickets
                </span>
              </div>
              <div className="flex items-center justify-between text-muted-foreground">
                <span>VIP Tier Customers:</span>
                <span className="font-semibold text-foreground">
                  2 (Emily Watson, Sophia Chen)
                </span>
              </div>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Recent Tickets Table */}
      <Card>
        <CardHeader className="flex-row items-center justify-between space-y-0">
          <div>
            <CardTitle className="text-base font-semibold">
              Synthetic E-Commerce Tickets
            </CardTitle>
            <CardDescription className="text-xs">
              All 6 active tickets in the current test environment
            </CardDescription>
          </div>
          <Button asChild variant="ghost" size="sm" className="h-8 text-xs text-muted-foreground hover:text-foreground">
            <Link href="/tickets">
              <span>View in Workspace</span>
              <ArrowRight className="h-3.5 w-3.5 ml-1" />
            </Link>
          </Button>
        </CardHeader>
        <CardContent className="p-0">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-border/80 bg-muted/40 font-medium text-muted-foreground">
                <tr>
                  <th className="py-2.5 px-4 font-semibold">Ticket</th>
                  <th className="py-2.5 px-4 font-semibold">Customer</th>
                  <th className="py-2.5 px-4 font-semibold">Subject</th>
                  <th className="py-2.5 px-4 font-semibold">Category</th>
                  <th className="py-2.5 px-4 font-semibold">Priority</th>
                  <th className="py-2.5 px-4 font-semibold">Status</th>
                  <th className="py-2.5 px-4 font-semibold">SLA Remaining</th>
                  <th className="py-2.5 px-4 font-semibold text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40">
                {tickets.map((t) => {
                  const statusInfo = getTicketStatusBadge(t.status);
                  const priorityInfo = getTicketPriorityBadge(t.priority);
                  const slaInfo = formatSlaRemaining(t.slaRemainingMinutes);
                  const categoryLabel = getTicketCategoryLabel(t.category);

                  return (
                    <tr
                      key={t.id}
                      className="group transition-colors hover:bg-muted/30"
                    >
                      <td className="py-3 px-4 font-mono font-bold text-foreground">
                        <Link
                          href={`/tickets/${t.id}`}
                          className="hover:text-primary transition-colors flex items-center gap-1"
                        >
                          <span>{t.displayId}</span>
                        </Link>
                      </td>
                      <td className="py-3 px-4">
                        <div className="flex items-center gap-2">
                          <Avatar className="h-6 w-6">
                            <AvatarFallback className="text-[10px] bg-primary/10 text-primary font-semibold">
                              {t.customer.avatar}
                            </AvatarFallback>
                          </Avatar>
                          <div className="min-w-0">
                            <span className="font-medium text-foreground block truncate max-w-[120px]">
                              {t.customer.name}
                            </span>
                            <span className="text-[10px] text-muted-foreground font-mono">
                              {t.customer.tier}
                            </span>
                          </div>
                        </div>
                      </td>
                      <td className="py-3 px-4 max-w-xs">
                        <p className="truncate font-medium text-foreground">
                          {t.subject}
                        </p>
                        {t.order && (
                          <span className="text-[10px] text-muted-foreground font-mono">
                            {t.order.orderNumber} ({formatCurrency(t.order.totalMinor, t.order.currency)})
                          </span>
                        )}
                      </td>
                      <td className="py-3 px-4">
                        <Badge variant="secondary" className="text-[10px] font-normal">
                          {categoryLabel}
                        </Badge>
                      </td>
                      <td className="py-3 px-4">
                        <Badge
                          variant={
                            priorityInfo.tone === 'destructive'
                              ? 'destructive'
                              : priorityInfo.tone === 'warning'
                                ? 'warning'
                                : 'outline'
                          }
                          className="text-[10px] font-normal"
                        >
                          {priorityInfo.label}
                        </Badge>
                      </td>
                      <td className="py-3 px-4">
                        <Badge
                          variant={statusInfo.tone === 'success' ? 'success' : 'outline'}
                          className="text-[10px] font-normal"
                        >
                          {statusInfo.label}
                        </Badge>
                      </td>
                      <td className="py-3 px-4">
                        <div className="flex items-center gap-1 text-[11px] font-mono">
                          <Timer className="h-3 w-3 text-muted-foreground" />
                          <span
                            className={
                              slaInfo.isBreached
                                ? 'text-destructive font-semibold'
                                : slaInfo.isWarning
                                  ? 'text-warning font-semibold'
                                  : 'text-muted-foreground'
                            }
                          >
                            {slaInfo.label}
                          </span>
                        </div>
                      </td>
                      <td className="py-3 px-4 text-right">
                        <Button
                          asChild
                          variant="ghost"
                          size="sm"
                          className="h-7 px-2 text-xs text-primary hover:text-primary hover:bg-primary/10"
                        >
                          <Link href={`/tickets/${t.id}`}>
                            <span>Resolve</span>
                            <ArrowRight className="h-3 w-3 ml-1" />
                          </Link>
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </CardContent>
      </Card>

      {/* Recent Activity Feed */}
      <RecentActivityFeed />

    </div>
  );
}
