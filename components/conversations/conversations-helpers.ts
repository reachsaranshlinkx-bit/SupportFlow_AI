import type {
  CommunicationChannel,
  MessageAuthorType,
  MessageVisibility,
  TicketResponse,
} from "@/lib/types/tickets";

export function canPostTicketMessage(
  role: string | null | undefined
): boolean {
  return role === "owner" || role === "admin" || role === "agent";
}

export function formatChannelLabel(channel: CommunicationChannel): string {
  switch (channel) {
    case "email":
      return "Email";
    case "chat":
      return "Chat";
    case "web":
      return "Web";
    case "phone":
      return "Phone";
    default:
      return channel;
  }
}

export function getTicketCustomerDisplay(ticket: TicketResponse): {
  name: string;
  email: string | null;
} {
  const name =
    ticket.customer?.full_name?.trim() ||
    ticket.customer?.email?.trim() ||
    "Unknown customer";
  const email = ticket.customer?.email?.trim() || null;
  return { name, email };
}

export function normalizeSearchQuery(raw: string): string | undefined {
  const trimmed = raw.trim();
  return trimmed.length > 0 ? trimmed : undefined;
}

export const MAX_MESSAGE_CONTENT_LENGTH = 20_000;

export type MessageValidationResult =
  | { valid: true; content: string }
  | { valid: false; error: string };

export function validateMessageContent(raw: string): MessageValidationResult {
  const trimmed = raw.trim();
  if (trimmed.length === 0) {
    return { valid: false, error: "Message content cannot be empty." };
  }
  if (trimmed.length > MAX_MESSAGE_CONTENT_LENGTH) {
    return {
      valid: false,
      error: `Message content must be ${MAX_MESSAGE_CONTENT_LENGTH.toLocaleString()} characters or fewer.`,
    };
  }
  return { valid: true, content: trimmed };
}

export function formatMessageAuthorLabel(
  authorType: MessageAuthorType,
  visibility: MessageVisibility
): string {
  const base =
    authorType === "customer"
      ? "Customer"
      : authorType === "agent"
        ? "Agent"
        : "System";
  return visibility === "internal" ? `${base} · Internal note` : base;
}

export function formatConversationsApiError(err: unknown): string {
  if (
    typeof err === "object" &&
    err !== null &&
    "status" in err &&
    typeof (err as { status?: unknown }).status === "number"
  ) {
    const status = (err as { status: number }).status;
    if (status === 0) {
      return "Network error while contacting conversations. Please try again.";
    }
    switch (status) {
      case 401:
        return "Your session has expired. Please sign in again.";
      case 403:
        return "You do not have permission to perform this action.";
      case 404:
        return "The selected conversation could not be found.";
      case 422:
        return "Invalid message or search parameters.";
      default:
        return "Unable to load or send messages right now. Please try again.";
    }
  }
  return "Network error while contacting conversations. Please try again.";
}
