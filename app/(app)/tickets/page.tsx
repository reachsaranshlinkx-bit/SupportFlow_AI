'use client';

import { useState } from 'react';
import {
  Plus,
  Filter,
  ArrowUpDown,
  MoreHorizontal,
  Mail,
  MessageSquare,
  Phone,
  Globe,
} from 'lucide-react';

import { PageHeader } from '@/components/layout/page-header';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { Checkbox } from '@/components/ui/checkbox';
import { StatCard } from '@/components/layout/stat-card';
import { StatusPill, statusTone, priorityTone } from '@/components/layout/status-pill';
import { tickets, type TicketStatus } from '@/lib/mock-data';
import { Ticket as TicketIcon, AlertCircle, CheckCircle2, Clock } from 'lucide-react';

const channelIcon = {
  email: Mail,
  chat: MessageSquare,
  phone: Phone,
  social: Globe,
};

const filters: { label: string; value: TicketStatus | 'all' }[] = [
  { label: 'All', value: 'all' },
  { label: 'Open', value: 'open' },
  { label: 'Pending', value: 'pending' },
  { label: 'Escalated', value: 'escalated' },
  { label: 'Resolved', value: 'resolved' },
];

export default function TicketsPage() {
  const [filter, setFilter] = useState<TicketStatus | 'all'>('all');
  const [selected, setSelected] = useState<string[]>([]);

  const filtered = tickets.filter((t) => filter === 'all' || t.status === filter);

  const toggle = (id: string) =>
    setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));

  const toggleAll = () =>
    setSelected(selected.length === filtered.length ? [] : filtered.map((t) => t.id));

  return (
    <div className="space-y-6">
      <PageHeader
        title="Tickets"
        description="Manage and track all customer support tickets"
      >
        <Button variant="outline" size="sm">
          <Filter className="mr-2 h-4 w-4" />
          Filter
        </Button>
        <Button size="sm">
          <Plus className="mr-2 h-4 w-4" />
          New Ticket
        </Button>
      </PageHeader>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Total Tickets" value="1,284" delta="9%" deltaType="up" icon={TicketIcon} iconColor="text-info" />
        <StatCard label="Open" value="247" delta="12%" deltaType="down" icon={Clock} iconColor="text-warning" />
        <StatCard label="Escalated" value="18" delta="3%" deltaType="up" icon={AlertCircle} iconColor="text-destructive" />
        <StatCard label="Resolved" value="1,019" delta="15%" deltaType="up" icon={CheckCircle2} iconColor="text-success" />
      </div>

      {/* Filter tabs */}
      <div className="flex flex-wrap items-center gap-2">
        {filters.map((f) => (
          <button
            key={f.value}
            onClick={() => setFilter(f.value)}
            className={`rounded-full border px-3.5 py-1.5 text-xs font-medium transition-all ${
              filter === f.value
                ? 'border-primary bg-primary/10 text-primary'
                : 'border-border bg-card text-muted-foreground hover:bg-accent'
            }`}
          >
            {f.label}
            <span className="ml-1.5 text-muted-foreground/70">
              {f.value === 'all'
                ? tickets.length
                : tickets.filter((t) => t.status === f.value).length}
            </span>
          </button>
        ))}
      </div>

      {/* Table */}
      <Card className="overflow-hidden">
        <div className="overflow-x-auto scrollbar-thin">
          <table className="w-full text-sm">
            <thead className="border-b bg-muted/40">
              <tr className="text-left text-xs text-muted-foreground">
                <th className="w-10 px-4 py-3">
                  <Checkbox
                    checked={selected.length === filtered.length && filtered.length > 0}
                    onCheckedChange={toggleAll}
                    aria-label="Select all"
                  />
                </th>
                <th className="px-4 py-3 font-medium">
                  <button className="flex items-center gap-1 hover:text-foreground">
                    Ticket <ArrowUpDown className="h-3 w-3" />
                  </button>
                </th>
                <th className="px-4 py-3 font-medium">Subject</th>
                <th className="hidden px-4 py-3 font-medium md:table-cell">Status</th>
                <th className="hidden px-4 py-3 font-medium lg:table-cell">Priority</th>
                <th className="hidden px-4 py-3 font-medium lg:table-cell">Channel</th>
                <th className="hidden px-4 py-3 font-medium xl:table-cell">Assigned</th>
                <th className="px-4 py-3 font-medium">Created</th>
                <th className="w-10 px-4 py-3" />
              </tr>
            </thead>
            <tbody className="divide-y">
              {filtered.map((t) => {
                const ChannelIcon = channelIcon[t.channel];
                return (
                  <tr
                    key={t.id}
                    className={`transition-colors hover:bg-accent/40 ${
                      selected.includes(t.id) ? 'bg-primary/5' : ''
                    }`}
                  >
                    <td className="px-4 py-3">
                      <Checkbox
                        checked={selected.includes(t.id)}
                        onCheckedChange={() => toggle(t.id)}
                        aria-label={`Select ${t.id}`}
                      />
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-muted-foreground">
                      {t.id}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-3">
                        <Avatar className="h-8 w-8 shrink-0">
                          <AvatarFallback className="bg-muted text-xs font-medium">
                            {t.avatar}
                          </AvatarFallback>
                        </Avatar>
                        <div className="min-w-0">
                          <p className="truncate font-medium text-sm">{t.subject}</p>
                          <p className="text-xs text-muted-foreground">{t.customer}</p>
                        </div>
                      </div>
                    </td>
                    <td className="hidden px-4 py-3 md:table-cell">
                      <StatusPill tone={statusTone(t.status)} dot>
                        {t.status}
                      </StatusPill>
                    </td>
                    <td className="hidden px-4 py-3 lg:table-cell">
                      <StatusPill tone={priorityTone(t.priority)}>
                        {t.priority}
                      </StatusPill>
                    </td>
                    <td className="hidden px-4 py-3 lg:table-cell">
                      <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
                        <ChannelIcon className="h-3.5 w-3.5" />
                        {t.channel}
                      </div>
                    </td>
                    <td className="hidden px-4 py-3 xl:table-cell">
                      <span className="text-xs text-muted-foreground">
                        {t.assignedTo}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-xs text-muted-foreground">
                      {t.createdAt}
                    </td>
                    <td className="px-4 py-3">
                      <Button variant="ghost" size="icon" className="h-7 w-7">
                        <MoreHorizontal className="h-4 w-4" />
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {selected.length > 0 && (
          <div className="flex items-center justify-between border-t bg-primary/5 px-4 py-2.5 text-xs">
            <span className="font-medium text-primary">
              {selected.length} selected
            </span>
            <div className="flex gap-2">
              <Button variant="outline" size="sm" className="h-7 text-xs">Assign</Button>
              <Button variant="outline" size="sm" className="h-7 text-xs">Merge</Button>
              <Button variant="outline" size="sm" className="h-7 text-xs">Close</Button>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}
