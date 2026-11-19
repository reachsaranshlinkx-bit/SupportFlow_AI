'use client';

import Link from 'next/link';
import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  PieChart,
  Pie,
  Cell,
  BarChart,
  Bar,
} from 'recharts';
import {
  Ticket,
  CheckCircle2,
  Clock,
  Bot,
  ArrowUpRight,
  TrendingUp,
  Activity as ActivityIcon,
  Plus,
} from 'lucide-react';

import { PageHeader } from '@/components/layout/page-header';
import { StatCard } from '@/components/layout/stat-card';
import { StatusPill, statusTone } from '@/components/layout/status-pill';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { Separator } from '@/components/ui/separator';
import {
  ticketVolumeData,
  channelDistribution,
  recentActivity,
  tickets,
  teamMembers,
} from '@/lib/mock-data';

const activityIcon = {
  ticket: Ticket,
  chat: Bot,
  workflow: ActivityIcon,
  kb: CheckCircle2,
};

export default function DashboardPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        title="Dashboard"
        description="Overview of your support operations for August 4, 2025"
      >
        <Button variant="outline" size="sm">
          Last 7 days
        </Button>
        <Button size="sm">
          <Plus className="mr-2 h-4 w-4" />
          New Ticket
        </Button>
      </PageHeader>

      {/* Stat cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Open Tickets"
          value="247"
          delta="12%"
          deltaType="down"
          icon={Ticket}
          iconColor="text-info"
        />
        <StatCard
          label="Resolved Today"
          value="182"
          delta="8%"
          deltaType="up"
          icon={CheckCircle2}
          iconColor="text-success"
        />
        <StatCard
          label="Avg Response"
          value="2.4m"
          delta="18%"
          deltaType="up"
          icon={Clock}
          iconColor="text-warning"
        />
        <StatCard
          label="AI Handled"
          value="63%"
          delta="5%"
          deltaType="up"
          icon={Bot}
          iconColor="text-primary"
        />
      </div>

      {/* Charts row */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader className="flex-row items-center justify-between space-y-0">
            <div>
              <CardTitle className="text-base">Ticket Volume</CardTitle>
              <CardDescription className="text-xs">
                New vs. resolved over the last 7 days
              </CardDescription>
            </div>
            <Link
              href="/analytics"
              className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
            >
              View details <ArrowUpRight className="h-3 w-3" />
            </Link>
          </CardHeader>
          <CardContent>
            <ResponsiveContainer width="100%" height={260}>
              <AreaChart data={ticketVolumeData} margin={{ left: -20, right: 8, top: 8 }}>
                <defs>
                  <linearGradient id="gTickets" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="hsl(var(--chart-1))" stopOpacity={0.3} />
                    <stop offset="100%" stopColor="hsl(var(--chart-1))" stopOpacity={0} />
                  </linearGradient>
                  <linearGradient id="gResolved" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="hsl(var(--chart-2))" stopOpacity={0.3} />
                    <stop offset="100%" stopColor="hsl(var(--chart-2))" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
                <XAxis
                  dataKey="day"
                  stroke="hsl(var(--muted-foreground))"
                  fontSize={12}
                  tickLine={false}
                  axisLine={false}
                />
                <YAxis
                  stroke="hsl(var(--muted-foreground))"
                  fontSize={12}
                  tickLine={false}
                  axisLine={false}
                />
                <Tooltip
                  contentStyle={{
                    background: 'hsl(var(--popover))',
                    border: '1px solid hsl(var(--border))',
                    borderRadius: '8px',
                    fontSize: '12px',
                  }}
                />
                <Area
                  type="monotone"
                  dataKey="tickets"
                  stroke="hsl(var(--chart-1))"
                  strokeWidth={2}
                  fill="url(#gTickets)"
                />
                <Area
                  type="monotone"
                  dataKey="resolved"
                  stroke="hsl(var(--chart-2))"
                  strokeWidth={2}
                  fill="url(#gResolved)"
                />
              </AreaChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">Channel Mix</CardTitle>
            <CardDescription className="text-xs">
              Tickets by source channel
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ResponsiveContainer width="100%" height={180}>
              <PieChart>
                <Pie
                  data={channelDistribution}
                  dataKey="value"
                  nameKey="name"
                  innerRadius={48}
                  outerRadius={70}
                  paddingAngle={3}
                  strokeWidth={0}
                >
                  {channelDistribution.map((entry) => (
                    <Cell key={entry.name} fill={entry.color} />
                  ))}
                </Pie>
                <Tooltip
                  contentStyle={{
                    background: 'hsl(var(--popover))',
                    border: '1px solid hsl(var(--border))',
                    borderRadius: '8px',
                    fontSize: '12px',
                  }}
                />
              </PieChart>
            </ResponsiveContainer>
            <div className="mt-2 space-y-2">
              {channelDistribution.map((c) => (
                <div key={c.name} className="flex items-center justify-between text-xs">
                  <div className="flex items-center gap-2">
                    <span
                      className="h-2.5 w-2.5 rounded-sm"
                      style={{ background: c.color }}
                    />
                    <span className="text-muted-foreground">{c.name}</span>
                  </div>
                  <span className="font-medium">{c.value}%</span>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Recent tickets + activity */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader className="flex-row items-center justify-between space-y-0">
            <CardTitle className="text-base">Recent Tickets</CardTitle>
            <Link
              href="/tickets"
              className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
            >
              View all <ArrowUpRight className="h-3 w-3" />
            </Link>
          </CardHeader>
          <CardContent className="p-0">
            <div className="divide-y">
              {tickets.slice(0, 5).map((t) => (
                <Link
                  key={t.id}
                  href="/tickets"
                  className="flex items-center gap-3 px-6 py-3 transition-colors hover:bg-accent/50"
                >
                  <Avatar className="h-8 w-8 shrink-0">
                    <AvatarFallback className="bg-muted text-xs font-medium">
                      {t.avatar}
                    </AvatarFallback>
                  </Avatar>
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium">{t.subject}</p>
                    <p className="text-xs text-muted-foreground">
                      {t.id} · {t.customer} · {t.createdAt}
                    </p>
                  </div>
                  <StatusPill tone={statusTone(t.status)} dot>
                    {t.status}
                  </StatusPill>
                </Link>
              ))}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">Activity Feed</CardTitle>
            <CardDescription className="text-xs">Latest team actions</CardDescription>
          </CardHeader>
          <CardContent className="space-y-1">
            {recentActivity.map((a, i) => {
              const Icon = activityIcon[a.type];
              return (
                <div key={a.id} className="flex gap-3">
                  <div className="flex flex-col items-center">
                    <div className="flex h-7 w-7 items-center justify-center rounded-full bg-muted">
                      <Icon className="h-3.5 w-3.5 text-muted-foreground" />
                    </div>
                    {i < recentActivity.length - 1 && (
                      <div className="h-full w-px flex-1 bg-border" />
                    )}
                  </div>
                  <div className="pb-4">
                    <p className="text-sm">
                      <span className="font-medium">{a.actor}</span>{' '}
                      <span className="text-muted-foreground">{a.action}</span>{' '}
                      <span className="font-medium text-primary">{a.target}</span>
                    </p>
                    <p className="text-xs text-muted-foreground">{a.time}</p>
                  </div>
                </div>
              );
            })}
          </CardContent>
        </Card>
      </div>

      {/* Team performance */}
      <Card>
        <CardHeader className="flex-row items-center justify-between space-y-0">
          <div>
            <CardTitle className="text-base">Team Performance</CardTitle>
            <CardDescription className="text-xs">  This week&apos;s leaderboard</CardDescription>
          </div>
          <TrendingUp className="h-4 w-4 text-muted-foreground" />
        </CardHeader>
        <CardContent className="p-0">
          <div className="grid grid-cols-1 divide-y md:grid-cols-4 md:divide-y-0 md:divide-x">
            {teamMembers.map((m) => (
              <div key={m.name} className="flex items-center gap-3 p-5">
                <div className="relative">
                  <Avatar className="h-10 w-10">
                    <AvatarFallback className="bg-primary/10 text-primary text-xs font-semibold">
                      {m.avatar}
                    </AvatarFallback>
                  </Avatar>
                  {m.online && (
                    <span className="absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full bg-success ring-2 ring-background" />
                  )}
                </div>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium">{m.name}</p>
                  <p className="text-xs text-muted-foreground">{m.role}</p>
                  <div className="mt-1.5 flex items-center gap-3 text-xs">
                    <span className="text-muted-foreground">
                      {m.tickets} tickets
                    </span>
                    <Separator orientation="vertical" className="h-3" />
                    <span className="text-success">{m.satisfaction}★</span>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
