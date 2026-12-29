import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type { TicketMessage } from "@/lib/demo/types";
import { TicketMessageBubble } from "./ticket-message-bubble";

test("TicketMessageBubble renders attachment metadata with Coming Soon and no simulated modal", () => {
  const message: TicketMessage = {
    id: "msg-1",
    ticketId: "tkt-1",
    authorType: "customer",
    authorName: "Jane Doe",
    authorAvatar: "JD",
    visibility: "public",
    timestamp: "2026-12-29T12:00:00Z",
    content: "See attached photo.",
    attachments: [
      {
        id: "att-1",
        name: "collar-photo.png",
        mimeType: "image/png",
        sizeBytes: 2048,
      },
    ],
  };

  const html = renderToStaticMarkup(
    React.createElement(TicketMessageBubble, { message })
  );

  assert.ok(html.includes("collar-photo.png"));
  assert.ok(html.includes("2.0 KB"));
  assert.ok(html.includes("image/png"));
  assert.ok(html.includes("Preview — Coming Soon"));
  assert.equal(html.includes("Sample Attachment"), false);
  assert.equal(html.includes("Simulated Evidence Photo"), false);
  assert.equal(html.includes("Preview attachment"), false);
  assert.equal(html.includes("Download attachment"), false);
});

test("TicketMessageBubble handles missing attachment metadata gracefully", () => {
  const message: TicketMessage = {
    id: "msg-2",
    ticketId: "tkt-1",
    authorType: "customer",
    authorName: "Jane Doe",
    authorAvatar: "JD",
    visibility: "public",
    timestamp: "2026-12-29T12:00:00Z",
    content: "Attachment with missing metadata.",
    attachments: [
      {
        id: "att-2",
        name: "",
        mimeType: "",
        sizeBytes: 0,
      },
    ],
  };

  const html = renderToStaticMarkup(
    React.createElement(TicketMessageBubble, { message })
  );

  assert.ok(html.includes("Unnamed attachment"));
  assert.ok(html.includes("application/octet-stream"));
  assert.ok(html.includes("Preview — Coming Soon"));
});
