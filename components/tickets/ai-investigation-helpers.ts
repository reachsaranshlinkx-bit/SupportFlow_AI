import type { KnowledgeBase } from "@/lib/types/knowledge";
import { MAX_RAG_QUERY_LENGTH } from "@/components/chat/rag-chat-helpers";

const EMAIL_RE = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
const PHONE_RE =
  /(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)[\s.-]?\d{3}[\s.-]\d{4}|\b\d{3}[\s.-]\d{3}[\s.-]\d{4}|\b\d{5}[\s.-]\d{5})\b/g;

export function redactTicketPii(text: string): string {
  return text
    .replace(EMAIL_RE, "[redacted-email]")
    .replace(PHONE_RE, "[redacted-phone]");
}

export function buildTicketInvestigationQuery(ticket: {
  subject: string;
  category?: string | null;
  description?: string | null;
}): string {
  const parts: string[] = [];
  const subject = redactTicketPii(ticket.subject.trim());
  if (subject) {
    parts.push(`Subject: ${subject}`);
  }
  if (ticket.category && ticket.category.trim()) {
    parts.push(`Category: ${ticket.category.trim().replace(/_/g, " ")}`);
  }
  if (ticket.description && ticket.description.trim()) {
    parts.push(`Details: ${redactTicketPii(ticket.description.trim())}`);
  }
  const combined = parts.join("\n").trim();
  if (combined.length <= MAX_RAG_QUERY_LENGTH) {
    return combined;
  }
  return combined.slice(0, MAX_RAG_QUERY_LENGTH).trim();
}

export function selectInitialKnowledgeBaseId(
  kbs: readonly KnowledgeBase[]
): string | null {
  if (kbs.length === 0) return null;
  const defaultKb = kbs.find((kb) => kb.is_default);
  if (defaultKb) return defaultKb.id;
  if (kbs.length === 1) return kbs[0].id;
  return null;
}

export function formatInvestigationApiError(err: unknown): string {
  if (
    typeof err === "object" &&
    err !== null &&
    "status" in err &&
    typeof (err as { status?: unknown }).status === "number"
  ) {
    const status = (err as { status: number }).status;
    if (status === 0) {
      return "Network error while contacting the knowledge base. Please try again.";
    }
    switch (status) {
      case 401:
        return "Your session has expired. Please sign in again.";
      case 403:
        return "You do not have permission to query this knowledge base.";
      case 404:
        return "The selected knowledge base could not be found.";
      case 422:
        return "The ticket query could not be processed.";
      case 502:
      case 503:
        return "The AI assistant is temporarily unavailable. Please try again.";
      default:
        return "Unable to analyze this ticket right now. Please try again.";
    }
  }
  return "Network error while contacting the knowledge base. Please try again.";
}
