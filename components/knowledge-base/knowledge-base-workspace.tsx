'use client';

import * as React from 'react';
import {
  Search,
  BookOpen,
  FileText,
  Layers,
  Upload,
  RefreshCw,
  AlertCircle,
  X,
} from 'lucide-react';
import { Input } from '@/components/ui/input';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { ScrollArea } from '@/components/ui/scroll-area';
import { StatCard } from '@/components/layout/stat-card';
import { PageHeader } from '@/components/layout/page-header';
import { useAuth } from '@/lib/auth/use-auth';
import { ApiError } from '@/lib/api/client';
import {
  getKnowledgeDocument,
  listKnowledgeBases,
  listKnowledgeDocuments,
} from '@/lib/api/knowledge';
import type {
  KnowledgeBase,
  KnowledgeDocumentDetail,
  KnowledgeDocumentSummary,
  KnowledgeDocumentTransitionResponse,
  KnowledgeDocumentUploadResponse,
} from '@/lib/types/knowledge';
import { KnowledgeArticleCard } from './knowledge-article-card';
import { KnowledgeArticleDetail } from './knowledge-article-detail';
import {
  PROCESSING_POLL_INTERVAL_MS,
  hasReachedPollLimit,
  isTerminalProcessingStatus,
} from './knowledge-processing-status';
import { KnowledgeUploadDialog } from './knowledge-upload-dialog';

const STATUS_FILTERS: { value: string; label: string }[] = [
  { value: 'all', label: 'All Statuses' },
  { value: 'published', label: 'Published' },
  { value: 'under_review', label: 'Under Review' },
  { value: 'draft', label: 'Draft' },
  { value: 'archived', label: 'Archived' },
];

export function KnowledgeBaseWorkspace() {
  const { activeWorkspace, isLoading: authLoading, isAuthenticated } = useAuth();
  const workspaceId = activeWorkspace?.workspace_id ?? null;

  const [knowledgeBases, setKnowledgeBases] = React.useState<KnowledgeBase[]>([]);
  const [loadedKbWorkspaceId, setLoadedKbWorkspaceId] = React.useState<string | null>(
    null
  );
  const [selectedKbId, setSelectedKbId] = React.useState<string | null>(null);
  const [kbLoading, setKbLoading] = React.useState(false);
  const [kbError, setKbError] = React.useState<string | null>(null);

  const [documents, setDocuments] = React.useState<KnowledgeDocumentSummary[]>([]);
  const [loadedDocsKey, setLoadedDocsKey] = React.useState<string | null>(null);
  const [totalDocuments, setTotalDocuments] = React.useState(0);
  const [docsLoading, setDocsLoading] = React.useState(false);
  const [docsError, setDocsError] = React.useState<string | null>(null);

  const [selectedDocId, setSelectedDocId] = React.useState<string | null>(null);
  const [docDetail, setDocDetail] = React.useState<KnowledgeDocumentDetail | null>(null);
  const [loadedDetailKey, setLoadedDetailKey] = React.useState<string | null>(null);
  const [detailLoading, setDetailLoading] = React.useState(false);
  const [detailError, setDetailError] = React.useState<string | null>(null);
  const [mobileDetailOpen, setMobileDetailOpen] = React.useState(false);

  const [searchQuery, setSearchQuery] = React.useState('');
  const [selectedStatus, setSelectedStatus] = React.useState('all');
  const [uploadOpen, setUploadOpen] = React.useState(false);
  const [pollLimitReached, setPollLimitReached] = React.useState(false);
  const [manualRefreshing, setManualRefreshing] = React.useState(false);

  const pollAttemptsRef = React.useRef(0);
  const pollInFlightReqRef = React.useRef<symbol | null>(null);
  const manualRefreshControllerRef = React.useRef<AbortController | null>(null);
  const manualRefreshTokenRef = React.useRef<symbol | null>(null);
  const kbGenRef = React.useRef(0);
  const docsGenRef = React.useRef(0);
  const detailGenRef = React.useRef(0);
  const [initialDetailReadyKey, setInitialDetailReadyKey] = React.useState<string | null>(
    null
  );

  // Derived identity-guarded state so stale data from a previous workspace/KB/doc never renders
  const isKbForCurrentWorkspace = Boolean(
    workspaceId && loadedKbWorkspaceId === workspaceId
  );
  const visibleKnowledgeBases = isKbForCurrentWorkspace ? knowledgeBases : [];
  const visibleKbError = isKbForCurrentWorkspace ? kbError : null;
  const visibleSelectedKbId =
    isKbForCurrentWorkspace &&
    selectedKbId &&
    knowledgeBases.some((kb) => kb.id === selectedKbId)
      ? selectedKbId
      : null;

  const currentDocsKey =
    workspaceId && visibleSelectedKbId ? `${workspaceId}:${visibleSelectedKbId}` : null;
  const isDocsForCurrentSelection = Boolean(
    currentDocsKey && loadedDocsKey === currentDocsKey
  );
  const visibleDocuments = React.useMemo(
    () => (isDocsForCurrentSelection ? documents : []),
    [isDocsForCurrentSelection, documents]
  );
  const visibleTotalDocuments = isDocsForCurrentSelection ? totalDocuments : 0;
  const visibleDocsError = isDocsForCurrentSelection ? docsError : null;

  const currentDetailKey =
    workspaceId && visibleSelectedKbId && selectedDocId
      ? `${workspaceId}:${visibleSelectedKbId}:${selectedDocId}`
      : null;
  const isDetailForCurrentSelection = Boolean(
    currentDetailKey && loadedDetailKey === currentDetailKey
  );
  const visibleDocDetail = isDetailForCurrentSelection ? docDetail : null;
  const visibleDetailError = isDetailForCurrentSelection ? detailError : null;
  const visibleDetailLoading =
    Boolean(currentDetailKey) && !isDetailForCurrentSelection && detailLoading;

  // 1. Load Knowledge Bases when workspace changes
  const fetchKbs = React.useCallback(async (wsId: string, signal?: AbortSignal) => {
    const gen = ++kbGenRef.current;
    docsGenRef.current += 1;
    detailGenRef.current += 1;
    setKnowledgeBases([]);
    setSelectedKbId(null);
    setDocuments([]);
    setTotalDocuments(0);
    setSelectedDocId(null);
    setDocDetail(null);
    setInitialDetailReadyKey(null);
    setKbLoading(true);
    setKbError(null);
    try {
      const res = await listKnowledgeBases(wsId, { signal });
      if (signal?.aborted || gen !== kbGenRef.current) return;
      setKnowledgeBases(res.items);
      setLoadedKbWorkspaceId(wsId);
      const defaultKb = res.items.find((kb) => kb.is_default) ?? res.items[0] ?? null;
      setSelectedKbId(defaultKb?.id ?? null);
    } catch (err) {
      if (signal?.aborted || gen !== kbGenRef.current) return;
      setKnowledgeBases([]);
      setLoadedKbWorkspaceId(wsId);
      setSelectedKbId(null);
      setKbError(
        err instanceof ApiError ? err.message : 'Failed to load Knowledge Bases.'
      );
    } finally {
      if (!signal?.aborted && gen === kbGenRef.current) {
        setKbLoading(false);
      }
    }
  }, []);

  React.useEffect(() => {
    if (authLoading || !isAuthenticated || !workspaceId) {
      return;
    }
    const controller = new AbortController();
    void Promise.resolve().then(() => fetchKbs(workspaceId, controller.signal));
    return () => controller.abort();
  }, [authLoading, isAuthenticated, workspaceId, fetchKbs]);

  // 2. Load documents when selected Knowledge Base changes
  const fetchDocuments = React.useCallback(
    async (
      wsId: string,
      kbId: string,
      preserveSelectionId?: string,
      signal?: AbortSignal
    ) => {
      const gen = ++docsGenRef.current;
      detailGenRef.current += 1;
      setDocuments([]);
      setTotalDocuments(0);
      setSelectedDocId(null);
      setDocDetail(null);
      setInitialDetailReadyKey(null);
      setDocsLoading(true);
      setDocsError(null);
      try {
        const res = await listKnowledgeDocuments(wsId, kbId, {
          limit: 50,
          offset: 0,
          signal,
        });
        if (signal?.aborted || gen !== docsGenRef.current) return;
        setDocuments(res.items);
        setLoadedDocsKey(`${wsId}:${kbId}`);
        setTotalDocuments(res.total);
        setSelectedDocId((prev) => {
          const target = preserveSelectionId ?? prev;
          if (target && res.items.some((d) => d.id === target)) {
            return target;
          }
          return res.items[0]?.id ?? null;
        });
      } catch (err) {
        if (signal?.aborted || gen !== docsGenRef.current) return;
        setDocuments([]);
        setLoadedDocsKey(`${wsId}:${kbId}`);
        setTotalDocuments(0);
        setDocsError(
          err instanceof ApiError ? err.message : 'Failed to load documents.'
        );
      } finally {
        if (!signal?.aborted && gen === docsGenRef.current) {
          setDocsLoading(false);
        }
      }
    },
    []
  );

  React.useEffect(() => {
    if (!workspaceId || !visibleSelectedKbId) {
      return;
    }
    const controller = new AbortController();
    void Promise.resolve().then(() =>
      fetchDocuments(workspaceId, visibleSelectedKbId, undefined, controller.signal)
    );
    return () => controller.abort();
  }, [workspaceId, visibleSelectedKbId, fetchDocuments]);

  // 3. Load document details when selection changes
  const fetchDetail = React.useCallback(
    async (
      wsId: string,
      kbId: string,
      docId: string,
      silent = false,
      signal?: AbortSignal
    ) => {
      const reqGen = ++detailGenRef.current;
      if (!silent) {
        setDocDetail(null);
        setInitialDetailReadyKey(null);
        setDetailLoading(true);
        setDetailError(null);
      }
      try {
        const detail = await getKnowledgeDocument(wsId, kbId, docId, { signal });
        if (signal?.aborted || reqGen !== detailGenRef.current) return null;
        setDocDetail(detail);
        setLoadedDetailKey(`${wsId}:${kbId}:${docId}`);
        setInitialDetailReadyKey(`${wsId}:${kbId}:${docId}`);
        setDocuments((prev) =>
          prev.map((item) =>
            item.id === detail.id
              ? {
                  ...item,
                  status: detail.status,
                  processing_status:
                    detail.current_version?.processing_status ?? item.processing_status,
                }
              : item
          )
        );
        return detail;
      } catch (err) {
        if (signal?.aborted || reqGen !== detailGenRef.current) return null;
        if (!silent) {
          setDocDetail(null);
          setLoadedDetailKey(`${wsId}:${kbId}:${docId}`);
          setDetailError(
            err instanceof ApiError ? err.message : 'Failed to load document details.'
          );
        }
        return null;
      } finally {
        if (!silent && !signal?.aborted && reqGen === detailGenRef.current) {
          setDetailLoading(false);
        }
      }
    },
    []
  );

  React.useEffect(() => {
    pollAttemptsRef.current = 0;
    pollInFlightReqRef.current = null;
    if (manualRefreshControllerRef.current) {
      manualRefreshControllerRef.current.abort();
      manualRefreshControllerRef.current = null;
    }
    manualRefreshTokenRef.current = null;
    if (!workspaceId || !visibleSelectedKbId || !selectedDocId) {
      return;
    }
    const controller = new AbortController();
    void Promise.resolve().then(() => {
      setPollLimitReached(false);
      setManualRefreshing(false);
      return fetchDetail(
        workspaceId,
        visibleSelectedKbId,
        selectedDocId,
        false,
        controller.signal
      );
    });
    return () => {
      controller.abort();
      if (manualRefreshControllerRef.current) {
        manualRefreshControllerRef.current.abort();
        manualRefreshControllerRef.current = null;
      }
    };
  }, [workspaceId, visibleSelectedKbId, selectedDocId, fetchDetail]);

  // 4. Bounded recursive setTimeout polling (3s interval, max 40 attempts)
  const currentProcessingStatus =
    visibleDocDetail?.current_version?.processing_status ?? null;
  const selectionKey = currentDetailKey;

  React.useEffect(() => {
    if (
      !workspaceId ||
      !visibleSelectedKbId ||
      !selectedDocId ||
      !selectionKey ||
      initialDetailReadyKey !== selectionKey ||
      !currentProcessingStatus ||
      isTerminalProcessingStatus(currentProcessingStatus) ||
      pollLimitReached
    ) {
      return;
    }

    let cancelled = false;
    let timerId: ReturnType<typeof setTimeout> | null = null;
    const controller = new AbortController();

    const scheduleNext = () => {
      if (cancelled) return;
      if (hasReachedPollLimit(pollAttemptsRef.current)) {
        setPollLimitReached(true);
        return;
      }
      timerId = setTimeout(async () => {
        if (cancelled || pollInFlightReqRef.current !== null) return;
        const reqToken = Symbol('poll');
        pollInFlightReqRef.current = reqToken;
        pollAttemptsRef.current += 1;
        try {
          await fetchDetail(
            workspaceId,
            visibleSelectedKbId,
            selectedDocId,
            true,
            controller.signal
          );
        } finally {
          if (pollInFlightReqRef.current === reqToken) {
            pollInFlightReqRef.current = null;
          }
        }
        if (!cancelled) {
          if (hasReachedPollLimit(pollAttemptsRef.current)) {
            setPollLimitReached(true);
          } else {
            scheduleNext();
          }
        }
      }, PROCESSING_POLL_INTERVAL_MS);
    };

    scheduleNext();

    return () => {
      cancelled = true;
      if (timerId !== null) clearTimeout(timerId);
      controller.abort();
    };
  }, [
    workspaceId,
    visibleSelectedKbId,
    selectedDocId,
    selectionKey,
    initialDetailReadyKey,
    currentProcessingStatus,
    pollLimitReached,
    fetchDetail,
  ]);

  const handleManualRefresh = async () => {
    if (
      !workspaceId ||
      !visibleSelectedKbId ||
      !selectedDocId ||
      manualRefreshing ||
      pollInFlightReqRef.current !== null
    ) {
      return;
    }
    const reqToken = Symbol('manual-refresh');
    const controller = new AbortController();
    pollInFlightReqRef.current = reqToken;
    manualRefreshTokenRef.current = reqToken;
    manualRefreshControllerRef.current = controller;
    setManualRefreshing(true);
    try {
      await fetchDetail(
        workspaceId,
        visibleSelectedKbId,
        selectedDocId,
        true,
        controller.signal
      );
    } finally {
      if (pollInFlightReqRef.current === reqToken) {
        pollInFlightReqRef.current = null;
      }
      if (manualRefreshTokenRef.current === reqToken) {
        manualRefreshTokenRef.current = null;
        manualRefreshControllerRef.current = null;
        setManualRefreshing(false);
      }
    }
  };

  const handleUploaded = (res: KnowledgeDocumentUploadResponse) => {
    if (!workspaceId || !visibleSelectedKbId) return;
    pollAttemptsRef.current = 0;
    setPollLimitReached(false);
    void fetchDocuments(workspaceId, visibleSelectedKbId, res.document_id);
  };

  const handleTransitionSuccess = (res: KnowledgeDocumentTransitionResponse) => {
    if (!workspaceId || !visibleSelectedKbId) return;
    void fetchDetail(workspaceId, visibleSelectedKbId, res.document_id);
    void fetchDocuments(workspaceId, visibleSelectedKbId, res.document_id);
  };

  const handleConflictRefresh = (documentId: string) => {
    if (!workspaceId || !visibleSelectedKbId) return;
    void fetchDetail(workspaceId, visibleSelectedKbId, documentId);
  };

  const filteredDocuments = React.useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return visibleDocuments.filter((doc) => {
      if (selectedStatus !== 'all' && doc.status !== selectedStatus) return false;
      if (!q) return true;
      return (
        doc.title.toLowerCase().includes(q) ||
        doc.display_id.toLowerCase().includes(q) ||
        doc.category.toLowerCase().includes(q)
      );
    });
  }, [visibleDocuments, searchQuery, selectedStatus]);

  const indexedCount = visibleDocuments.filter(
    (d) => d.processing_status === 'indexed'
  ).length;
  const publishedCount = visibleDocuments.filter((d) => d.status === 'published').length;

  if (authLoading) {
    return (
      <div className="p-6 text-sm text-muted-foreground">
        Loading workspace session...
      </div>
    );
  }

  if (!isAuthenticated || !workspaceId) {
    return (
      <div className="p-6 text-sm text-muted-foreground">
        Select an active workspace to view Knowledge Base documents.
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Knowledge Base"
        description="Manage workspace documents, ingestion status, and versions."
      >
        {visibleSelectedKbId && (
          <Button onClick={() => setUploadOpen(true)}>
            <Upload className="h-4 w-4 mr-2" />
            Upload Document
          </Button>
        )}
      </PageHeader>

      <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
        <StatCard
          label="Total Documents"
          value={String(visibleTotalDocuments)}
          icon={FileText}
        />
        <StatCard
          label="Published (Loaded)"
          value={String(publishedCount)}
          icon={BookOpen}
        />
        <StatCard
          label="Indexed (Loaded)"
          value={String(indexedCount)}
          icon={Layers}
        />
      </div>

      {visibleKbError && (
        <div className="flex items-center justify-between rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
          <span className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4" />
            {visibleKbError}
          </span>
          <Button
            variant="outline"
            size="sm"
            onClick={() => void fetchKbs(workspaceId)}
          >
            <RefreshCw className="h-3.5 w-3.5 mr-1" />
            Retry
          </Button>
        </div>
      )}

      {!kbLoading && visibleKnowledgeBases.length === 0 && !visibleKbError ? (
        <div className="rounded-xl border bg-card p-8 text-center text-sm text-muted-foreground">
          No Knowledge Bases found in this workspace.
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            {visibleKnowledgeBases.map((kb) => (
              <Badge
                key={kb.id}
                variant={kb.id === visibleSelectedKbId ? 'default' : 'outline'}
                className="cursor-pointer px-3 py-1 text-xs"
                onClick={() => setSelectedKbId(kb.id)}
              >
                {kb.name}
                {kb.is_default ? ' (Default)' : ''}
              </Badge>
            ))}
          </div>

          <div className="flex flex-col sm:flex-row gap-3">
            <div className="relative flex-1">
              <Search className="absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
              <Input
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Filter loaded documents by title, ID, or category..."
                className="pl-9"
              />
            </div>
            <div className="flex flex-wrap gap-1.5">
              {STATUS_FILTERS.map((f) => (
                <Button
                  key={f.value}
                  type="button"
                  size="sm"
                  variant={selectedStatus === f.value ? 'default' : 'outline'}
                  onClick={() => setSelectedStatus(f.value)}
                >
                  {f.label}
                </Button>
              ))}
            </div>
          </div>

          {visibleDocsError ? (
            <div className="flex items-center justify-between rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
              <span>{visibleDocsError}</span>
              {visibleSelectedKbId && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void fetchDocuments(workspaceId, visibleSelectedKbId)}
                >
                  Retry
                </Button>
              )}
            </div>
          ) : (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
              <div className="lg:col-span-5">
                <ScrollArea className="h-[540px] pr-3">
                  {docsLoading ? (
                    <div className="p-6 text-sm text-muted-foreground">
                      Loading documents...
                    </div>
                  ) : filteredDocuments.length === 0 ? (
                    <div className="rounded-xl border bg-card p-6 text-center text-sm text-muted-foreground">
                      No documents match the current view.
                    </div>
                  ) : (
                    <div className="space-y-3">
                      {filteredDocuments.map((doc) => (
                        <KnowledgeArticleCard
                          key={doc.id}
                          document={doc}
                          isSelected={doc.id === selectedDocId}
                          onSelect={(id) => {
                            setSelectedDocId(id);
                            setMobileDetailOpen(true);
                          }}
                        />
                      ))}
                    </div>
                  )}
                </ScrollArea>
              </div>

              <div className="hidden lg:block lg:col-span-7">
                <KnowledgeArticleDetail
                  document={visibleDocDetail}
                  workspaceId={workspaceId}
                  knowledgeBaseId={visibleSelectedKbId}
                  workspaceRole={activeWorkspace?.role ?? null}
                  onTransitionSuccess={handleTransitionSuccess}
                  onConflictRefresh={handleConflictRefresh}
                  loading={visibleDetailLoading}
                  error={visibleDetailError}
                  pollLimitReached={pollLimitReached}
                  onManualRefresh={handleManualRefresh}
                  isRefreshing={manualRefreshing}
                />
              </div>
            </div>
          )}
        </>
      )}

      {mobileDetailOpen && (
        <div className="fixed inset-0 z-50 bg-background/95 p-4 overflow-y-auto lg:hidden">
          <div className="flex justify-end mb-3">
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setMobileDetailOpen(false)}
            >
              <X className="h-4 w-4 mr-1" />
              Close
            </Button>
          </div>
          <KnowledgeArticleDetail
            document={visibleDocDetail}
            workspaceId={workspaceId}
            knowledgeBaseId={visibleSelectedKbId}
            workspaceRole={activeWorkspace?.role ?? null}
            onTransitionSuccess={handleTransitionSuccess}
            onConflictRefresh={handleConflictRefresh}
            loading={visibleDetailLoading}
            error={visibleDetailError}
            pollLimitReached={pollLimitReached}
            onManualRefresh={handleManualRefresh}
            isRefreshing={manualRefreshing}
          />
        </div>
      )}

      {visibleSelectedKbId && (
        <KnowledgeUploadDialog
          open={uploadOpen}
          onOpenChange={setUploadOpen}
          workspaceId={workspaceId}
          knowledgeBaseId={visibleSelectedKbId}
          onUploaded={handleUploaded}
        />
      )}
    </div>
  );
}
