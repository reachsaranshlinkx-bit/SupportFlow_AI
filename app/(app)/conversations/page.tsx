'use client';

import * as React from 'react';
import {
  AlertCircle,
  Lock,
  Mail,
  MessageSquare,
  Phone,
  Globe,
  RefreshCw,
  Search,
  Send,
} from 'lucide-react';

import { PageHeader } from '@/components/layout/page-header';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { ScrollArea } from '@/components/ui/scroll-area';
import {
  canPostTicketMessage,
  formatChannelLabel,
  formatConversationsApiError,
  formatMessageAuthorLabel,
  getTicketCustomerDisplay,
  normalizeSearchQuery,
  validateMessageContent,
} from '@/components/conversations/conversations-helpers';
import {
  createTicketMessage,
  getTicketMessages,
  listTickets,
} from '@/lib/api/tickets';
import { useAuth } from '@/lib/auth/use-auth';
import type {
  CommunicationChannel,
  MessageVisibility,
  TicketMessageResponse,
  TicketResponse,
} from '@/lib/types/tickets';

function ChannelIcon({ channel }: { channel: CommunicationChannel }) {
  switch (channel) {
    case 'email':
      return <Mail className="h-3.5 w-3.5" />;
    case 'chat':
      return <MessageSquare className="h-3.5 w-3.5" />;
    case 'phone':
      return <Phone className="h-3.5 w-3.5" />;
    case 'web':
    default:
      return <Globe className="h-3.5 w-3.5" />;
  }
}

export default function ConversationsPage() {
  const { activeWorkspace, isLoading: authLoading } = useAuth();
  const activeWorkspaceId = activeWorkspace?.workspace_id ?? null;
  const canPost = canPostTicketMessage(activeWorkspace?.role);

  const [searchInput, setSearchInput] = React.useState('');
  const [appliedSearch, setAppliedSearch] = React.useState('');

  const [ticketsState, setTicketsState] = React.useState<{
    workspaceId: string | null;
    items: TicketResponse[];
    loading: boolean;
    error: string | null;
  }>({
    workspaceId: null,
    items: [],
    loading: false,
    error: null,
  });

  const [selectedTicketByWorkspace, setSelectedTicketByWorkspace] =
    React.useState<Record<string, string | null>>({});

  const [messagesState, setMessagesState] = React.useState<{
    scopeKey: string | null;
    items: TicketMessageResponse[];
    loading: boolean;
    error: string | null;
  }>({
    scopeKey: null,
    items: [],
    loading: false,
    error: null,
  });

  const [replyContent, setReplyContent] = React.useState('');
  const [visibility, setVisibility] = React.useState<MessageVisibility>('public');
  const [sendingByScope, setSendingByScope] = React.useState<Record<string, boolean>>({});
  const [sendError, setSendError] = React.useState<string | null>(null);

  const listGenRef = React.useRef(0);
  const listAbortRef = React.useRef<AbortController | null>(null);
  const msgGenRef = React.useRef(0);
  const msgAbortRef = React.useRef<AbortController | null>(null);
  const inFlightSendsRef = React.useRef<Set<string>>(new Set());

  const selectedTicketId = activeWorkspaceId
    ? (selectedTicketByWorkspace[activeWorkspaceId] ?? null)
    : null;

  const activeWorkspaceIdRef = React.useRef<string | null>(activeWorkspaceId);
  const selectedTicketIdRef = React.useRef<string | null>(selectedTicketId);
  React.useLayoutEffect(() => {
    activeWorkspaceIdRef.current = activeWorkspaceId;
    selectedTicketIdRef.current = selectedTicketId;
  }, [activeWorkspaceId, selectedTicketId]);
  const currentScopeKey =
    activeWorkspaceId && selectedTicketId
      ? `${activeWorkspaceId}:${selectedTicketId}`
      : null;
  const isSending = currentScopeKey ? Boolean(sendingByScope[currentScopeKey]) : false;

  const tickets =
    activeWorkspaceId && ticketsState.workspaceId === activeWorkspaceId
      ? ticketsState.items
      : [];
  const ticketsLoading =
    activeWorkspaceId !== null &&
    (ticketsState.workspaceId !== activeWorkspaceId || ticketsState.loading);
  const ticketsError =
    activeWorkspaceId && ticketsState.workspaceId === activeWorkspaceId
      ? ticketsState.error
      : null;

  const messages =
    currentScopeKey && messagesState.scopeKey === currentScopeKey
      ? messagesState.items
      : [];
  const messagesLoading =
    currentScopeKey !== null &&
    (messagesState.scopeKey !== currentScopeKey || messagesState.loading);
  const messagesError =
    currentScopeKey && messagesState.scopeKey === currentScopeKey
      ? messagesState.error
      : null;

  const loadTickets = React.useCallback(
    (workspaceId: string, search?: string) => {
      listAbortRef.current?.abort();
      const controller = new AbortController();
      listAbortRef.current = controller;
      const gen = ++listGenRef.current;

      Promise.resolve().then(() => {
        if (controller.signal.aborted || listGenRef.current !== gen) return;
        setTicketsState((prev) => ({
          workspaceId,
          items: prev.workspaceId === workspaceId ? prev.items : [],
          loading: true,
          error: null,
        }));
      });

      listTickets(workspaceId, {
        limit: 30,
        search: normalizeSearchQuery(search ?? ''),
        signal: controller.signal,
      })
        .then((res) => {
          if (controller.signal.aborted || listGenRef.current !== gen) return;
          setTicketsState({
            workspaceId,
            items: res.items,
            loading: false,
            error: null,
          });
          setSelectedTicketByWorkspace((prev) => {
            const current = prev[workspaceId];
            if (current && res.items.some((t) => t.id === current)) {
              return prev;
            }
            return { ...prev, [workspaceId]: res.items[0]?.id ?? null };
          });
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted || listGenRef.current !== gen) return;
          setTicketsState({
            workspaceId,
            items: [],
            loading: false,
            error: formatConversationsApiError(err),
          });
        });
    },
    []
  );

  const loadMessages = React.useCallback(
    (workspaceId: string, ticketId: string) => {
      msgAbortRef.current?.abort();
      const controller = new AbortController();
      msgAbortRef.current = controller;
      const gen = ++msgGenRef.current;
      const scopeKey = `${workspaceId}:${ticketId}`;

      Promise.resolve().then(() => {
        if (controller.signal.aborted || msgGenRef.current !== gen) return;
        setMessagesState({
          scopeKey,
          items: [],
          loading: true,
          error: null,
        });
      });

      getTicketMessages(workspaceId, ticketId, {
        limit: 100,
        signal: controller.signal,
      })
        .then((res) => {
          if (controller.signal.aborted || msgGenRef.current !== gen) return;
          setMessagesState({
            scopeKey,
            items: res.items,
            loading: false,
            error: null,
          });
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted || msgGenRef.current !== gen) return;
          setMessagesState({
            scopeKey,
            items: [],
            loading: false,
            error: formatConversationsApiError(err),
          });
        });
    },
    []
  );

  React.useEffect(() => {
    if (!activeWorkspaceId) {
      listAbortRef.current?.abort();
      listAbortRef.current = null;
      listGenRef.current += 1;
      return;
    }

    loadTickets(activeWorkspaceId, appliedSearch);
    return () => {
      listAbortRef.current?.abort();
      listAbortRef.current = null;
    };
  }, [activeWorkspaceId, appliedSearch, loadTickets]);

  React.useEffect(() => {
    Promise.resolve().then(() => {
      setReplyContent('');
      setVisibility('public');
      setSendError(null);
    });

    if (!activeWorkspaceId || !selectedTicketId) {
      msgAbortRef.current?.abort();
      msgAbortRef.current = null;
      msgGenRef.current += 1;
      return;
    }

    loadMessages(activeWorkspaceId, selectedTicketId);
    return () => {
      msgAbortRef.current?.abort();
      msgAbortRef.current = null;
    };
  }, [activeWorkspaceId, selectedTicketId, loadMessages]);

  const selectedTicket =
    tickets.find((t) => t.id === selectedTicketId) ?? null;

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setAppliedSearch(searchInput);
  };

  const handleSendMessage = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeWorkspaceId || !selectedTicketId || !canPost) {
      return;
    }

    const targetWorkspaceId = activeWorkspaceId;
    const targetTicketId = selectedTicketId;
    const targetScopeKey = `${targetWorkspaceId}:${targetTicketId}`;
    if (inFlightSendsRef.current.has(targetScopeKey)) {
      return;
    }

    const validation = validateMessageContent(replyContent);
    if (!validation.valid) {
      setSendError(validation.error);
      return;
    }

    inFlightSendsRef.current.add(targetScopeKey);
    setSendingByScope((prev) => ({ ...prev, [targetScopeKey]: true }));
    setSendError(null);

    try {
      await createTicketMessage(targetWorkspaceId, targetTicketId, {
        content: validation.content,
        visibility,
      });
      if (
        activeWorkspaceIdRef.current !== targetWorkspaceId ||
        selectedTicketIdRef.current !== targetTicketId
      ) {
        return;
      }
      setReplyContent('');
      loadMessages(targetWorkspaceId, targetTicketId);
    } catch (err: unknown) {
      if (
        activeWorkspaceIdRef.current !== targetWorkspaceId ||
        selectedTicketIdRef.current !== targetTicketId
      ) {
        return;
      }
      setSendError(formatConversationsApiError(err));
    } finally {
      inFlightSendsRef.current.delete(targetScopeKey);
      setSendingByScope((prev) => {
        if (!prev[targetScopeKey]) return prev;
        const next = { ...prev };
        delete next[targetScopeKey];
        return next;
      });
    }
  };

  return (
    <div className="flex h-[calc(100vh-4rem)] flex-col gap-4 p-6">
      <PageHeader
        title="Conversations"
        description="Ticket-backed customer conversations across Email, Chat, Web, and Phone channels"
      >
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            if (!activeWorkspaceId) return;
            loadTickets(activeWorkspaceId, appliedSearch);
            if (selectedTicketId) {
              loadMessages(activeWorkspaceId, selectedTicketId);
            }
          }}
          disabled={!activeWorkspaceId || ticketsLoading}
        >
          <RefreshCw className={`mr-2 h-3.5 w-3.5 ${ticketsLoading ? 'animate-spin' : ''}`} />
          Refresh
        </Button>
      </PageHeader>

      {authLoading ? (
        <p className="text-sm text-muted-foreground">Loading workspace...</p>
      ) : !activeWorkspaceId ? (
        <p className="text-sm text-muted-foreground">Select a workspace to view conversations.</p>
      ) : (
        <div className="grid flex-1 grid-cols-1 gap-4 overflow-hidden lg:grid-cols-12">
          {/* Left: Ticket-backed conversation list */}
          <Card className="flex flex-col overflow-hidden lg:col-span-4">
            <form onSubmit={handleSearchSubmit} className="border-b p-3">
              <div className="relative flex items-center gap-2">
                <Search className="absolute left-2.5 h-3.5 w-3.5 text-muted-foreground" />
                <Input
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                  placeholder="Search tickets..."
                  className="h-8 pl-8 text-xs"
                />
                <Button type="submit" size="sm" variant="secondary" className="h-8 text-xs">
                  Search
                </Button>
              </div>
            </form>

            <ScrollArea className="flex-1">
              {ticketsLoading ? (
                <p className="p-4 text-xs text-muted-foreground">Loading conversations...</p>
              ) : ticketsError ? (
                <div className="p-4 text-xs text-destructive space-y-2">
                  <p>{ticketsError}</p>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => loadTickets(activeWorkspaceId, appliedSearch)}
                  >
                    Retry
                  </Button>
                </div>
              ) : tickets.length === 0 ? (
                <p className="p-4 text-xs text-muted-foreground">
                  No conversations found.
                </p>
              ) : (
                <ul className="divide-y">
                  {tickets.map((t) => {
                    const customer = getTicketCustomerDisplay(t);
                    const isSelected = t.id === selectedTicketId;
                    return (
                      <li key={t.id}>
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedTicketByWorkspace((prev) => ({
                              ...prev,
                              [activeWorkspaceId]: t.id,
                            }));
                            setSendError(null);
                          }}
                          className={`w-full p-3 text-left transition-colors hover:bg-muted/50 ${
                            isSelected ? 'bg-muted' : ''
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2 text-xs">
                            <span className="font-mono text-muted-foreground">{t.display_id}</span>
                            <span className="flex items-center gap-1 text-muted-foreground">
                              <ChannelIcon channel={t.channel} />
                              {formatChannelLabel(t.channel)}
                            </span>
                          </div>
                          <p className="mt-1 truncate text-sm font-medium">{t.subject}</p>
                          <div className="mt-1 flex items-center justify-between gap-2 text-xs text-muted-foreground">
                            <span className="truncate">{customer.name}</span>
                            <Badge variant="outline" className="text-[10px] capitalize">
                              {t.status}
                            </Badge>
                          </div>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </ScrollArea>
          </Card>

          {/* Center: Thread & composer */}
          <Card className="flex flex-col overflow-hidden lg:col-span-5">
            {!selectedTicket ? (
              <div className="flex flex-1 items-center justify-center p-6 text-xs text-muted-foreground">
                Select a conversation to view messages.
              </div>
            ) : (
              <>
                <div className="border-b p-3">
                  <div className="flex items-center justify-between gap-2">
                    <h2 className="truncate text-sm font-semibold">
                      {selectedTicket.display_id} · {selectedTicket.subject}
                    </h2>
                    <Badge variant="secondary" className="text-[10px] capitalize">
                      {selectedTicket.priority}
                    </Badge>
                  </div>
                </div>

                <ScrollArea className="flex-1 p-4">
                  {messagesLoading ? (
                    <p className="text-xs text-muted-foreground">Loading messages...</p>
                  ) : messagesError ? (
                    <div className="text-xs text-destructive space-y-2">
                      <p>{messagesError}</p>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => loadMessages(activeWorkspaceId, selectedTicket.id)}
                      >
                        Retry
                      </Button>
                    </div>
                  ) : messages.length === 0 ? (
                    <p className="text-xs text-muted-foreground">No messages in this conversation yet.</p>
                  ) : (
                    <ul className="space-y-3">
                      {messages.map((m) => (
                        <li
                          key={m.id}
                          className={`rounded-lg border p-3 text-sm ${
                            m.visibility === 'internal'
                              ? 'border-amber-500/30 bg-amber-500/10'
                              : 'bg-muted/30'
                          }`}
                        >
                          <div className="mb-1 flex items-center justify-between gap-2 text-xs text-muted-foreground">
                            <span className="font-medium text-foreground">
                              {m.author_name} ({formatMessageAuthorLabel(m.author_type, m.visibility)})
                            </span>
                            <span>{new Date(m.created_at).toLocaleString()}</span>
                          </div>
                          <p className="whitespace-pre-wrap text-xs leading-relaxed">{m.content}</p>
                        </li>
                      ))}
                    </ul>
                  )}
                </ScrollArea>

                <form onSubmit={handleSendMessage} className="border-t p-3 space-y-2">
                  {sendError && (
                    <p className="flex items-center gap-1.5 text-xs text-destructive">
                      <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                      {sendError}
                    </p>
                  )}
                  {!canPost ? (
                    <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      <Lock className="h-3.5 w-3.5" />
                      Read-only: you do not have permission to post messages.
                    </p>
                  ) : (
                    <>
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 text-xs">
                          <Button
                            type="button"
                            size="sm"
                            variant={visibility === 'public' ? 'default' : 'outline'}
                            className="h-7 text-xs"
                            onClick={() => setVisibility('public')}
                          >
                            Public reply
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant={visibility === 'internal' ? 'default' : 'outline'}
                            className="h-7 text-xs"
                            onClick={() => setVisibility('internal')}
                          >
                            Internal note
                          </Button>
                        </div>
                        <span className="text-[11px] text-muted-foreground">
                          AI Smart Reply (Preview — Coming Soon)
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        <Input
                          value={replyContent}
                          onChange={(e) => {
                            setReplyContent(e.target.value);
                            if (sendError) setSendError(null);
                          }}
                          placeholder={
                            visibility === 'internal'
                              ? 'Write an internal note...'
                              : 'Write a public reply...'
                          }
                          disabled={isSending}
                          className="text-xs"
                        />
                        <Button type="submit" size="sm" disabled={isSending || replyContent.trim().length === 0}>
                          <Send className="mr-1.5 h-3.5 w-3.5" />
                          {isSending ? 'Sending...' : 'Send'}
                        </Button>
                      </div>
                    </>
                  )}
                </form>
              </>
            )}
          </Card>

          {/* Right: Customer details & preview panels */}
          <Card className="flex flex-col gap-4 p-4 lg:col-span-3">
            <div>
              <h3 className="text-sm font-semibold">Customer Details</h3>
              {!selectedTicket ? (
                <p className="mt-1 text-xs text-muted-foreground">No conversation selected.</p>
              ) : (
                <div className="mt-2 space-y-1 text-xs">
                  <p className="font-medium">{getTicketCustomerDisplay(selectedTicket).name}</p>
                  <p className="text-muted-foreground">
                    {getTicketCustomerDisplay(selectedTicket).email ?? 'Email not provided'}
                  </p>
                  <p className="text-muted-foreground">
                    Channel: {formatChannelLabel(selectedTicket.channel)}
                  </p>
                </div>
              )}
            </div>

            <div className="rounded-lg border p-3 opacity-75">
              <p className="text-xs font-medium">AI Insights & Sentiment (Preview — Coming Soon)</p>
              <p className="mt-1 text-[11px] text-muted-foreground">
                Sentiment analysis, LTV, and external channel webhooks are not yet available.
              </p>
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}
