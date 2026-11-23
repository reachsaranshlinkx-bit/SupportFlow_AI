'use client';

import Link from 'next/link';
import {
  Sparkles,
  LayoutDashboard,
  Bot,
  BookOpen,
  Ticket,
  MessagesSquare,
  BarChart3,
  Workflow,
  Settings,
  UserCircle,
  ArrowRight,
  Zap,
  ShieldCheck,
  BrainCircuit,
  TrendingUp,
  CheckCircle2,
  Clock,
  Star,
  ChevronLeft,
} from 'lucide-react';

import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { Separator } from '@/components/ui/separator';
import { StatusPill, statusTone, priorityTone } from '@/components/layout/status-pill';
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
} from 'recharts';
import {
  ticketVolumeData,
  channelDistribution,
  tickets,
  conversations,
  teamMembers,
  knowledgeArticles,
  workflowLogs,
} from '@/lib/mock-data';

const pages = [
  { name: 'Dashboard', href: '/dashboard', icon: LayoutDashboard, desc: 'KPIs, ticket volume, activity feed, team leaderboard' },
  { name: 'AI Chat', href: '/chat', icon: Bot, desc: 'Interactive AI assistant with suggested prompts' },
  { name: 'Knowledge Base', href: '/knowledge-base', icon: BookOpen, desc: 'Searchable, filterable article library' },
  { name: 'Tickets', href: '/tickets', icon: Ticket, desc: 'Full data table with filters and bulk actions' },
  { name: 'Conversations', href: '/conversations', icon: MessagesSquare, desc: 'Live inbox with thread and AI insights' },
  { name: 'Approval Center', href: '/approvals', icon: ShieldCheck, desc: 'Human-in-the-loop review queue for AI-proposed actions' },
  { name: 'Analytics', href: '/analytics', icon: BarChart3, desc: 'Charts, SLA gauge, CSAT and accuracy trends' },
  { name: 'Workflow Logs', href: '/workflow-logs', icon: Workflow, desc: 'Execution monitoring and run history' },
  { name: 'Settings', href: '/settings', icon: Settings, desc: 'Tabbed config for AI, security, team, integrations' },
  { name: 'Profile', href: '/profile', icon: UserCircle, desc: 'Personal info, stats, achievements' },
];

const features = [
  { icon: BrainCircuit, title: 'AI Assist', desc: 'Draft replies in seconds' },
  { icon: Zap, title: 'Workflows', desc: 'Automate the busywork' },
  { icon: ShieldCheck, title: 'Secure', desc: 'SOC 2 Type II compliant' },
  { icon: Sparkles, title: 'Smart Routing', desc: 'Right agent, every time' },
];

const tooltipStyle = {
  background: 'hsl(var(--popover))',
  border: '1px solid hsl(var(--border))',
  borderRadius: '8px',
  fontSize: '12px',
};

export default function PreviewPage() {
  return (
    <div className="min-h-screen bg-muted/20">
      {/* ===== Hero ===== */}
      <section className="relative overflow-hidden border-b bg-zinc-950 text-white">
        <div className="absolute inset-0 bg-grid opacity-20" />
        <div className="absolute -left-32 top-0 h-72 w-72 rounded-full bg-primary/30 blur-3xl" />
        <div className="absolute -right-20 bottom-0 h-72 w-72 rounded-full bg-info/20 blur-3xl" />
        <div className="relative mx-auto max-w-6xl px-6 py-20 md:py-28">
          <div className="flex items-center gap-2.5">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary">
              <Sparkles className="h-5 w-5" />
            </div>
            <span className="text-lg font-semibold tracking-tight">SupportFlow AI</span>
            <Badge className="ml-2 bg-white/10 text-white border-white/20">Preview</Badge>
          </div>

          <h1 className="mt-6 max-w-3xl text-4xl font-semibold leading-tight tracking-tight md:text-5xl">
            The intelligent support platform your team will love.
          </h1>
          <p className="mt-4 max-w-xl text-zinc-400 md:text-lg">
            A production-ready admin dashboard with AI chat, ticketing, a knowledge
            base, analytics, and workflow automation — all in one place.
          </p>

          <div className="mt-8 flex flex-wrap gap-3">
            <Link href="/login">
              <Button size="lg" className="gap-2">
                Enter the app <ArrowRight className="h-4 w-4" />
              </Button>
            </Link>
            <Link href="/dashboard">
              <Button size="lg" variant="outline" className="bg-transparent border-white/20 text-white hover:bg-white/10 hover:text-white">
                Go to Dashboard
              </Button>
            </Link>
          </div>

          <div className="mt-12 grid grid-cols-2 gap-4 sm:grid-cols-4">
            {features.map((f) => (
              <div
                key={f.title}
                className="rounded-xl border border-white/10 bg-white/5 p-4 backdrop-blur-sm transition-colors hover:border-white/20"
              >
                <f.icon className="h-5 w-5 text-primary" />
                <p className="mt-2.5 text-sm font-medium">{f.title}</p>
                <p className="text-xs text-zinc-400">{f.desc}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      <div className="mx-auto max-w-6xl px-6 py-12 space-y-16">
        {/* ===== Page index ===== */}
        <section>
          <SectionHeading
            eyebrow="10 Pages"
            title="Everything in one workspace"
            description="Each screen below is fully built and ready to explore."
          />
          <div className="mt-8 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {pages.map((p, i) => (
              <Link key={p.href} href={p.href}>
                <Card className="group h-full cursor-pointer transition-all duration-200 hover:shadow-md hover:-translate-y-0.5">
                  <CardContent className="p-5">
                    <div className="flex items-center justify-between">
                      <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10 text-primary transition-colors group-hover:bg-primary group-hover:text-primary-foreground">
                        <p.icon className="h-5 w-5" />
                      </div>
                      <span className="text-xs font-mono text-muted-foreground/60">
                        {String(i + 1).padStart(2, '0')}
                      </span>
                    </div>
                    <p className="mt-3 text-sm font-semibold">{p.name}</p>
                    <p className="mt-1 text-xs text-muted-foreground">{p.desc}</p>
                    <span className="mt-3 inline-flex items-center gap-1 text-xs font-medium text-primary opacity-0 transition-opacity group-hover:opacity-100">
                      Open page <ArrowRight className="h-3 w-3" />
                    </span>
                  </CardContent>
                </Card>
              </Link>
            ))}
          </div>
        </section>

        {/* ===== Dashboard preview ===== */}
        <PreviewSection
          icon={LayoutDashboard}
          title="Dashboard"
          href="/dashboard"
          description="A command-center overview with KPIs, charts, a live activity feed, and team performance."
        >
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {[
              { label: 'Open Tickets', value: '247', icon: Ticket, color: 'text-info' },
              { label: 'Resolved Today', value: '182', icon: CheckCircle2, color: 'text-success' },
              { label: 'Avg Response', value: '2.4m', icon: Clock, color: 'text-warning' },
              { label: 'AI Handled', value: '63%', icon: Bot, color: 'text-primary' },
            ].map((s) => (
              <div key={s.label} className="rounded-lg border bg-card p-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs text-muted-foreground">{s.label}</span>
                  <s.icon className={`h-4 w-4 ${s.color}`} />
                </div>
                <p className="mt-2 text-xl font-semibold">{s.value}</p>
              </div>
            ))}
          </div>

          <div className="mt-3 grid gap-3 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">Ticket Volume</CardTitle>
              </CardHeader>
              <CardContent>
                <ResponsiveContainer width="100%" height={180}>
                  <AreaChart data={ticketVolumeData} margin={{ left: -28, right: 8, top: 4 }}>
                    <defs>
                      <linearGradient id="pvTickets" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="hsl(var(--chart-1))" stopOpacity={0.3} />
                        <stop offset="100%" stopColor="hsl(var(--chart-1))" stopOpacity={0} />
                      </linearGradient>
                      <linearGradient id="pvResolved" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="hsl(var(--chart-2))" stopOpacity={0.3} />
                        <stop offset="100%" stopColor="hsl(var(--chart-2))" stopOpacity={0} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
                    <XAxis dataKey="day" stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                    <YAxis stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                    <Tooltip contentStyle={tooltipStyle} />
                    <Area type="monotone" dataKey="tickets" stroke="hsl(var(--chart-1))" strokeWidth={2} fill="url(#pvTickets)" />
                    <Area type="monotone" dataKey="resolved" stroke="hsl(var(--chart-2))" strokeWidth={2} fill="url(#pvResolved)" />
                  </AreaChart>
                </ResponsiveContainer>
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">Channel Mix</CardTitle>
              </CardHeader>
              <CardContent>
                <ResponsiveContainer width="100%" height={120}>
                  <PieChart>
                    <Pie data={channelDistribution} dataKey="value" nameKey="name" innerRadius={36} outerRadius={54} paddingAngle={3} strokeWidth={0}>
                      {channelDistribution.map((e) => (
                        <Cell key={e.name} fill={e.color} />
                      ))}
                    </Pie>
                    <Tooltip contentStyle={tooltipStyle} />
                  </PieChart>
                </ResponsiveContainer>
                <div className="mt-2 space-y-1.5">
                  {channelDistribution.map((c) => (
                    <div key={c.name} className="flex items-center justify-between text-xs">
                      <span className="flex items-center gap-1.5 text-muted-foreground">
                        <span className="h-2 w-2 rounded-sm" style={{ background: c.color }} />
                        {c.name}
                      </span>
                      <span className="font-medium">{c.value}%</span>
                    </div>
                  ))}
                </div>
              </CardContent>
            </Card>
          </div>

          <div className="mt-3 grid gap-3 sm:grid-cols-4">
            {teamMembers.map((m) => (
              <div key={m.name} className="flex items-center gap-2 rounded-lg border bg-card p-3">
                <Avatar className="h-8 w-8">
                  <AvatarFallback className="bg-primary/10 text-primary text-[10px] font-semibold">
                    {m.avatar}
                  </AvatarFallback>
                </Avatar>
                <div className="min-w-0">
                  <p className="truncate text-xs font-medium">{m.name}</p>
                  <p className="text-[10px] text-muted-foreground">{m.tickets} tkts · {m.satisfaction}★</p>
                </div>
              </div>
            ))}
          </div>
        </PreviewSection>

        {/* ===== AI Chat preview ===== */}
        <PreviewSection
          icon={Bot}
          title="AI Chat"
          href="/chat"
          description="An interactive assistant that drafts replies, searches the knowledge base, and summarizes tickets."
        >
          <div className="space-y-3">
            <div className="flex gap-2.5">
              <Avatar className="h-8 w-8 shrink-0">
                <AvatarFallback className="bg-primary/10 text-primary text-xs font-semibold">AK</AvatarFallback>
              </Avatar>
              <div className="max-w-[80%] rounded-2xl bg-primary px-4 py-2.5 text-sm text-primary-foreground">
                A customer is asking why their webhook integration keeps returning 401 errors. What are the most common causes?
              </div>
            </div>
            <div className="flex gap-2.5">
              <Avatar className="h-8 w-8 shrink-0">
                <AvatarFallback className="bg-primary text-primary-foreground">
                  <Sparkles className="h-4 w-4" />
                </AvatarFallback>
              </Avatar>
              <div className="max-w-[85%] rounded-2xl bg-muted px-4 py-2.5 text-sm">
                A 401 Unauthorized is almost always one of three things: an expired or rotated API key, an incorrect signature header, or an IP allowlisting mismatch. I drafted a reply for TKT-3420 covering all three. Want me to attach the IP allowlist KB article?
              </div>
            </div>
            <div className="flex flex-wrap gap-2 pt-1">
              {['Summarize escalated tickets', 'Draft a refund reply', 'Why might webhook 401s occur?'].map((s) => (
                <span key={s} className="rounded-full border bg-card px-3 py-1 text-xs text-muted-foreground">
                  {s}
                </span>
              ))}
            </div>
          </div>
        </PreviewSection>

        {/* ===== Tickets preview ===== */}
        <PreviewSection
          icon={Ticket}
          title="Tickets"
          href="/tickets"
          description="A powerful table with status and priority pills, channel icons, and bulk selection."
        >
          <div className="overflow-hidden rounded-lg border">
            <table className="w-full text-sm">
              <thead className="border-b bg-muted/40">
                <tr className="text-left text-xs text-muted-foreground">
                  <th className="px-4 py-2.5 font-medium">Ticket</th>
                  <th className="px-4 py-2.5 font-medium">Subject</th>
                  <th className="px-4 py-2.5 font-medium">Status</th>
                  <th className="hidden px-4 py-2.5 font-medium sm:table-cell">Priority</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {tickets.slice(0, 5).map((t) => (
                  <tr key={t.id} className="transition-colors hover:bg-accent/40">
                    <td className="px-4 py-2.5 font-mono text-xs text-muted-foreground">{t.id}</td>
                    <td className="px-4 py-2.5">
                      <p className="truncate text-xs font-medium">{t.subject}</p>
                      <p className="text-[10px] text-muted-foreground">{t.customer}</p>
                    </td>
                    <td className="px-4 py-2.5">
                      <StatusPill tone={statusTone(t.status)} dot>{t.status}</StatusPill>
                    </td>
                    <td className="hidden px-4 py-2.5 sm:table-cell">
                      <StatusPill tone={priorityTone(t.priority)}>{t.priority}</StatusPill>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </PreviewSection>

        {/* ===== Conversations preview ===== */}
        <PreviewSection
          icon={MessagesSquare}
          title="Conversations"
          href="/conversations"
          description="A live three-pane inbox with a thread, AI-suggested replies, and customer insights."
        >
          <div className="grid gap-3 lg:grid-cols-3">
            <div className="space-y-1.5">
              {conversations.slice(0, 4).map((c) => (
                <div key={c.id} className="flex items-center gap-2.5 rounded-lg border bg-card p-2.5">
                  <Avatar className="h-8 w-8">
                    <AvatarFallback className="bg-muted text-[10px] font-medium">{c.avatar}</AvatarFallback>
                  </Avatar>
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-xs font-medium">{c.customer}</p>
                    <p className="truncate text-[10px] text-muted-foreground">{c.preview}</p>
                  </div>
                  {c.unread > 0 && (
                    <span className="flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] font-semibold text-primary-foreground">
                      {c.unread}
                    </span>
                  )}
                </div>
              ))}
            </div>
            <div className="lg:col-span-2 space-y-2.5 rounded-lg border bg-card p-4">
              <div className="flex justify-start">
                <div className="max-w-[80%] rounded-2xl bg-muted px-3.5 py-2 text-xs">
                  Hi, I noticed a discrepancy in my latest invoice...
                </div>
              </div>
              <div className="flex justify-end">
                <div className="max-w-[80%] rounded-2xl bg-primary px-3.5 py-2 text-xs text-primary-foreground">
                  I can see the issue — a proration credit wasn&apos;t applied. I&apos;ve issued a $50 refund.
                </div>
              </div>
              <div className="flex items-center gap-2 rounded-md bg-primary/5 px-3 py-1.5 text-xs">
                <Sparkles className="h-3.5 w-3.5 text-primary" />
                <span className="text-muted-foreground">AI suggests:</span>
                <span className="font-medium text-primary">Use suggested reply</span>
              </div>
            </div>
          </div>
        </PreviewSection>

        {/* ===== Knowledge Base preview ===== */}
        <PreviewSection
          icon={BookOpen}
          title="Knowledge Base"
          href="/knowledge-base"
          description="A searchable, category-filtered article library with views and helpfulness scores."
        >
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {knowledgeArticles.slice(0, 3).map((a) => (
              <Card key={a.id} className="transition-all hover:shadow-md">
                <CardContent className="p-4">
                  <div className="flex items-center justify-between">
                    <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary/10 text-primary">
                      <BookOpen className="h-4 w-4" />
                    </div>
                    <StatusPill tone={statusTone(a.status)} dot>{a.status}</StatusPill>
                  </div>
                  <p className="mt-2.5 text-xs font-medium leading-snug">{a.title}</p>
                  <p className="text-[10px] text-muted-foreground">{a.id} · {a.category}</p>
                  <Separator className="my-3" />
                  <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                    <span>{a.views.toLocaleString()} views</span>
                    <span>{a.helpful}% helpful</span>
                  </div>
                </CardContent>
              </Card>
            ))}
          </div>
        </PreviewSection>

        {/* ===== Analytics preview ===== */}
        <PreviewSection
          icon={BarChart3}
          title="Analytics"
          href="/analytics"
          description="Deep insights with traffic charts, an SLA gauge, CSAT trends, and AI-vs-human accuracy."
        >
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {[
              { label: 'CSAT Score', value: '4.8/5', icon: Star, color: 'text-success' },
              { label: 'Avg Response', value: '2.4m', icon: Clock, color: 'text-warning' },
              { label: 'AI Resolution', value: '63%', icon: Bot, color: 'text-primary' },
              { label: 'SLA Compliance', value: '97.2%', icon: TrendingUp, color: 'text-info' },
            ].map((s) => (
              <div key={s.label} className="rounded-lg border bg-card p-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs text-muted-foreground">{s.label}</span>
                  <s.icon className={`h-4 w-4 ${s.color}`} />
                </div>
                <p className="mt-2 text-xl font-semibold">{s.value}</p>
              </div>
            ))}
          </div>
          <Card className="mt-3">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">Ticket Volume · 7 days</CardTitle>
            </CardHeader>
            <CardContent>
              <ResponsiveContainer width="100%" height={180}>
                <AreaChart data={ticketVolumeData} margin={{ left: -28, right: 8, top: 4 }}>
                  <defs>
                    <linearGradient id="pv2" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="hsl(var(--chart-1))" stopOpacity={0.3} />
                      <stop offset="100%" stopColor="hsl(var(--chart-1))" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
                  <XAxis dataKey="day" stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                  <YAxis stroke="hsl(var(--muted-foreground))" fontSize={11} tickLine={false} axisLine={false} />
                  <Tooltip contentStyle={tooltipStyle} />
                  <Area type="monotone" dataKey="tickets" stroke="hsl(var(--chart-1))" strokeWidth={2} fill="url(#pv2)" />
                </AreaChart>
              </ResponsiveContainer>
            </CardContent>
          </Card>
        </PreviewSection>

        {/* ===== Workflow Logs preview ===== */}
        <PreviewSection
          icon={Workflow}
          title="Workflow Logs"
          href="/workflow-logs"
          description="Monitor automated workflow executions with status, duration, and run history."
        >
          <div className="overflow-hidden rounded-lg border">
            <table className="w-full text-sm">
              <thead className="border-b bg-muted/40">
                <tr className="text-left text-xs text-muted-foreground">
                  <th className="px-4 py-2.5 font-medium">Run ID</th>
                  <th className="px-4 py-2.5 font-medium">Workflow</th>
                  <th className="px-4 py-2.5 font-medium">Status</th>
                  <th className="hidden px-4 py-2.5 font-medium sm:table-cell">Duration</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {workflowLogs.slice(0, 5).map((w) => (
                  <tr key={w.id} className="transition-colors hover:bg-accent/40">
                    <td className="px-4 py-2.5 font-mono text-xs text-muted-foreground">{w.id}</td>
                    <td className="px-4 py-2.5 text-xs font-medium">{w.workflow}</td>
                    <td className="px-4 py-2.5">
                      <StatusPill tone={statusTone(w.status)} dot>{w.status}</StatusPill>
                    </td>
                    <td className="hidden px-4 py-2.5 text-xs text-muted-foreground sm:table-cell">{w.duration}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </PreviewSection>

        {/* ===== Settings + Profile preview ===== */}
        <PreviewSection
          icon={Settings}
          title="Settings & Profile"
          href="/settings"
          description="Tabbed configuration for AI, security, team, and integrations — plus a rich personal profile."
        >
          <div className="grid gap-3 lg:grid-cols-2">
            <Card>
              <CardContent className="p-4 space-y-3">
                <p className="text-sm font-semibold">AI Assistant</p>
                <TogglePreview label="Auto-draft replies" checked />
                <TogglePreview label="Sentiment detection" checked />
                <TogglePreview label="Auto-resolve low-confidence" />
                <TogglePreview label="Knowledge auto-indexing" checked />
              </CardContent>
            </Card>
            <Card className="overflow-hidden">
              <div className="h-16 bg-gradient-to-r from-primary/20 via-info/15 to-primary/10" />
              <CardContent className="relative -mt-8 p-4">
                <Avatar className="h-16 w-16 ring-4 ring-background">
                  <AvatarFallback className="bg-primary text-primary-foreground text-lg font-semibold">AK</AvatarFallback>
                </Avatar>
                <p className="mt-2 text-sm font-semibold">Alex Kim</p>
                <p className="text-xs text-muted-foreground">Lead Support Agent · San Francisco</p>
                <div className="mt-2 flex gap-2">
                  <StatusPill tone="success" dot>Online</StatusPill>
                  <StatusPill tone="primary">4.9★ CSAT</StatusPill>
                </div>
              </CardContent>
            </Card>
          </div>
        </PreviewSection>

        {/* ===== Footer CTA ===== */}
        <section className="rounded-2xl border bg-card p-8 text-center md:p-12">
          <h2 className="text-2xl font-semibold tracking-tight md:text-3xl">
            Ready to explore the full app?
          </h2>
          <p className="mx-auto mt-3 max-w-md text-sm text-muted-foreground">
            Jump straight into the dashboard, or sign in from the login screen.
          </p>
          <div className="mt-6 flex flex-wrap justify-center gap-3">
            <Link href="/dashboard">
              <Button size="lg" className="gap-2">
                Go to Dashboard <ArrowRight className="h-4 w-4" />
              </Button>
            </Link>
            <Link href="/login">
              <Button size="lg" variant="outline">
                Sign in
              </Button>
            </Link>
          </div>
        </section>

        <footer className="flex flex-col items-center gap-3 pb-8 text-center">
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <Sparkles className="h-4 w-4 text-primary" />
            <span>SupportFlow AI — Preview</span>
          </div>
          <p className="text-xs text-muted-foreground">
            Not published · Mock data only · Built with Next.js, TypeScript, Tailwind & shadcn/ui
          </p>
          <Link href="/preview" className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
            <ChevronLeft className="h-3 w-3" /> Back to top
          </Link>
        </footer>
      </div>
    </div>
  );
}

function SectionHeading({
  eyebrow,
  title,
  description,
}: {
  eyebrow: string;
  title: string;
  description: string;
}) {
  return (
    <div className="space-y-2">
      <p className="text-xs font-semibold uppercase tracking-wider text-primary">{eyebrow}</p>
      <h2 className="text-2xl font-semibold tracking-tight md:text-3xl">{title}</h2>
      <p className="max-w-2xl text-sm text-muted-foreground">{description}</p>
    </div>
  );
}

function PreviewSection({
  icon: Icon,
  title,
  href,
  description,
  children,
}: {
  icon: React.ElementType;
  title: string;
  href: string;
  description: string;
  children: React.ReactNode;
}) {
  return (
    <section>
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
            <Icon className="h-5 w-5" />
          </div>
          <div>
            <h3 className="text-lg font-semibold tracking-tight">{title}</h3>
            <p className="text-sm text-muted-foreground">{description}</p>
          </div>
        </div>
        <Link href={href}>
          <Button variant="outline" size="sm" className="gap-1.5 shrink-0">
            Open <ArrowRight className="h-3.5 w-3.5" />
          </Button>
        </Link>
      </div>
      <Card className="mt-5">
        <CardContent className="p-5">{children}</CardContent>
      </Card>
    </section>
  );
}

function TogglePreview({ label, checked }: { label: string; checked?: boolean }) {
  return (
    <div className="flex items-center justify-between">
      <span className="text-xs text-muted-foreground">{label}</span>
      <div
        className={`flex h-5 w-9 items-center rounded-full px-0.5 transition-colors ${
          checked ? 'bg-primary justify-end' : 'bg-input justify-start'
        }`}
      >
        <span className="h-4 w-4 rounded-full bg-background shadow" />
      </div>
    </div>
  );
}
