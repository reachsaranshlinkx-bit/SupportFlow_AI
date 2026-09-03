'use client';

import {
  AreaChart,
  Area,
  LineChart,
  Line,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  RadialBarChart,
  RadialBar,
  Legend,
} from 'recharts';
import {
  TrendingUp,
  TrendingDown,
  Clock,
  Smile,
  Bot,
  Target,
  Download,
  Calendar,
} from 'lucide-react';

import { PageHeader } from '@/components/layout/page-header';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card';
import { StatCard } from '@/components/layout/stat-card';
import { Separator } from '@/components/ui/separator';
import {
  analyticsTimeSeries,
  satisfactionData,
  aiAccuracyData,
  topicDistribution,
} from '@/lib/mock-data';

const tooltipStyle = {
  background: 'hsl(var(--popover))',
  border: '1px solid hsl(var(--border))',
  borderRadius: '8px',
  fontSize: '12px',
};

export default function AnalyticsPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        title="Analytics"
        description="Deep insights into your support performance"
      >
        <Button variant="outline" size="sm">
          <Calendar className="mr-2 h-4 w-4" />
          Aug 1 — Aug 4
        </Button>
        <Button variant="outline" size="sm">
          <Download className="mr-2 h-4 w-4" />
          Export
        </Button>
      </PageHeader>

      {/* KPI row */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="CSAT Score" value="4.8/5" delta="0.3" deltaType="up" icon={Smile} iconColor="text-success" />
        <StatCard label="Avg First Response" value="2.4m" delta="18%" deltaType="up" icon={Clock} iconColor="text-warning" />
        <StatCard label="AI Resolution Rate" value="63%" delta="5%" deltaType="up" icon={Bot} iconColor="text-primary" />
        <StatCard label="SLA Compliance" value="97.2%" delta="1.1%" deltaType="up" icon={Target} iconColor="text-info" />
      </div>

      {/* Traffic + resolution */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle className="text-base">Hourly Traffic & Resolution</CardTitle>
            <CardDescription className="text-xs">
              Ticket volume and resolution rate over 24 hours
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ResponsiveContainer width="100%" height={280}>
              <AreaChart data={analyticsTimeSeries} margin={{ left: -20, right: 8, top: 8 }}>
                <defs>
                  <linearGradient id="gTraffic" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="hsl(var(--chart-1))" stopOpacity={0.3} />
                    <stop offset="100%" stopColor="hsl(var(--chart-1))" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
                <XAxis dataKey="period" stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                <YAxis stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                <Tooltip contentStyle={tooltipStyle} />
                <Area type="monotone" dataKey="tickets" stroke="hsl(var(--chart-1))" strokeWidth={2} fill="url(#gTraffic)" />
              </AreaChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">SLA Compliance</CardTitle>
            <CardDescription className="text-xs">Target: 95%</CardDescription>
          </CardHeader>
          <CardContent>
            <ResponsiveContainer width="100%" height={200}>
              <RadialBarChart
                innerRadius="70%"
                outerRadius="100%"
                data={[{ name: 'SLA', value: 97.2, fill: 'hsl(var(--success))' }]}
                startAngle={90}
                endAngle={-270}
              >
                <RadialBar background dataKey="value" cornerRadius={10} />
              </RadialBarChart>
            </ResponsiveContainer>
            <div className="-mt-32 text-center">
              <p className="text-3xl font-semibold">97.2%</p>
              <p className="text-xs text-muted-foreground">of tickets on time</p>
            </div>
            <Separator className="my-4" />
            <div className="space-y-2 text-xs">
              <div className="flex justify-between">
                <span className="text-muted-foreground">Target</span>
                <span className="font-medium">95.0%</span>
              </div>
              <div className="flex justify-between">
                <span className="text-muted-foreground">Breached</span>
                <span className="font-medium text-destructive">14</span>
              </div>
              <div className="flex justify-between">
                <span className="text-muted-foreground">At risk</span>
                <span className="font-medium text-warning">7</span>
              </div>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* CSAT trend + AI accuracy */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader className="flex-row items-center justify-between space-y-0">
            <div>
              <CardTitle className="text-base">CSAT Trend</CardTitle>
              <CardDescription className="text-xs">8-week satisfaction trend</CardDescription>
            </div>
            <div className="flex items-center gap-1 text-xs text-success">
              <TrendingUp className="h-4 w-4" />
              +14%
            </div>
          </CardHeader>
          <CardContent>
            <ResponsiveContainer width="100%" height={240}>
              <LineChart data={satisfactionData} margin={{ left: -20, right: 8, top: 8 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
                <XAxis dataKey="week" stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                <YAxis domain={[4, 5]} stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                <Tooltip contentStyle={tooltipStyle} />
                <Line
                  type="monotone"
                  dataKey="score"
                  stroke="hsl(var(--chart-2))"
                  strokeWidth={2.5}
                  dot={{ r: 3, fill: 'hsl(var(--chart-2))' }}
                  activeDot={{ r: 5 }}
                />
              </LineChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">AI vs. Human Accuracy</CardTitle>
            <CardDescription className="text-xs">Resolution correctness over 6 months</CardDescription>
          </CardHeader>
          <CardContent>
            <ResponsiveContainer width="100%" height={240}>
              <LineChart data={aiAccuracyData} margin={{ left: -20, right: 8, top: 8 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
                <XAxis dataKey="month" stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                <YAxis domain={[70, 100]} stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                <Tooltip contentStyle={tooltipStyle} />
                <Legend wrapperStyle={{ fontSize: '12px' }} iconType="circle" />
                <Line type="monotone" dataKey="ai" name="AI" stroke="hsl(var(--chart-1))" strokeWidth={2.5} dot={{ r: 3 }} />
                <Line type="monotone" dataKey="human" name="Human" stroke="hsl(var(--chart-4))" strokeWidth={2.5} dot={{ r: 3 }} />
              </LineChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>
      </div>

      {/* Topic distribution */}
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Ticket Topics</CardTitle>
          <CardDescription className="text-xs">Distribution by category this month</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <ResponsiveContainer width="100%" height={260}>
              <BarChart
                data={topicDistribution}
                layout="vertical"
                margin={{ left: 20, right: 20 }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" horizontal={false} />
                <XAxis type="number" stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                <YAxis dataKey="topic" type="category" stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} width={90} />
                <Tooltip contentStyle={tooltipStyle} cursor={{ fill: 'hsl(var(--muted))' }} />
                <Bar dataKey="count" fill="hsl(var(--chart-1))" radius={[0, 4, 4, 0]} barSize={20} />
              </BarChart>
            </ResponsiveContainer>

            <div className="space-y-3">
              {topicDistribution.map((t, i) => (
                <div key={t.topic}>
                  <div className="flex items-center justify-between text-sm">
                    <span className="font-medium">{t.topic}</span>
                    <span className="text-muted-foreground">
                      {t.count} <span className="text-xs">({t.pct}%)</span>
                    </span>
                  </div>
                  <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-muted">
                    <div
                      className="h-full rounded-full transition-all"
                      style={{
                        width: `${t.pct}%`,
                        background: `hsl(var(--chart-${(i % 6) + 1}))`,
                      }}
                    />
                  </div>
                </div>
              ))}
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
