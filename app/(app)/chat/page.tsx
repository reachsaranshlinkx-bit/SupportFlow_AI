"use client";

import * as React from "react";
import {
  AlertCircle,
  BookOpen,
  Bot,
  RefreshCw,
  RotateCcw,
  Send,
  Trash2,
  User,
} from "lucide-react";
import { PageHeader } from "@/components/layout/page-header";
import { RagCitationList } from "@/components/chat/rag-citation-list";
import {
  formatRagApiError,
  mapAskResponseToAssistantMessage,
  validateRagQuery,
  type RagAssistantMessage,
} from "@/components/chat/rag-chat-helpers";
import { askKnowledgeBase, listKnowledgeBases } from "@/lib/api/knowledge";
import { useAuth } from "@/lib/auth/use-auth";
import type { KnowledgeBase } from "@/lib/types/knowledge";

type ChatEntry =
  | {
      id: string;
      role: "user";
      text: string;
      timestamp: string;
    }
  | {
      id: string;
      role: "assistant";
      timestamp: string;
      assistant: RagAssistantMessage;
    }
  | {
      id: string;
      role: "error";
      timestamp: string;
      errorMessage: string;
      retryQuery: string;
    };

function formatTime(): string {
  return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function pickDefaultKbId(items: readonly KnowledgeBase[]): string | null {
  if (items.length === 0) return null;
  const defaultKb = items.find((kb) => kb.is_default);
  return (defaultKb ?? items[0]).id;
}

export default function ChatPage() {
  const { activeWorkspace, isLoading: authLoading } = useAuth();
  const activeWorkspaceId = activeWorkspace?.workspace_id ?? null;
  const idPrefix = React.useId();
  const messageSeqRef = React.useRef(0);

  const nextEntryId = React.useCallback(
    (role: string) => {
      messageSeqRef.current += 1;
      return `${idPrefix}-${role}-${messageSeqRef.current}`;
    },
    [idPrefix]
  );

  const [kbState, setKbState] = React.useState<{
    workspaceId: string | null;
    items: KnowledgeBase[];
    loading: boolean;
    error: string | null;
  }>({
    workspaceId: null,
    items: [],
    loading: false,
    error: null,
  });

  const [selectedKbByWorkspace, setSelectedKbByWorkspace] = React.useState<
    Record<string, string>
  >({});

  const [chatState, setChatState] = React.useState<{
    scopeKey: string | null;
    entries: ChatEntry[];
  }>({
    scopeKey: null,
    entries: [],
  });

  const [input, setInput] = React.useState("");
  const [validationError, setValidationError] = React.useState<string | null>(null);
  const [isAsking, setIsAsking] = React.useState(false);

  const kbGenerationRef = React.useRef(0);
  const kbAbortRef = React.useRef<AbortController | null>(null);
  const askGenerationRef = React.useRef(0);
  const askAbortRef = React.useRef<AbortController | null>(null);
  const inFlightRef = React.useRef(false);
  const messagesEndRef = React.useRef<HTMLDivElement | null>(null);

  const cancelActiveAsk = React.useCallback(() => {
    askAbortRef.current?.abort();
    askAbortRef.current = null;
    askGenerationRef.current += 1;
    inFlightRef.current = false;
  }, []);

  const loadKnowledgeBases = React.useCallback(
    (workspaceId: string, currentSelectedKbId?: string | null) => {
      kbAbortRef.current?.abort();
      const controller = new AbortController();
      kbAbortRef.current = controller;
      const gen = ++kbGenerationRef.current;

      Promise.resolve().then(() => {
        if (controller.signal.aborted || kbGenerationRef.current !== gen) return;
        setKbState((prev) => ({
          workspaceId,
          items: prev.workspaceId === workspaceId ? prev.items : [],
          loading: true,
          error: null,
        }));
      });

      listKnowledgeBases(workspaceId, { signal: controller.signal })
        .then((response) => {
          if (controller.signal.aborted || kbGenerationRef.current !== gen) return;
          const items = response.items;
          setKbState({
            workspaceId,
            items,
            loading: false,
            error: null,
          });

          const stillExists =
            currentSelectedKbId != null &&
            items.some((kb) => kb.id === currentSelectedKbId);
          const nextKbId = stillExists
            ? currentSelectedKbId
            : pickDefaultKbId(items);

          if (currentSelectedKbId != null && nextKbId !== currentSelectedKbId) {
            cancelActiveAsk();
            setIsAsking(false);
            setValidationError(null);
            setChatState({
              scopeKey: nextKbId ? `${workspaceId}:${nextKbId}` : null,
              entries: [],
            });
          }

          if (nextKbId) {
            setSelectedKbByWorkspace((prev) =>
              prev[workspaceId] === nextKbId
                ? prev
                : { ...prev, [workspaceId]: nextKbId }
            );
          }
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted || kbGenerationRef.current !== gen) return;
          setKbState({
            workspaceId,
            items: [],
            loading: false,
            error: formatRagApiError(err),
          });
        });
    },
    [cancelActiveAsk]
  );

  React.useEffect(() => {
    cancelActiveAsk();

    Promise.resolve().then(() => {
      setIsAsking(false);
      setValidationError(null);
      setInput("");
      setChatState({ scopeKey: null, entries: [] });
    });

    if (!activeWorkspaceId) {
      kbAbortRef.current?.abort();
      kbAbortRef.current = null;
      kbGenerationRef.current += 1;
      return;
    }

    loadKnowledgeBases(activeWorkspaceId);
    return () => {
      kbAbortRef.current?.abort();
      kbAbortRef.current = null;
      cancelActiveAsk();
    };
  }, [activeWorkspaceId, cancelActiveAsk, loadKnowledgeBases]);

  const isKbsForCurrentWorkspace =
    activeWorkspaceId !== null && kbState.workspaceId === activeWorkspaceId;
  const knowledgeBases = React.useMemo(
    () => (isKbsForCurrentWorkspace ? kbState.items : []),
    [isKbsForCurrentWorkspace, kbState.items]
  );
  const kbLoading =
    activeWorkspaceId !== null &&
    (!isKbsForCurrentWorkspace || kbState.loading);
  const kbError = isKbsForCurrentWorkspace ? kbState.error : null;

  const selectedKbId = React.useMemo(() => {
    if (!activeWorkspaceId || knowledgeBases.length === 0) return null;
    const saved = selectedKbByWorkspace[activeWorkspaceId];
    if (saved && knowledgeBases.some((kb) => kb.id === saved)) {
      return saved;
    }
    return pickDefaultKbId(knowledgeBases);
  }, [activeWorkspaceId, knowledgeBases, selectedKbByWorkspace]);

  const currentScopeKey =
    activeWorkspaceId && selectedKbId
      ? `${activeWorkspaceId}:${selectedKbId}`
      : null;

  const visibleEntries = React.useMemo(
    () =>
      currentScopeKey && chatState.scopeKey === currentScopeKey
        ? chatState.entries
        : [],
    [currentScopeKey, chatState]
  );

  React.useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [visibleEntries.length, isAsking]);

  const handleSelectKb = (kbId: string) => {
    if (!activeWorkspaceId) return;
    if (!knowledgeBases.some((kb) => kb.id === kbId)) return;
    if (kbId === selectedKbId) return;

    cancelActiveAsk();
    setIsAsking(false);
    setValidationError(null);
    setInput("");
    setChatState({
      scopeKey: `${activeWorkspaceId}:${kbId}`,
      entries: [],
    });
    setSelectedKbByWorkspace((prev) => ({
      ...prev,
      [activeWorkspaceId]: kbId,
    }));
  };

  const handleClearChat = () => {
    cancelActiveAsk();
    setIsAsking(false);
    setValidationError(null);
    setChatState({
      scopeKey: currentScopeKey,
      entries: [],
    });
  };

  const handleRefresh = () => {
    if (!activeWorkspaceId) return;
    loadKnowledgeBases(activeWorkspaceId, selectedKbId);
  };

  const submitQuery = async (rawQuery: string, isRetry = false) => {
    if (!activeWorkspaceId || !selectedKbId || !currentScopeKey) return;
    if (inFlightRef.current) return;

    const validation = validateRagQuery(rawQuery);
    if (!validation.valid) {
      setValidationError(validation.error);
      return;
    }

    setValidationError(null);
    if (!isRetry) {
      setInput("");
    }

    inFlightRef.current = true;
    const controller = new AbortController();
    askAbortRef.current = controller;
    const gen = ++askGenerationRef.current;

    const userEntry: ChatEntry = {
      id: nextEntryId("user"),
      role: "user",
      text: validation.query,
      timestamp: formatTime(),
    };

    setChatState((prev) => {
      const base = prev.scopeKey === currentScopeKey ? prev.entries : [];
      const filtered = isRetry ? base.filter((e) => e.role !== "error") : base;
      return {
        scopeKey: currentScopeKey,
        entries: isRetry ? filtered : [...filtered, userEntry],
      };
    });

    setIsAsking(true);

    try {
      const response = await askKnowledgeBase(
        activeWorkspaceId,
        selectedKbId,
        { query: validation.query },
        { signal: controller.signal }
      );

      if (controller.signal.aborted || askGenerationRef.current !== gen) {
        return;
      }

      const assistant = mapAskResponseToAssistantMessage(response);
      const assistantEntry: ChatEntry = {
        id: nextEntryId("assistant"),
        role: "assistant",
        timestamp: formatTime(),
        assistant,
      };

      setChatState((prev) => ({
        scopeKey: currentScopeKey,
        entries: [
          ...(prev.scopeKey === currentScopeKey ? prev.entries : []),
          assistantEntry,
        ],
      }));
    } catch (err: unknown) {
      if (controller.signal.aborted || askGenerationRef.current !== gen) {
        return;
      }

      const errorEntry: ChatEntry = {
        id: nextEntryId("error"),
        role: "error",
        timestamp: formatTime(),
        errorMessage: formatRagApiError(err),
        retryQuery: validation.query,
      };

      setChatState((prev) => ({
        scopeKey: currentScopeKey,
        entries: [
          ...(prev.scopeKey === currentScopeKey ? prev.entries : []),
          errorEntry,
        ],
      }));
    } finally {
      if (askGenerationRef.current === gen) {
        inFlightRef.current = false;
        setIsAsking(false);
        askAbortRef.current = null;
      }
    }
  };

  const handleFormSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    void submitQuery(input);
  };

  const selectedKb = knowledgeBases.find((kb) => kb.id === selectedKbId) ?? null;

  return (
    <div className="flex h-[calc(100vh-4rem)] flex-col gap-4 p-6">
      <PageHeader
        title="AI Support Chat"
        description={
          selectedKb
            ? `Grounded in ${selectedKb.name}`
            : "Ask questions grounded in your published knowledge base"
        }
      >
        <div className="flex flex-wrap items-center gap-2">
          {knowledgeBases.length > 0 && (
            <div className="flex items-center gap-1.5">
              <BookOpen className="h-4 w-4 text-muted-foreground" />
              <select
                aria-label="Select knowledge base"
                value={selectedKbId ?? ""}
                onChange={(e) => handleSelectKb(e.target.value)}
                disabled={kbLoading}
                className="h-8 rounded-md border border-border bg-background px-2.5 text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
              >
                {knowledgeBases.map((kb) => (
                  <option key={kb.id} value={kb.id}>
                    {kb.name}
                  </option>
                ))}
              </select>
            </div>
          )}

          <button
            type="button"
            onClick={handleRefresh}
            disabled={!activeWorkspaceId || kbLoading}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border bg-background px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-muted disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${kbLoading ? "animate-spin" : ""}`} />
            Refresh
          </button>

          <button
            type="button"
            onClick={handleClearChat}
            disabled={visibleEntries.length === 0 && !isAsking}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border bg-background px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-muted disabled:opacity-50"
          >
            <Trash2 className="h-3.5 w-3.5" />
            Clear chat
          </button>
        </div>
      </PageHeader>

      {kbError && (
        <div className="flex items-center justify-between rounded-lg border border-destructive/40 bg-destructive/10 px-4 py-2.5 text-xs text-destructive">
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{kbError}</span>
          </div>
          <button
            type="button"
            onClick={handleRefresh}
            className="font-medium underline underline-offset-2"
          >
            Retry
          </button>
        </div>
      )}

      <div className="flex flex-1 flex-col overflow-hidden rounded-xl border border-border bg-card">
        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          {authLoading || kbLoading ? (
            <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
              Loading knowledge bases...
            </div>
          ) : !activeWorkspaceId ? (
            <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
              Select a workspace to start chatting.
            </div>
          ) : knowledgeBases.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center gap-2 text-center text-sm text-muted-foreground">
              <BookOpen className="h-8 w-8 opacity-50" />
              <p>No knowledge bases found in this workspace.</p>
            </div>
          ) : visibleEntries.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center gap-2 text-center text-sm text-muted-foreground">
              <Bot className="h-8 w-8 opacity-50" />
              <p>
                Ask a question about{" "}
                <span className="font-medium text-foreground">
                  {selectedKb?.name ?? "your knowledge base"}
                </span>
                .
              </p>
            </div>
          ) : (
            visibleEntries.map((entry) => {
              if (entry.role === "user") {
                return (
                  <div key={entry.id} className="flex justify-end gap-3">
                    <div className="max-w-[75%] rounded-2xl rounded-tr-sm bg-primary px-4 py-2.5 text-sm text-primary-foreground">
                      <p className="whitespace-pre-wrap">{entry.text}</p>
                      <span className="mt-1 block text-right text-[10px] opacity-70">
                        {entry.timestamp}
                      </span>
                    </div>
                    <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary/15 text-primary">
                      <User className="h-4 w-4" />
                    </div>
                  </div>
                );
              }

              if (entry.role === "error") {
                return (
                  <div key={entry.id} className="flex justify-start gap-3">
                    <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-destructive/15 text-destructive">
                      <AlertCircle className="h-4 w-4" />
                    </div>
                    <div className="max-w-[75%] rounded-2xl rounded-tl-sm border border-destructive/30 bg-destructive/10 px-4 py-2.5 text-sm text-destructive">
                      <p>{entry.errorMessage}</p>
                      <button
                        type="button"
                        onClick={() => void submitQuery(entry.retryQuery, true)}
                        className="mt-2 inline-flex items-center gap-1 text-xs font-medium underline underline-offset-2"
                      >
                        <RotateCcw className="h-3 w-3" />
                        Retry
                      </button>
                    </div>
                  </div>
                );
              }

              return (
                <div key={entry.id} className="flex justify-start gap-3">
                  <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-muted text-foreground">
                    <Bot className="h-4 w-4" />
                  </div>
                  <div className="max-w-[80%] rounded-2xl rounded-tl-sm border border-border bg-muted/40 px-4 py-3 text-sm text-foreground">
                    <RagCitationList
                      claims={entry.assistant.claims}
                      citations={entry.assistant.citations}
                      insufficientEvidence={entry.assistant.insufficientEvidence}
                    />
                    <span className="mt-2 block text-[10px] text-muted-foreground">
                      {entry.timestamp}
                      {entry.assistant.model ? ` · ${entry.assistant.model}` : ""}
                    </span>
                  </div>
                </div>
              );
            })
          )}

          {isAsking && (
            <div className="flex justify-start gap-3">
              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-muted text-foreground">
                <Bot className="h-4 w-4" />
              </div>
              <div className="rounded-2xl rounded-tl-sm border border-border bg-muted/40 px-4 py-2.5 text-sm text-muted-foreground">
                Searching knowledge base...
              </div>
            </div>
          )}

          <div ref={messagesEndRef} />
        </div>

        <form
          onSubmit={handleFormSubmit}
          className="border-t border-border bg-background/60 p-3"
        >
          {validationError && (
            <p className="mb-2 text-xs text-destructive">{validationError}</p>
          )}
          <div className="flex items-center gap-2">
            <input
              type="text"
              value={input}
              onChange={(e) => {
                setInput(e.target.value);
                if (validationError) setValidationError(null);
              }}
              placeholder={
                selectedKb
                  ? `Ask a question about ${selectedKb.name}...`
                  : "Select a knowledge base to ask a question..."
              }
              disabled={!selectedKbId || isAsking}
              className="flex-1 rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring disabled:opacity-50"
            />
            <button
              type="submit"
              disabled={!selectedKbId || isAsking || input.trim().length === 0}
              className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-primary px-4 text-sm font-medium text-primary-foreground transition-colors hover:bg-primary/90 disabled:opacity-50"
            >
              <Send className="h-4 w-4" />
              Send
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
