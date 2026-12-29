export type SlaState = "breached" | "at_risk" | "ok" | "none";

export interface DistributionPoint {
  name: string;
  count: number;
}

export function evaluateTicketSla(
  slaDeadline: string | null | undefined,
  now: Date = new Date()
): SlaState {
  if (!slaDeadline) return "none";
  const deadlineMs = Date.parse(slaDeadline);
  if (!Number.isFinite(deadlineMs)) return "none";
  const diffMs = deadlineMs - now.getTime();
  if (diffMs < 0) return "breached";
  if (diffMs <= 2 * 3_600_000) return "at_risk";
  return "ok";
}

export function formatSlaLabel(
  slaDeadline: string | null | undefined,
  now: Date = new Date()
): string {
  const state = evaluateTicketSla(slaDeadline, now);
  if (state === "none") return "No SLA";
  if (state === "breached") return "SLA breached";
  if (state === "at_risk") return "SLA at risk";
  return "On track";
}

export function buildPriorityDistribution(counts: {
  urgent: number;
  high: number;
  normal: number;
  low: number;
}): DistributionPoint[] {
  return [
    { name: "Urgent", count: counts.urgent },
    { name: "High", count: counts.high },
    { name: "Normal", count: counts.normal },
    { name: "Low", count: counts.low },
  ];
}

export function buildStatusDistribution(counts: {
  open: number;
  pending: number;
  resolved: number;
  closed: number;
}): DistributionPoint[] {
  return [
    { name: "Open", count: counts.open },
    { name: "Pending", count: counts.pending },
    { name: "Resolved", count: counts.resolved },
    { name: "Closed", count: counts.closed },
  ];
}

export function formatDashboardApiError(err: unknown): string {
  if (
    typeof err === "object" &&
    err !== null &&
    "status" in err &&
    typeof (err as { status?: unknown }).status === "number"
  ) {
    const status = (err as { status: number }).status;
    if (status === 0) {
      return "Network error while loading dashboard data. Please try again.";
    }
    switch (status) {
      case 401:
        return "Your session has expired. Please sign in again.";
      case 403:
        return "You do not have permission to view workspace dashboard data.";
      default:
        return "Unable to load dashboard data right now. Please try again.";
    }
  }
  return "Network error while loading dashboard data. Please try again.";
}

export function isActionableAttentionTicket(
  ticket: { status: string; priority: string; sla_deadline?: string | null },
  now: Date = new Date()
): boolean {
  if (ticket.status !== "open" && ticket.status !== "pending") {
    return false;
  }
  const sla = evaluateTicketSla(ticket.sla_deadline, now);
  return sla === "breached" || sla === "at_risk" || ticket.priority === "urgent";
}
