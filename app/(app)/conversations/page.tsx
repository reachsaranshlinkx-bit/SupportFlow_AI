'use client';

import { useState } from 'react';
import {
  Search,
  Send,
  Paperclip,
  Smile,
  Bot,
  Mail,
  MessageSquare,
  Phone,
  Globe,
  Sparkles,
  MoreVertical,
  CheckCheck,
} from 'lucide-react';

import { PageHeader } from '@/components/layout/page-header';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { ScrollArea } from '@/components/ui/scroll-area';
import { Separator } from '@/components/ui/separator';
import { StatusPill, statusTone } from '@/components/layout/status-pill';
import { cn } from '@/lib/utils';
import { conversations, type Conversation } from '@/lib/mock-data';

const channelIcon = {
  email: Mail,
  chat: MessageSquare,
  phone: Phone,
  social: Globe,
};

const sentimentTone = (s: string) =>
  s === 'positive' ? 'success' : s === 'negative' ? 'destructive' : 'neutral';

const threadMessages = [
  { id: 't1', from: 'customer', text: 'Hi, I noticed a discrepancy in my latest invoice. The total shows $349 but my plan is $299/mo.', time: '10:28 AM' },
  { id: 't2', from: 'agent', text: 'Hi Sarah! Thanks for reaching out. Let me pull up invoice INV-2025-0891 for you right now.', time: '10:30 AM' },
  { id: 't3', from: 'agent', text: 'I can see the issue — a proration credit from your plan change last month wasn\'t applied. I\'ve issued a $50 refund. It will appear on your card in 3–5 business days.', time: '10:32 AM' },
  { id: 't4', from: 'customer', text: 'That\'s great, thank you so much for the quick fix! Really appreciate it.', time: '10:33 AM' },
];

export default function ConversationsPage() {
  const [active, setActive] = useState<Conversation>(conversations[0]);
  const [input, setInput] = useState('');

  return (
    <div className="flex flex-col h-[calc(100vh-8rem)]">
      <PageHeader
        title="Conversations"
        description="Live customer conversations across all channels"
      />

      <div className="flex flex-1 gap-4 overflow-hidden">
        {/* Conversation list */}
        <Card className="hidden w-80 shrink-0 flex-col overflow-hidden md:flex">
          <div className="border-b p-3">
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <Input placeholder="Search conversations..." className="h-9 pl-9" />
            </div>
          </div>
          <ScrollArea className="flex-1">
            <div className="divide-y">
              {conversations.map((c) => {
                const Icon = channelIcon[c.channel];
                return (
                  <button
                    key={c.id}
                    onClick={() => setActive(c)}
                    className={cn(
                      'flex w-full items-start gap-3 px-4 py-3 text-left transition-colors',
                      active.id === c.id ? 'bg-primary/5' : 'hover:bg-accent/50'
                    )}
                  >
                    <div className="relative">
                      <Avatar className="h-9 w-9">
                        <AvatarFallback className="bg-muted text-xs font-medium">
                          {c.avatar}
                        </AvatarFallback>
                      </Avatar>
                      {c.status === 'active' && (
                        <span className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full bg-success ring-2 ring-background" />
                      )}
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between">
                        <p className="truncate text-sm font-medium">{c.customer}</p>
                        <span className="text-xs text-muted-foreground">{c.time}</span>
                      </div>
                      <p className="mt-0.5 truncate text-xs text-muted-foreground">
                        {c.preview}
                      </p>
                      <div className="mt-1.5 flex items-center gap-2">
                        <Icon className="h-3 w-3 text-muted-foreground" />
                        <StatusPill tone={sentimentTone(c.sentiment)} className="py-0">
                          {c.sentiment}
                        </StatusPill>
                        {c.unread > 0 && (
                          <span className="ml-auto flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] font-semibold text-primary-foreground">
                            {c.unread}
                          </span>
                        )}
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
          </ScrollArea>
        </Card>

        {/* Thread */}
        <Card className="flex flex-1 flex-col overflow-hidden">
          {/* Thread header */}
          <div className="flex items-center justify-between border-b px-5 py-3">
            <div className="flex items-center gap-3">
              <Avatar className="h-9 w-9">
                <AvatarFallback className="bg-muted text-xs font-medium">
                  {active.avatar}
                </AvatarFallback>
              </Avatar>
              <div>
                <p className="text-sm font-medium">{active.customer}</p>
                <p className="text-xs text-muted-foreground">
                  {active.id} · {active.channel}
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <StatusPill tone={statusTone(active.status)} dot>
                {active.status}
              </StatusPill>
              <Button variant="ghost" size="icon" className="h-8 w-8">
                <MoreVertical className="h-4 w-4" />
              </Button>
            </div>
          </div>

          {/* Messages */}
          <ScrollArea className="flex-1">
            <div className="space-y-4 px-5 py-6">
              {threadMessages.map((m) => (
                <div
                  key={m.id}
                  className={cn('flex', m.from === 'agent' ? 'justify-end' : 'justify-start')}
                >
                  <div className={cn('max-w-[70%]', m.from === 'agent' ? 'items-end' : 'items-start')}>
                    <div
                      className={cn(
                        'rounded-2xl px-4 py-2.5 text-sm',
                        m.from === 'agent'
                          ? 'bg-primary text-primary-foreground'
                          : 'bg-muted text-foreground'
                      )}
                    >
                      <p className="leading-relaxed">{m.text}</p>
                    </div>
                    <p
                      className={cn(
                        'mt-1 flex items-center gap-1 text-xs text-muted-foreground',
                        m.from === 'agent' ? 'justify-end' : 'justify-start'
                      )}
                    >
                      {m.time}
                      {m.from === 'agent' && <CheckCheck className="h-3 w-3 text-success" />}
                    </p>
                  </div>
                </div>
              ))}
            </div>
          </ScrollArea>

          {/* AI suggestion bar */}
          <div className="border-t bg-primary/5 px-5 py-2.5">
            <div className="flex items-center gap-2 text-xs">
              <Sparkles className="h-3.5 w-3.5 text-primary" />
              <span className="text-muted-foreground">AI suggests:</span>
              <button className="rounded-full border border-primary/30 bg-background px-2.5 py-0.5 font-medium text-primary transition-colors hover:bg-primary/10">
                Use suggested reply
              </button>
            </div>
          </div>

          {/* Composer */}
          <div className="border-t p-4">
            <div className="flex items-end gap-2">
              <Button variant="ghost" size="icon" className="h-9 w-9 shrink-0" aria-label="Attach">
                <Paperclip className="h-4 w-4" />
              </Button>
              <Input
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && input.trim() && setInput('')}
                placeholder="Type your reply..."
                className="h-10"
              />
              <Button variant="ghost" size="icon" className="h-9 w-9 shrink-0" aria-label="Emoji">
                <Smile className="h-4 w-4" />
              </Button>
              <Button size="icon" className="h-9 w-9 shrink-0" aria-label="Send" disabled={!input.trim()}>
                <Send className="h-4 w-4" />
              </Button>
            </div>
          </div>
        </Card>

        {/* Details panel */}
        <div className="hidden w-64 shrink-0 flex-col gap-4 xl:flex">
          <Card className="p-4">
            <p className="text-sm font-medium">Customer Details</p>
            <Separator className="my-3" />
            <div className="space-y-3 text-xs">
              <div>
                <p className="text-muted-foreground">Plan</p>
                <p className="font-medium text-foreground">Enterprise</p>
              </div>
              <div>
                <p className="text-muted-foreground">Company</p>
                <p className="font-medium text-foreground">Acme Corp</p>
              </div>
              <div>
                <p className="text-muted-foreground">Lifetime Value</p>
                <p className="font-medium text-foreground">$48,200</p>
              </div>
              <div>
                <p className="text-muted-foreground">Tickets (30d)</p>
                <p className="font-medium text-foreground">4</p>
              </div>
            </div>
          </Card>

          <Card className="p-4">
            <div className="flex items-center gap-2">
              <Bot className="h-4 w-4 text-primary" />
              <p className="text-sm font-medium">AI Insights</p>
            </div>
            <Separator className="my-3" />
            <div className="space-y-2 text-xs text-muted-foreground">
              <p>• Sentiment trending <span className="text-success font-medium">positive</span></p>
              <p>• Likely intent: <span className="text-foreground font-medium">Billing</span></p>
              <p>• Suggested KB: <span className="text-primary font-medium">KB-204</span></p>
              <p>• Resolution confidence: <span className="text-foreground font-medium">87%</span></p>
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}
