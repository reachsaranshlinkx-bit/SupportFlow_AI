'use client';

import * as React from 'react';
import { useSearchParams, useRouter } from 'next/navigation';
import {
  Search,
  BookOpen,
  Sparkles,
  ShieldCheck,
  FileText,
  Layers,
  X,
} from 'lucide-react';
import { Input } from '@/components/ui/input';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { ScrollArea } from '@/components/ui/scroll-area';
import { StatCard } from '@/components/layout/stat-card';
import { PageHeader } from '@/components/layout/page-header';
import { PolicyDocument } from '@/lib/demo/types';
import {
  getAllPolicyDocuments,
  getPolicyDocumentById,
  filterPolicyDocuments,
  getKnowledgeBaseMetrics,
  getTicketsCitingPolicy,
} from '@/lib/demo/demo-helpers';
import { KnowledgeArticleCard } from './knowledge-article-card';
import { KnowledgeArticleDetail } from './knowledge-article-detail';

const CATEGORY_FILTERS: { value: string; label: string }[] = [
  { value: 'all', label: 'All Domains' },
  { value: 'damaged_goods', label: 'Damaged Goods' },
  { value: 'shipping', label: 'Shipping & Delivery' },
  { value: 'returns_refunds', label: 'Returns & Refunds' },
  { value: 'billing', label: 'Billing & Charges' },
  { value: 'cancellation', label: 'Cancellation' },
  { value: 'warranty', label: 'Hardware Warranty' },
  { value: 'vip_courtesy', label: 'VIP Courtesy' },
  { value: 'general', label: 'General' },
];

const STATUS_FILTERS: { value: string; label: string }[] = [
  { value: 'all', label: 'All Statuses' },
  { value: 'published', label: 'Published' },
  { value: 'under_review', label: 'Under Review' },
];

export function KnowledgeBaseWorkspace() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const articleQuery = searchParams?.get('article');

  const [activeArticleId, setActiveArticleId] = React.useState<string | null>(null);
  const [mobileDetailOpen, setMobileDetailOpen] = React.useState(Boolean(articleQuery));
  const [searchQuery, setSearchQuery] = React.useState('');
  const [selectedCategory, setSelectedCategory] = React.useState('all');
  const [selectedStatus, setSelectedStatus] = React.useState('all');

  // Compute metrics
  const metrics = React.useMemo(() => getKnowledgeBaseMetrics(), []);

  // Filtered documents
  const filteredDocuments = React.useMemo(() => {
    return filterPolicyDocuments(searchQuery, selectedCategory, selectedStatus);
  }, [searchQuery, selectedCategory, selectedStatus]);

  // Selected document record derived deterministically
  const selectedDocument = React.useMemo(() => {
    if (activeArticleId) {
      const doc = getPolicyDocumentById(activeArticleId);
      if (doc) return doc;
    }
    if (articleQuery) {
      const doc = getPolicyDocumentById(articleQuery);
      if (doc) return doc;
    }
    return filteredDocuments[0] || getAllPolicyDocuments()[0] || null;
  }, [activeArticleId, articleQuery, filteredDocuments]);

  // Citation counts map for fast lookup
  const citationCounts = React.useMemo(() => {
    const counts: Record<string, number> = {};
    for (const doc of getAllPolicyDocuments()) {
      counts[doc.id] = getTicketsCitingPolicy(doc.id).length;
    }
    return counts;
  }, []);

  const handleSelectDocument = (doc: PolicyDocument) => {
    setActiveArticleId(doc.id);
    setMobileDetailOpen(true);
    router.replace(`/knowledge-base?article=${doc.id}`, { scroll: false });
  };

  const handleBackToList = () => {
    setMobileDetailOpen(false);
    if (articleQuery) {
      router.replace('/knowledge-base', { scroll: false });
    }
  };

  const handleClearFilters = () => {
    setSearchQuery('');
    setSelectedCategory('all');
    setSelectedStatus('all');
  };

  const isMobileDetailVisible = mobileDetailOpen || Boolean(articleQuery);

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <PageHeader
        title="Knowledge Base & Policy Repository"
        description="Canonical e-commerce store policies and compliance rules cited by AI investigation agents and supervisor workflows."
      >
        <div className="flex items-center gap-2">
          <Badge variant="outline" className="text-xs font-mono px-2.5 py-1 text-primary border-primary/30 bg-primary/5">
            Synthetic Demo Data
          </Badge>
        </div>
      </PageHeader>

      {/* Top Metrics Row */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <StatCard
          label="Policy Documents"
          value={metrics.totalArticles.toString()}
          delta="Canonical store rules"
          deltaType="neutral"
          icon={BookOpen}
          iconColor="text-primary"
        />
        <StatCard
          label="Active Ticket Citations"
          value={metrics.totalActiveCitations.toString()}
          delta="Cited in demo queue"
          deltaType="up"
          icon={Sparkles}
          iconColor="text-ai"
        />
        <StatCard
          label="Policy Domains"
          value={metrics.totalCategories.toString()}
          delta="Damages, returns & transit"
          deltaType="neutral"
          icon={Layers}
          iconColor="text-info"
        />
        <StatCard
          label="Published & Current"
          value={metrics.publishedCount.toString()}
          delta={`${metrics.underReviewCount} under review`}
          deltaType="neutral"
          icon={ShieldCheck}
          iconColor="text-success"
        />
      </div>

      {/* Search & Filter Controls */}
      <div className="space-y-3 bg-card/60 p-4 rounded-xl border border-border/80">
        <div className="flex flex-col sm:flex-row gap-3">
          {/* Search Bar */}
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search policies by title, ID (e.g. KB-POL-03), tag, or rule text..."
              className="h-10 pl-9 pr-8"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => setSearchQuery('')}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground p-0.5"
                title="Clear search"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>

          {/* Status Filter Buttons */}
          <div className="flex items-center gap-1.5 shrink-0">
            {STATUS_FILTERS.map((filter) => (
              <button
                key={filter.value}
                type="button"
                onClick={() => setSelectedStatus(filter.value)}
                className={`rounded-lg border px-3 py-2 text-xs font-medium transition-all ${
                  selectedStatus === filter.value
                    ? 'border-primary bg-primary text-primary-foreground shadow-xs'
                    : 'border-border bg-card text-muted-foreground hover:bg-accent hover:text-foreground'
                }`}
              >
                {filter.label}
              </button>
            ))}
          </div>
        </div>

        {/* Category Pills Bar */}
        <div className="flex flex-wrap items-center gap-1.5 pt-1">
          {CATEGORY_FILTERS.map((cat) => (
            <button
              key={cat.value}
              type="button"
              onClick={() => setSelectedCategory(cat.value)}
              className={`rounded-full border px-3 py-1 text-xs font-medium transition-all ${
                selectedCategory === cat.value
                  ? 'border-primary bg-primary/10 text-primary font-semibold'
                  : 'border-border/80 bg-background/50 text-muted-foreground hover:bg-accent hover:text-foreground'
              }`}
            >
              {cat.label}
            </button>
          ))}
        </div>
      </div>

      {/* Two-Pane Knowledge Base Workspace */}
      <div className="rounded-xl border border-border/80 bg-card overflow-hidden shadow-xs">
        <div className="grid grid-cols-1 lg:grid-cols-12 min-h-[640px] h-[calc(100vh-380px)]">
          {/* Left Column: Document Queue */}
          <div
            className={`lg:col-span-5 xl:col-span-4 flex flex-col border-b lg:border-b-0 lg:border-r border-border/80 bg-muted/10 ${
              isMobileDetailVisible ? 'hidden lg:flex' : 'flex'
            }`}
          >
            {/* Queue Header */}
            <div className="flex items-center justify-between border-b px-4 py-3 bg-muted/20">
              <div className="flex items-center gap-2">
                <FileText className="h-4 w-4 text-muted-foreground" />
                <span className="text-xs font-semibold text-foreground">
                  Policy Articles
                </span>
                <Badge variant="secondary" className="text-[10px] h-5 px-1.5 font-mono">
                  {filteredDocuments.length}
                </Badge>
              </div>

              {(searchQuery || selectedCategory !== 'all' || selectedStatus !== 'all') && (
                <button
                  type="button"
                  onClick={handleClearFilters}
                  className="text-[11px] text-primary hover:underline font-medium"
                >
                  Reset filters
                </button>
              )}
            </div>

            {/* Scrollable Document Cards */}
            <ScrollArea className="flex-1 p-3">
              {filteredDocuments.length > 0 ? (
                <div className="flex flex-col gap-2.5">
                  {filteredDocuments.map((doc) => (
                    <KnowledgeArticleCard
                      key={doc.id}
                      document={doc}
                      isSelected={selectedDocument?.id === doc.id}
                      citationCount={citationCounts[doc.id] || 0}
                      onSelect={handleSelectDocument}
                    />
                  ))}
                </div>
              ) : (
                <div className="py-16 text-center px-4 space-y-3">
                  <BookOpen className="mx-auto h-8 w-8 text-muted-foreground/60" />
                  <p className="text-sm font-medium text-foreground">
                    No matching policy documents
                  </p>
                  <p className="text-xs text-muted-foreground max-w-xs mx-auto">
                    Try searching with different terms or reset your active filters.
                  </p>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handleClearFilters}
                    className="h-8 text-xs mt-2"
                  >
                    Clear All Filters
                  </Button>
                </div>
              )}
            </ScrollArea>
          </div>

          {/* Right Column: Article Detail Reader */}
          <div
            className={`lg:col-span-7 xl:col-span-8 flex flex-col bg-background ${
              isMobileDetailVisible ? 'flex' : 'hidden lg:flex'
            }`}
          >
            {selectedDocument ? (
              <KnowledgeArticleDetail
                key={selectedDocument.id}
                document={selectedDocument}
                onBackToList={handleBackToList}
              />
            ) : (
              <div className="flex-1 flex flex-col items-center justify-center p-8 text-center text-muted-foreground space-y-3">
                <BookOpen className="h-10 w-10 text-muted-foreground/40" />
                <h3 className="text-sm font-semibold text-foreground">
                  No Policy Document Selected
                </h3>
                <p className="text-xs max-w-sm">
                  Select a document from the left-hand directory to inspect its clauses,
                  authoring details, and active ticket citations.
                </p>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
