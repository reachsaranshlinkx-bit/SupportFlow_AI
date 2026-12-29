'use client';

import * as React from 'react';
import {
  AlertCircle,
  BookOpen,
  ChevronRight,
  Sparkles,
  User,
  Wrench,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { ScrollArea } from '@/components/ui/scroll-area';
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from '@/components/ui/accordion';
import { SupportTicketDetail } from '@/lib/demo/types';
import { formatCurrency, getTicketCategoryLabel } from '@/lib/demo/demo-helpers';
import { RagCitationList } from '@/components/chat/rag-citation-list';
import {
  mapAskResponseToAssistantMessage,
  type RagAssistantMessage,
} from '@/components/chat/rag-chat-helpers';
import {
  buildTicketInvestigationQuery,
  formatInvestigationApiError,
  selectInitialKnowledgeBaseId,
} from '@/components/tickets/ai-investigation-helpers';
import { askKnowledgeBase, listKnowledgeBases } from '@/lib/api/knowledge';
import { useAuth } from '@/lib/auth/use-auth';
import type { KnowledgeBase } from '@/lib/types/knowledge';

interface AiInvestigationPanelProps {
  ticket: SupportTicketDetail;
  onActionApprove?: () => void;
  isCollapsed?: boolean;
  onToggleCollapse?: () => void;
  className?: string;
}

export function AiInvestigationPanel({
  ticket,
  isCollapsed = false,
  onToggleCollapse,
  className,
}: AiInvestigationPanelProps) {
  const { activeWorkspace } = useAuth();
  const activeWorkspaceId = activeWorkspace?.workspace_id ?? null;

  const [kbs, setKbs] = React.useState<KnowledgeBase[]>([]);
  const [kbLoading, setKbLoading] = React.useState(false);
  const [kbError, setKbError] = React.useState<string | null>(null);
  const [selectedKbId, setSelectedKbId] = React.useState<string | null>(null);

  const [analysis, setAnalysis] = React.useState<RagAssistantMessage | null>(null);
  const [isAnalyzing, setIsAnalyzing] = React.useState(false);
  const [analysisError, setAnalysisError] = React.useState<string | null>(null);

  const kbGenRef = React.useRef(0);
  const kbAbortRef = React.useRef<AbortController | null>(null);
  const askGenRef = React.useRef(0);
  const askAbortRef = React.useRef<AbortController | null>(null);

  React.useEffect(() => {
    askAbortRef.current?.abort();
    askAbortRef.current = null;
    askGenRef.current += 1;

    Promise.resolve().then(() => {
      setAnalysis(null);
      setIsAnalyzing(false);
      setAnalysisError(null);
    });
  }, [activeWorkspaceId, ticket.id]);

  React.useEffect(() => {
    if (!activeWorkspaceId) {
      kbAbortRef.current?.abort();
      kbAbortRef.current = null;
      kbGenRef.current += 1;
      Promise.resolve().then(() => {
        setKbs([]);
        setSelectedKbId(null);
        setKbLoading(false);
        setKbError(null);
      });
      return;
    }

    kbAbortRef.current?.abort();
    const controller = new AbortController();
    kbAbortRef.current = controller;
    const gen = ++kbGenRef.current;

    Promise.resolve().then(() => {
      if (controller.signal.aborted || kbGenRef.current !== gen) return;
      setKbLoading(true);
      setKbError(null);
    });

    listKnowledgeBases(activeWorkspaceId, { signal: controller.signal })
      .then((res) => {
        if (controller.signal.aborted || kbGenRef.current !== gen) return;
        setKbs(res.items);
        setSelectedKbId(selectInitialKnowledgeBaseId(res.items));
        setKbLoading(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || kbGenRef.current !== gen) return;
        setKbs([]);
        setSelectedKbId(null);
        setKbLoading(false);
        setKbError(formatInvestigationApiError(err));
      });

    return () => {
      controller.abort();
    };
  }, [activeWorkspaceId]);

  React.useEffect(() => {
    return () => {
      askAbortRef.current?.abort();
      askAbortRef.current = null;
      askGenRef.current += 1;
    };
  }, []);

  const handleAnalyze = async () => {
    if (!activeWorkspaceId || !selectedKbId || isAnalyzing) return;

    const firstPublicCustomerMessage = ticket.messages?.find(
      (m) => m.authorType === 'customer' && m.visibility === 'public'
    );
    const query = buildTicketInvestigationQuery({
      subject: ticket.subject,
      category: ticket.category,
      description: firstPublicCustomerMessage?.content,
    });
    if (!query) {
      setAnalysisError('Ticket subject is required to run a knowledge base lookup.');
      return;
    }

    askAbortRef.current?.abort();
    const controller = new AbortController();
    askAbortRef.current = controller;
    const gen = ++askGenRef.current;

    setAnalysis(null);
    setIsAnalyzing(true);
    setAnalysisError(null);

    try {
      const response = await askKnowledgeBase(
        activeWorkspaceId,
        selectedKbId,
        { query },
        { signal: controller.signal }
      );
      if (controller.signal.aborted || askGenRef.current !== gen) return;
      setAnalysis(mapAskResponseToAssistantMessage(response));
    } catch (err: unknown) {
      if (controller.signal.aborted || askGenRef.current !== gen) return;
      setAnalysisError(formatInvestigationApiError(err));
    } finally {
      if (askGenRef.current === gen) {
        setIsAnalyzing(false);
        askAbortRef.current = null;
      }
    }
  };

  if (isCollapsed) {
    return (
      <aside className={cn('flex w-14 shrink-0 flex-col items-center border-l bg-card/50 py-3 transition-all', className)}>
        <Button
          variant="ghost"
          size="icon"
          onClick={onToggleCollapse}
          aria-label="Expand AI Investigation Panel"
          className="h-8 w-8"
        >
          <Sparkles className="h-4 w-4 text-primary" />
        </Button>
      </aside>
    );
  }

  return (
    <aside className={cn('flex h-full w-full shrink-0 flex-col overflow-hidden border-l bg-card/50 md:w-80 lg:w-[380px]', className)}>
      <div className="flex items-center justify-between border-b px-4 py-3">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-primary" />
          <span className="text-sm font-semibold">AI Investigation</span>
        </div>
        {onToggleCollapse && (
          <Button
            variant="ghost"
            size="icon"
            onClick={onToggleCollapse}
            aria-label="Collapse AI Investigation Panel"
            className="h-7 w-7"
          >
            <ChevronRight className="h-4 w-4" />
          </Button>
        )}
      </div>

      <ScrollArea className="flex-1 px-4">
        <Accordion type="multiple" defaultValue={['rag', 'context', 'actions']} className="py-2">
          <AccordionItem value="rag" className="border-b border-border/60">
            <AccordionTrigger className="py-2.5 text-xs font-semibold hover:no-underline">
              <div className="flex items-center gap-2">
                <BookOpen className="h-3.5 w-3.5 text-primary" />
                <span>Knowledge Base Policy Lookup</span>
              </div>
            </AccordionTrigger>
            <AccordionContent className="space-y-3 pt-1 text-xs">
              {!activeWorkspaceId ? (
                <p className="text-muted-foreground">Select a workspace to query knowledge bases.</p>
              ) : kbLoading ? (
                <p className="text-muted-foreground">Loading knowledge bases...</p>
              ) : kbError ? (
                <p className="text-destructive">{kbError}</p>
              ) : kbs.length === 0 ? (
                <p className="text-muted-foreground">No knowledge bases found in this workspace.</p>
              ) : (
                <>
                  <div className="space-y-1.5">
                    <label htmlFor="ticket-kb-select" className="text-[11px] font-medium text-muted-foreground">
                      Knowledge Base
                    </label>
                    <select
                      id="ticket-kb-select"
                      value={selectedKbId ?? ''}
                      onChange={(e) => {
                        askAbortRef.current?.abort();
                        askAbortRef.current = null;
                        askGenRef.current += 1;
                        setSelectedKbId(e.target.value || null);
                        setAnalysis(null);
                        setAnalysisError(null);
                        setIsAnalyzing(false);
                      }}
                      disabled={isAnalyzing}
                      className="h-8 w-full rounded-md border border-border bg-background px-2 text-xs text-foreground"
                    >
                      {selectedKbId === null && (
                        <option value="">Select a knowledge base...</option>
                      )}
                      {kbs.map((kb) => (
                        <option key={kb.id} value={kb.id}>
                          {kb.name}
                        </option>
                      ))}
                    </select>
                  </div>

                  <Button
                    type="button"
                    size="sm"
                    onClick={() => void handleAnalyze()}
                    disabled={!selectedKbId || isAnalyzing}
                    className="w-full text-xs"
                  >
                    <Sparkles className="mr-1.5 h-3.5 w-3.5" />
                    {isAnalyzing ? 'Analyzing...' : 'Analyze with Knowledge Base'}
                  </Button>

                  {analysisError && (
                    <div className="flex items-start gap-1.5 rounded-md border border-destructive/40 bg-destructive/10 p-2 text-destructive">
                      <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span>{analysisError}</span>
                    </div>
                  )}

                  {analysis && (
                    <div className="rounded-lg border bg-background/60 p-2.5">
                      <RagCitationList
                        claims={analysis.claims}
                        citations={analysis.citations}
                        insufficientEvidence={analysis.insufficientEvidence}
                      />
                    </div>
                  )}
                </>
              )}
            </AccordionContent>
          </AccordionItem>

          <AccordionItem value="context" className="border-b border-border/60">
            <AccordionTrigger className="py-2.5 text-xs font-semibold hover:no-underline">
              <div className="flex items-center gap-2">
                <User className="h-3.5 w-3.5 text-muted-foreground" />
                <span>Customer & Commerce Context</span>
              </div>
            </AccordionTrigger>
            <AccordionContent className="space-y-2 pt-1 text-xs">
              <div className="rounded-lg bg-muted/40 p-2.5 space-y-1">
                <p className="font-medium">{ticket.customer.name}</p>
                <p className="text-muted-foreground">{ticket.customer.email}</p>
                <p className="text-muted-foreground">
                  Category: {getTicketCategoryLabel(ticket.category)}
                </p>
              </div>
              {ticket.order && (
                <div className="rounded-lg bg-muted/40 p-2.5 space-y-1">
                  <p className="font-medium">Order {ticket.order.orderNumber}</p>
                  <p className="text-muted-foreground">
                    Total: {formatCurrency(ticket.order.totalMinor, ticket.order.currency)} · {ticket.order.status}
                  </p>
                </div>
              )}
            </AccordionContent>
          </AccordionItem>

          <AccordionItem value="actions" className="border-b-0">
            <AccordionTrigger className="py-2.5 text-xs font-semibold hover:no-underline">
              <div className="flex items-center gap-2">
                <Wrench className="h-3.5 w-3.5 text-muted-foreground" />
                <span>Automated Actions (Preview — Coming Soon)</span>
              </div>
            </AccordionTrigger>
            <AccordionContent className="space-y-2 pt-1 text-xs">
              <p className="text-muted-foreground">
                Automated refunds, replacements, and order telemetry mutations are not yet enabled.
              </p>
              <Button size="sm" variant="outline" className="w-full text-xs" disabled>
                Execute Action (Coming Soon)
              </Button>
            </AccordionContent>
          </AccordionItem>
        </Accordion>
      </ScrollArea>
    </aside>
  );
}
