import assert from "node:assert/strict";
import { test } from "node:test";

import type { TicketResponse } from "@/lib/types/tickets";
import {
  MAX_MESSAGE_CONTENT_LENGTH,
  canPostTicketMessage,
  formatChannelLabel,
  formatConversationsApiError,
  formatMessageAuthorLabel,
  getTicketCustomerDisplay,
  normalizeSearchQuery,
  validateMessageContent,
} from "./conversations-helpers";

test("canPostTicketMessage allows owner, admin, agent and denies viewer", () => {
  assert.equal(canPostTicketMessage("owner"), true);
  assert.equal(canPostTicketMessage("admin"), true);
  assert.equal(canPostTicketMessage("agent"), true);
  assert.equal(canPostTicketMessage("viewer"), false);
  assert.equal(canPostTicketMessage(null), false);
});

test("getTicketCustomerDisplay handles present and missing customer info", () => {
  const withCustomer = {
    customer: { id: "c1", full_name: "Jane Doe", email: "jane@example.com" },
  } as TicketResponse;
  assert.deepEqual(getTicketCustomerDisplay(withCustomer), {
    name: "Jane Doe",
    email: "jane@example.com",
  });

  const withoutCustomer = { customer: null } as TicketResponse;
  assert.deepEqual(getTicketCustomerDisplay(withoutCustomer), {
    name: "Unknown customer",
    email: null,
  });
});

test("formatChannelLabel and formatMessageAuthorLabel format labels", () => {
  assert.equal(formatChannelLabel("email"), "Email");
  assert.equal(formatChannelLabel("chat"), "Chat");
  assert.equal(formatChannelLabel("web"), "Web");
  assert.equal(formatChannelLabel("phone"), "Phone");

  assert.equal(formatMessageAuthorLabel("customer", "public"), "Customer");
  assert.equal(
    formatMessageAuthorLabel("agent", "internal"),
    "Agent · Internal note"
  );
  assert.equal(formatMessageAuthorLabel("system", "public"), "System");
});

test("normalizeSearchQuery and validateMessageContent validate inputs", () => {
  assert.equal(normalizeSearchQuery("   "), undefined);
  assert.equal(normalizeSearchQuery("  refund  "), "refund");

  assert.equal(validateMessageContent("   ").valid, false);
  assert.deepEqual(validateMessageContent("  Hello!  "), {
    valid: true,
    content: "Hello!",
  });
  assert.equal(
    validateMessageContent("a".repeat(MAX_MESSAGE_CONTENT_LENGTH)).valid,
    true
  );
  assert.equal(
    validateMessageContent("a".repeat(MAX_MESSAGE_CONTENT_LENGTH + 1)).valid,
    false
  );
});

test("formatConversationsApiError maps 401, 403, 404, 422 and network errors", () => {
  assert.ok(formatConversationsApiError({ status: 401 }).includes("sign in"));
  assert.ok(formatConversationsApiError({ status: 403 }).includes("permission"));
  assert.ok(formatConversationsApiError({ status: 404 }).includes("not be found"));
  assert.ok(formatConversationsApiError({ status: 422 }).includes("Invalid"));
  assert.ok(formatConversationsApiError({ status: 0 }).includes("Network error"));
});
