import assert from "node:assert/strict";
import { test } from "node:test";

import {
  buildPriorityDistribution,
  buildStatusDistribution,
  evaluateTicketSla,
  formatDashboardApiError,
  formatSlaLabel,
  isActionableAttentionTicket,
} from "./dashboard-helpers";

test("evaluateTicketSla classifies missing, breached, at-risk, and ok deadlines", () => {
  const now = new Date("2026-12-28T12:00:00Z");
  assert.equal(evaluateTicketSla(null, now), "none");
  assert.equal(evaluateTicketSla(undefined, now), "none");
  assert.equal(evaluateTicketSla("invalid", now), "none");
  assert.equal(evaluateTicketSla("2026-12-28T11:59:00Z", now), "breached");
  assert.equal(evaluateTicketSla("2026-12-28T13:30:00Z", now), "at_risk");
  assert.equal(evaluateTicketSla("2026-12-28T18:00:00Z", now), "ok");
  assert.equal(formatSlaLabel(null, now), "No SLA");
  assert.equal(formatSlaLabel("2026-12-28T11:59:00Z", now), "SLA breached");
});

test("buildPriorityDistribution and buildStatusDistribution map counts", () => {
  assert.deepEqual(
    buildPriorityDistribution({ urgent: 1, high: 2, normal: 3, low: 4 }),
    [
      { name: "Urgent", count: 1 },
      { name: "High", count: 2 },
      { name: "Normal", count: 3 },
      { name: "Low", count: 4 },
    ]
  );
  assert.deepEqual(
    buildStatusDistribution({ open: 5, pending: 2, resolved: 1, closed: 0 }),
    [
      { name: "Open", count: 5 },
      { name: "Pending", count: 2 },
      { name: "Resolved", count: 1 },
      { name: "Closed", count: 0 },
    ]
  );
});

test("formatDashboardApiError maps 401, 403, and network errors safely", () => {
  assert.ok(formatDashboardApiError({ status: 401 }).includes("sign in"));
  assert.ok(formatDashboardApiError({ status: 403 }).includes("permission"));
  assert.ok(formatDashboardApiError({ status: 0 }).includes("Network error"));
  assert.ok(formatDashboardApiError(new Error("boom")).includes("Network error"));
});

test("isActionableAttentionTicket includes only open/pending actionable tickets", () => {
  const now = new Date("2026-12-28T12:00:00Z");
  // 1. Open ticket with breached SLA -> included
  assert.equal(
    isActionableAttentionTicket(
      { status: "open", priority: "normal", sla_deadline: "2026-12-28T11:00:00Z" },
      now
    ),
    true
  );
  // 2. Pending ticket with at-risk SLA -> included
  assert.equal(
    isActionableAttentionTicket(
      { status: "pending", priority: "normal", sla_deadline: "2026-12-28T13:00:00Z" },
      now
    ),
    true
  );
  // 3. Open urgent ticket -> included
  assert.equal(
    isActionableAttentionTicket(
      { status: "open", priority: "urgent", sla_deadline: "2026-12-28T18:00:00Z" },
      now
    ),
    true
  );
  // 4. Resolved ticket with breached SLA -> excluded
  assert.equal(
    isActionableAttentionTicket(
      { status: "resolved", priority: "normal", sla_deadline: "2026-12-28T11:00:00Z" },
      now
    ),
    false
  );
  // 5. Closed ticket with urgent priority -> excluded
  assert.equal(
    isActionableAttentionTicket(
      { status: "closed", priority: "urgent", sla_deadline: "2026-12-28T11:00:00Z" },
      now
    ),
    false
  );
  // 6. Normal open ticket with healthy SLA -> excluded
  assert.equal(
    isActionableAttentionTicket(
      { status: "open", priority: "normal", sla_deadline: "2026-12-28T18:00:00Z" },
      now
    ),
    false
  );
});
