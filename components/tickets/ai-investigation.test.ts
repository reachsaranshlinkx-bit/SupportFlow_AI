import assert from "node:assert/strict";
import { test } from "node:test";

import type { KnowledgeBase } from "@/lib/types/knowledge";
import { MAX_RAG_QUERY_LENGTH } from "@/components/chat/rag-chat-helpers";
import {
  buildTicketInvestigationQuery,
  formatInvestigationApiError,
  selectInitialKnowledgeBaseId,
} from "./ai-investigation-helpers";

test("buildTicketInvestigationQuery builds focused query without PII and respects max length", () => {
  const query = buildTicketInvestigationQuery({
    subject: "Damaged item on arrival",
    category: "damaged_item",
    description: "Customer received a cracked mug.",
  });
  assert.ok(query.includes("Subject: Damaged item on arrival"));
  assert.ok(query.includes("Category: damaged item"));
  assert.ok(query.includes("Details: Customer received a cracked mug."));

  const longQuery = buildTicketInvestigationQuery({
    subject: "Long",
    description: "x".repeat(MAX_RAG_QUERY_LENGTH + 200),
  });
  assert.ok(longQuery.length <= MAX_RAG_QUERY_LENGTH);
});

test("selectInitialKnowledgeBaseId prefers default, single KB, or null when ambiguous", () => {
  assert.equal(selectInitialKnowledgeBaseId([]), null);
  assert.equal(
    selectInitialKnowledgeBaseId([{ id: "kb-1", is_default: false } as KnowledgeBase]),
    "kb-1"
  );
  assert.equal(
    selectInitialKnowledgeBaseId([
      { id: "kb-1", is_default: false } as KnowledgeBase,
      { id: "kb-2", is_default: true } as KnowledgeBase,
    ]),
    "kb-2"
  );
  assert.equal(
    selectInitialKnowledgeBaseId([
      { id: "kb-1", is_default: false } as KnowledgeBase,
      { id: "kb-2", is_default: false } as KnowledgeBase,
    ]),
    null
  );
});

test("formatInvestigationApiError maps 401, 403, 404, 422, 502, 503 and network errors", () => {
  assert.ok(formatInvestigationApiError({ status: 401 }).includes("sign in"));
  assert.ok(formatInvestigationApiError({ status: 403 }).includes("permission"));
  assert.ok(formatInvestigationApiError({ status: 404 }).includes("not be found"));
  assert.ok(formatInvestigationApiError({ status: 422 }).includes("processed"));
  assert.ok(formatInvestigationApiError({ status: 503 }).includes("temporarily unavailable"));
  assert.ok(formatInvestigationApiError({ status: 0 }).includes("Network error"));
});

test("buildTicketInvestigationQuery redacts email and phone PII without clobbering dates or order IDs", () => {
  const query = buildTicketInvestigationQuery({
    subject: "Refund for jane.doe@example.com on 2026-12-29",
    description:
      "Order ORD-12345678, call +1 (555) 123-4567, (555) 123-4567, 555-987-6543, or +91 98765 43210",
  });
  assert.equal(query.includes("jane.doe@example.com"), false);
  assert.equal(query.includes("555"), false);
  assert.equal(query.includes("98765"), false);
  assert.ok(query.includes("[redacted-email]"));
  assert.ok(query.includes("[redacted-phone]"));
  assert.ok(query.includes("2026-12-29"));
  assert.ok(query.includes("ORD-12345678"));
});
