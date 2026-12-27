"use client";

import * as React from "react";
import { ChevronDown, ChevronRight, FileText } from "lucide-react";
import type { KnowledgeAskClaim, KnowledgeAskCitation } from "@/lib/types/knowledge";
import { resolveClaimCitations } from "@/components/chat/rag-chat-helpers";

interface RagCitationListProps {
  claims: readonly KnowledgeAskClaim[];
  citations: readonly KnowledgeAskCitation[];
  insufficientEvidence: boolean;
}

export function RagCitationList({
  claims,
  citations,
  insufficientEvidence,
}: RagCitationListProps) {
  const [expanded, setExpanded] = React.useState(false);

  if (insufficientEvidence) {
    return (
      <div className="mt-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
        Insufficient evidence in the selected knowledge base to answer this question.
      </div>
    );
  }

  return (
    <div className="mt-3 space-y-2.5">
      {claims.length > 0 && (
        <ul className="space-y-1.5">
          {claims.map((claim, idx) => {
            const resolved = resolveClaimCitations(claim, citations);
            return (
              <li key={idx} className="text-sm leading-relaxed text-foreground">
                <span>{claim.text}</span>
                {resolved.length > 0 && (
                  <span className="ml-1.5 inline-flex flex-wrap items-center gap-1 align-baseline">
                    {resolved.map((cit) => (
                      <span
                        key={cit.citation_id}
                        title={cit.document_title}
                        className="inline-flex items-center rounded bg-primary/15 px-1.5 py-0.5 text-[11px] font-medium text-primary"
                      >
                        {cit.citation_id}
                      </span>
                    ))}
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {citations.length > 0 && (
        <div className="pt-1">
          <button
            type="button"
            onClick={() => setExpanded((prev) => !prev)}
            aria-expanded={expanded}
            className="inline-flex items-center gap-1 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
          >
            {expanded ? (
              <ChevronDown className="h-3.5 w-3.5" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" />
            )}
            <span>
              Sources ({citations.length})
            </span>
          </button>

          {expanded && (
            <ul className="mt-2 space-y-2">
              {citations.map((cit) => (
                <li
                  key={cit.citation_id}
                  className="rounded-lg border border-border/60 bg-background/60 p-2.5 text-xs"
                >
                  <div className="flex flex-wrap items-center gap-1.5 font-medium text-foreground">
                    <span className="rounded bg-primary/15 px-1.5 py-0.5 text-[10px] font-semibold text-primary">
                      {cit.citation_id}
                    </span>
                    <FileText className="h-3.5 w-3.5 text-muted-foreground" />
                    <span>{cit.document_title}</span>
                    {cit.heading && (
                      <span className="text-muted-foreground">· {cit.heading}</span>
                    )}
                    {cit.section_number && (
                      <span className="text-muted-foreground">
                        (§{cit.section_number})
                      </span>
                    )}
                  </div>
                  {cit.excerpt && (
                    <p className="mt-1.5 whitespace-pre-wrap text-muted-foreground leading-relaxed">
                      {cit.excerpt}
                    </p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
