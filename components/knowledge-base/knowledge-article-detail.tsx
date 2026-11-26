'use client';

import * as React from 'react';
import Link from 'next/link';
import {
  FileText,
  Sparkles,
  Clock,
  User,
  ArrowLeft,
  ExternalLink,
  History,
  ThumbsUp,
  ThumbsDown,
  Copy,
  Check,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { ScrollArea } from '@/components/ui/scroll-area';
import { Separator } from '@/components/ui/separator';
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from '@/components/ui/accordion';
import { PolicyDocument, PolicyCitation } from '@/lib/demo/types';
import { getTicketsCitingPolicy } from '@/lib/demo/demo-helpers';

interface KnowledgeArticleDetailProps {
  document: PolicyDocument;
  onBackToList?: () => void;
  className?: string;
}

export function KnowledgeArticleDetail({
  document,
  onBackToList,
  className,
}: KnowledgeArticleDetailProps) {
  const [copiedId, setCopiedId] = React.useState(false);
  const [feedback, setFeedback] = React.useState<'helpful' | 'unhelpful' | null>(null);

  // Retrieve any demo tickets citing this policy
  const citingTickets = React.useMemo(
    () => getTicketsCitingPolicy(document.id),
    [document.id]
  );

  const handleCopyId = () => {
    navigator.clipboard?.writeText(document.id);
    setCopiedId(true);
    setTimeout(() => setCopiedId(false), 2000);
  };

  return (
    <div className={cn('flex flex-col h-full bg-background overflow-hidden', className)}>
      {/* Top Navigation & Status Bar */}
      <div className="flex items-center justify-between border-b px-4 py-3 bg-muted/20 shrink-0">
        <div className="flex items-center gap-2">
          {onBackToList && (
            <Button
              variant="ghost"
              size="sm"
              onClick={onBackToList}
              className="lg:hidden h-8 px-2 text-xs gap-1"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              <span>Back</span>
            </Button>
          )}

          <div className="flex items-center gap-2">
            <span className="font-mono text-xs font-bold text-primary">
              {document.id}
            </span>
            <span className="text-muted-foreground/50">•</span>
            <Badge variant="secondary" className="text-[10px] h-5 px-1.5 font-medium">
              {document.categoryLabel}
            </Badge>
            <Badge
              variant="outline"
              className={cn(
                'text-[10px] h-5 px-1.5 font-medium',
                document.status === 'published'
                  ? 'border-success/30 bg-success/10 text-success'
                  : 'border-warning/30 bg-warning/10 text-warning'
              )}
            >
              {document.status === 'published' ? 'Published' : 'Under Review'}
            </Badge>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={handleCopyId}
            className="h-7 text-[11px] gap-1 px-2 text-muted-foreground hover:text-foreground"
          >
            {copiedId ? (
              <>
                <Check className="h-3 w-3 text-success" />
                <span>Copied</span>
              </>
            ) : (
              <>
                <Copy className="h-3 w-3" />
                <span>Copy Ref</span>
              </>
            )}
          </Button>

          <Badge variant="outline" className="text-[10px] font-mono text-muted-foreground bg-muted/40">
            v{document.version}
          </Badge>
        </div>
      </div>

      {/* Main Content Area */}
      <ScrollArea className="flex-1 p-5 md:p-6">
        <div className="max-w-3xl mx-auto space-y-6 pb-12">
          {/* Article Header Card */}
          <div className="space-y-3">
            <h1 className="text-xl md:text-2xl font-bold tracking-tight text-foreground leading-snug">
              {document.title}
            </h1>

            <div className="flex flex-wrap items-center gap-y-1 gap-x-3 text-xs text-muted-foreground">
              <span className="flex items-center gap-1 font-medium text-foreground">
                <User className="h-3.5 w-3.5 text-muted-foreground" />
                {document.author}
              </span>
              <span>•</span>
              <span className="flex items-center gap-1">
                <Clock className="h-3.5 w-3.5 text-muted-foreground" />
                Effective: <strong className="text-foreground font-mono">{document.effectiveDate}</strong>
              </span>
              <span>•</span>
              <span>
                Last Updated: <span className="font-mono">{document.updatedDate}</span>
              </span>
            </div>

            <p className="text-sm text-foreground/80 leading-relaxed bg-muted/20 border border-border/60 rounded-lg p-3.5">
              {document.summary}
            </p>
          </div>

          {/* Demo Data Disclaimer Notice */}
          <div className="rounded-lg border border-border/80 bg-muted/30 p-3 text-xs text-muted-foreground space-y-1">
            <div className="flex items-center gap-1.5 font-semibold text-foreground text-[11px]">
              <FileText className="h-3.5 w-3.5 text-primary" />
              <span>Synthetic Policy Specification — Demo Mode</span>
            </div>
            <p className="text-[11px] leading-relaxed">
              This document is a synthetic reference specification designed to illustrate how AI investigations
              evaluate return windows, damage claims, transit delays, and supervisor approval thresholds.
              No live external vector database is connected.
            </p>
          </div>

          {/* Active Ticket Citations (If Cited by Demo Tickets) */}
          {citingTickets.length > 0 && (
            <div className="rounded-xl border border-ai/30 bg-ai/5 p-4 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <div className="flex h-6 w-6 items-center justify-center rounded-md bg-ai/20 text-ai">
                    <Sparkles className="h-3.5 w-3.5" />
                  </div>
                  <h2 className="text-xs font-bold uppercase tracking-wider text-ai">
                    Active Ticket Citations ({citingTickets.length})
                  </h2>
                </div>
                <Badge variant="outline" className="text-[10px] font-mono border-ai/30 text-ai bg-ai/10">
                  Grounded AI Evidence
                </Badge>
              </div>

              <p className="text-xs text-muted-foreground">
                The following active tickets in the SupportFlow AI queue cite this document as verified policy evidence for automated triage or supervisor authorization:
              </p>

              <div className="space-y-2.5 pt-1">
                {citingTickets.map((ticket) => {
                  const citation = ticket.aiInvestigation?.citations.find(
                    (c: PolicyCitation) => c.articleId.toLowerCase() === document.id.toLowerCase()
                  );

                  return (
                    <div
                      key={ticket.id}
                      className="rounded-lg border border-border bg-card p-3 space-y-2 text-xs transition-colors hover:border-primary/50"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <div className="flex items-center gap-1.5 font-mono text-[11px]">
                            <span className="font-bold text-foreground">{ticket.displayId}</span>
                            <span className="text-muted-foreground/50">•</span>
                            <span className="text-muted-foreground">{ticket.category}</span>
                            {ticket.order && (
                              <>
                                <span className="text-muted-foreground/50">•</span>
                                <span className="text-primary font-medium">{ticket.order.orderNumber}</span>
                              </>
                            )}
                          </div>
                          <p className="font-medium text-foreground mt-0.5">
                            {ticket.subject}
                          </p>
                        </div>

                        <Button asChild size="sm" variant="outline" className="h-7 text-xs gap-1 shrink-0">
                          <Link href={`/tickets/${ticket.id}`}>
                            <span>Open Ticket</span>
                            <ExternalLink className="h-3 w-3" />
                          </Link>
                        </Button>
                      </div>

                      {citation && (
                        <div className="rounded bg-muted/40 p-2 space-y-1 text-[11px] border-l-2 border-primary">
                          <div className="flex items-center justify-between text-[10px] text-muted-foreground font-mono">
                            <span>Cited: {citation.section}</span>
                            <span className="text-primary">{Math.round(citation.relevanceScore * 100)}% match</span>
                          </div>
                          <blockquote className="italic text-muted-foreground">
                            &ldquo;{citation.excerpt}&rdquo;
                          </blockquote>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* Quick Section Jump Pills */}
          <div className="space-y-2">
            <span className="text-xs font-semibold text-muted-foreground uppercase tracking-wider block">
              Sections ({document.sections.length})
            </span>
            <div className="flex flex-wrap gap-1.5">
              {document.sections.map((section, idx) => (
                <a
                  key={section.sectionNumber}
                  href={`#sec-${idx}`}
                  className="rounded-md border border-border/80 bg-muted/30 px-2.5 py-1 text-xs text-muted-foreground hover:bg-accent hover:text-foreground transition-colors font-medium"
                >
                  {section.sectionNumber}: {section.title.split(' ')[0]}...
                </a>
              ))}
            </div>
          </div>

          <Separator />

          {/* Policy Document Sections Reader */}
          <div className="space-y-5">
            {document.sections.map((section, idx) => (
              <div
                key={section.sectionNumber}
                id={`sec-${idx}`}
                className="scroll-mt-6 rounded-xl border border-border/80 bg-card p-4 space-y-2.5 shadow-xs"
              >
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-xs font-bold text-primary bg-primary/10 px-2 py-0.5 rounded">
                      {section.sectionNumber}
                    </span>
                    <h2 className="text-sm font-semibold text-foreground">
                      {section.title}
                    </h2>
                  </div>
                </div>

                <p className="text-xs md:text-sm text-foreground/90 leading-relaxed font-sans">
                  {section.content}
                </p>
              </div>
            ))}
          </div>

          <Separator />

          {/* Version History Accordion */}
          <div className="space-y-3">
            <Accordion type="single" collapsible className="rounded-xl border bg-card px-4">
              <AccordionItem value="history" className="border-b-0">
                <AccordionTrigger className="text-xs font-semibold py-3 hover:no-underline">
                  <div className="flex items-center gap-2">
                    <History className="h-4 w-4 text-muted-foreground" />
                    <span>Version History & Audit Log ({document.versionHistory.length} releases)</span>
                  </div>
                </AccordionTrigger>
                <AccordionContent className="space-y-3 pt-1 pb-3 text-xs">
                  {document.versionHistory.map((rev) => (
                    <div
                      key={rev.version}
                      className="rounded-lg border border-border/60 p-3 space-y-1.5 bg-muted/20"
                    >
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <Badge variant="outline" className="font-mono text-[10px]">
                            v{rev.version}
                          </Badge>
                          <span className="text-muted-foreground font-mono text-[10px]">
                            Effective: {rev.effectiveDate}
                          </span>
                        </div>
                        <span className="text-[10px] text-muted-foreground">
                          {rev.author}
                        </span>
                      </div>
                      <p className="text-xs text-foreground/85 leading-relaxed">
                        {rev.summary}
                      </p>
                    </div>
                  ))}
                </AccordionContent>
              </AccordionItem>
            </Accordion>
          </div>

          {/* Tags Section */}
          <div className="space-y-2 pt-2">
            <span className="text-xs font-semibold text-muted-foreground uppercase tracking-wider block">
              Document Tags
            </span>
            <div className="flex flex-wrap gap-1.5">
              {document.tags.map((tag) => (
                <span
                  key={tag}
                  className="rounded-full bg-muted border border-border/60 px-2.5 py-0.5 text-xs font-mono text-muted-foreground"
                >
                  #{tag}
                </span>
              ))}
            </div>
          </div>

          {/* Helpful Feedback Simulator */}
          <div className="rounded-xl border border-border/80 bg-muted/20 p-4 space-y-3 text-center">
            <p className="text-xs font-medium text-foreground">
              Was this policy document clear and actionable for claim resolution?
            </p>

            {feedback ? (
              <div className="flex items-center justify-center gap-2 text-xs font-medium text-success py-1">
                <Check className="h-4 w-4" />
                <span>Thank you! Your feedback was recorded for this demo session.</span>
              </div>
            ) : (
              <div className="flex items-center justify-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setFeedback('helpful')}
                  className="h-8 text-xs gap-1.5 hover:border-success hover:text-success"
                >
                  <ThumbsUp className="h-3.5 w-3.5" />
                  <span>Yes, Helpful</span>
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setFeedback('unhelpful')}
                  className="h-8 text-xs gap-1.5 hover:border-warning hover:text-warning"
                >
                  <ThumbsDown className="h-3.5 w-3.5" />
                  <span>Needs Clarity</span>
                </Button>
              </div>
            )}
          </div>
        </div>
      </ScrollArea>
    </div>
  );
}
