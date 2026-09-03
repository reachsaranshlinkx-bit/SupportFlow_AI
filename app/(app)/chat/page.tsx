'use client';

import { useState, useRef, useEffect } from 'react';
import {
  Bot,
  Send,
  Sparkles,
  Paperclip,
  Mic,
  BookOpen,
  Zap,
  RefreshCw,
  ThumbsUp,
  ThumbsDown,
  Copy,
} from 'lucide-react';

import { PageHeader } from '@/components/layout/page-header';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { ScrollArea } from '@/components/ui/scroll-area';
import { Separator } from '@/components/ui/separator';
import { cn } from '@/lib/utils';
import { chatMessages, type ChatMessage } from '@/lib/mock-data';

const suggestions = [
  'Summarize today\'s escalated tickets',
  'Draft a refund response for TKT-3416',
  'Why might webhook 401 errors occur?',
  'Best practices for SLA configuration',
];

const aiReplies = [
  'Here\'s a summary of the 3 escalated tickets from today:\n\n1. **TKT-3418** — James Okafor cannot log in after enabling 2FA. Root cause likely: time sync on auth device. Suggested recovery flow attached.\n2. **TKT-3421** — Sarah Chen reports a billing discrepancy on invoice INV-2025-0891. Pulled the invoice; a proration credit was not applied. Draft refund ready.\n3. **TKT-3414** — Linda Park hit an unexpected API rate limit. Her plan tier allows 1k/min; she peaked at 1.2k. Recommended plan upgrade or request smoothing.',
  'I drafted a refund response for TKT-3416 acknowledging the duplicate charge, confirming the $49.00 refund has been issued, and explaining it will appear in 3–5 business days. The draft is saved in the ticket and ready for your review.',
  'I\'ve pulled the top 5 KB articles on SLA configuration. The key best practices: define tiers by priority, set first-response and resolution targets separately, enable breach warnings at 80%, and review monthly. Want me to attach KB-188 to the active conversation?',
];

export default function ChatPage() {
  const [messages, setMessages] = useState<ChatMessage[]>(chatMessages);
  const [input, setInput] = useState('');
  const [typing, setTyping] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' });
  }, [messages, typing]);

  const send = (text: string) => {
    if (!text.trim()) return;
    const userMsg: ChatMessage = {
      id: `m${Date.now()}`,
      role: 'user',
      content: text,
      time: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
    };
    setMessages((m) => [...m, userMsg]);
    setInput('');
    setTyping(true);

    setTimeout(() => {
      const reply: ChatMessage = {
        id: `m${Date.now() + 1}`,
        role: 'assistant',
        content: aiReplies[Math.floor(Math.random() * aiReplies.length)],
        time: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      };
      setTyping(false);
      setMessages((m) => [...m, reply]);
    }, 1400);
  };

  return (
    <div className="flex flex-col h-[calc(100vh-8rem)]">
      <PageHeader
        title="AI Chat"
        description="Your AI support assistant — ask questions, draft replies, and resolve faster"
      />

      <div className="flex flex-1 gap-4 overflow-hidden">
        {/* Main chat */}
        <Card className="flex flex-1 flex-col overflow-hidden">
          {/* Chat header */}
          <div className="flex items-center justify-between border-b px-5 py-3">
            <div className="flex items-center gap-3">
              <div className="relative">
                <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary text-primary-foreground">
                  <Sparkles className="h-5 w-5" />
                </div>
                <span className="absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full bg-success ring-2 ring-background" />
              </div>
              <div>
                <p className="text-sm font-medium">SupportFlow Assistant</p>
                <p className="text-xs text-muted-foreground">
                  GPT-4 turbo · Connected to your knowledge base
                </p>
              </div>
            </div>
            <div className="flex items-center gap-1">
              <Button variant="ghost" size="icon" className="h-8 w-8">
                <RefreshCw className="h-4 w-4" />
              </Button>
              <Button variant="ghost" size="sm" className="text-xs">
                Clear chat
              </Button>
            </div>
          </div>

          {/* Messages */}
          <ScrollArea className="flex-1">
            <div ref={scrollRef} className="space-y-6 px-5 py-6">
              {messages.map((m) => (
                <MessageBubble key={m.id} message={m} />
              ))}
              {typing && <TypingIndicator />}
            </div>
          </ScrollArea>

          {/* Composer */}
          <div className="border-t p-4">
            <div className="relative">
              <Input
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && send(input)}
                placeholder="Ask anything, or type / to reference a ticket..."
                className="h-12 pr-28"
              />
              <div className="absolute right-2 top-1/2 flex -translate-y-1/2 items-center gap-1">
                <Button variant="ghost" size="icon" className="h-8 w-8" aria-label="Attach">
                  <Paperclip className="h-4 w-4" />
                </Button>
                <Button variant="ghost" size="icon" className="h-8 w-8" aria-label="Voice">
                  <Mic className="h-4 w-4" />
                </Button>
                <Button
                  size="icon"
                  className="h-8 w-8"
                  onClick={() => send(input)}
                  disabled={!input.trim()}
                  aria-label="Send"
                >
                  <Send className="h-4 w-4" />
                </Button>
              </div>
            </div>
            <p className="mt-2 text-center text-xs text-muted-foreground">
              AI responses may be inaccurate. Always verify before sending to customers.
            </p>
          </div>
        </Card>

        {/* Side panel */}
        <div className="hidden w-72 shrink-0 flex-col gap-4 xl:flex">
          <Card className="p-4">
            <p className="text-sm font-medium">Suggested prompts</p>
            <Separator className="my-3" />
            <div className="space-y-2">
              {suggestions.map((s) => (
                <button
                  key={s}
                  onClick={() => send(s)}
                  className="w-full rounded-lg border bg-card px-3 py-2 text-left text-xs text-muted-foreground transition-all hover:border-primary/30 hover:bg-accent hover:text-foreground"
                >
                  {s}
                </button>
              ))}
            </div>
          </Card>

          <Card className="p-4">
            <div className="flex items-center gap-2">
              <Zap className="h-4 w-4 text-warning" />
              <p className="text-sm font-medium">AI Capabilities</p>
            </div>
            <Separator className="my-3" />
            <div className="space-y-3 text-xs">
              <div className="flex items-start gap-2">
                <BookOpen className="mt-0.5 h-3.5 w-3.5 text-info" />
                <div>
                  <p className="font-medium text-foreground">Knowledge search</p>
                  <p className="text-muted-foreground">Searches 147 articles</p>
                </div>
              </div>
              <div className="flex items-start gap-2">
                <Bot className="mt-0.5 h-3.5 w-3.5 text-primary" />
                <div>
                  <p className="font-medium text-foreground">Reply drafting</p>
                  <p className="text-muted-foreground">Matches your tone</p>
                </div>
              </div>
              <div className="flex items-start gap-2">
                <Sparkles className="mt-0.5 h-3.5 w-3.5 text-success" />
                <div>
                  <p className="font-medium text-foreground">Sentiment analysis</p>
                  <p className="text-muted-foreground">Real-time detection</p>
                </div>
              </div>
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}

function MessageBubble({ message }: { message: ChatMessage }) {
  const isUser = message.role === 'user';
  return (
    <div className={cn('flex gap-3', isUser && 'flex-row-reverse')}>
      <Avatar className="h-8 w-8 shrink-0">
        {isUser ? (
          <AvatarFallback className="bg-primary/10 text-primary text-xs font-semibold">
            AK
          </AvatarFallback>
        ) : (
          <AvatarFallback className="bg-primary text-primary-foreground">
            <Sparkles className="h-4 w-4" />
          </AvatarFallback>
        )}
      </Avatar>
      <div className={cn('max-w-[80%] space-y-2', isUser && 'items-end')}>
        <div
          className={cn(
            'rounded-2xl px-4 py-3 text-sm',
            isUser
              ? 'bg-primary text-primary-foreground'
              : 'bg-muted text-foreground'
          )}
        >
          <p className="whitespace-pre-wrap leading-relaxed">{message.content}</p>
        </div>
        <div
          className={cn(
            'flex items-center gap-3 text-xs text-muted-foreground',
            isUser ? 'justify-end' : 'justify-start'
          )}
        >
          <span>{message.time}</span>
          {!isUser && (
            <>
              <button className="hover:text-foreground" aria-label="Copy">
                <Copy className="h-3.5 w-3.5" />
              </button>
              <button className="hover:text-foreground" aria-label="Helpful">
                <ThumbsUp className="h-3.5 w-3.5" />
              </button>
              <button className="hover:text-foreground" aria-label="Not helpful">
                <ThumbsDown className="h-3.5 w-3.5" />
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function TypingIndicator() {
  return (
    <div className="flex gap-3">
      <Avatar className="h-8 w-8 shrink-0">
        <AvatarFallback className="bg-primary text-primary-foreground">
          <Sparkles className="h-4 w-4" />
        </AvatarFallback>
      </Avatar>
      <div className="rounded-2xl bg-muted px-4 py-3">
        <div className="flex gap-1">
          <span className="h-2 w-2 animate-bounce rounded-full bg-muted-foreground/60 [animation-delay:-0.3s]" />
          <span className="h-2 w-2 animate-bounce rounded-full bg-muted-foreground/60 [animation-delay:-0.15s]" />
          <span className="h-2 w-2 animate-bounce rounded-full bg-muted-foreground/60" />
        </div>
      </div>
    </div>
  );
}
