# SupportFlow AI — Phase 4 M7: Core Frontend MVP Planning

**Document Version:** 1.0.0  
**Status:** Planning baseline ready for review  
**Branch:** `feature/phase-4-custom-frontend` (Commit `1b484e5`)  
**Domain Scope:** E-commerce customer-support operations with embedded AI investigation & resolution workflows  
**Preceding Reference:** `docs/frontend/phase-4-m5-frontend-architecture.md`

---

## 1. Current Frontend Baseline

### 1.1 Existing Assets and Completed Foundations
Following the completion of Milestones 1 through 6, the project is structured with a modern, customized frontend foundation:
- **Core Technology Stack:** Next.js 16.4.6 (App Router, Turbopack), React 19.3.1, TypeScript 5.2.2, Tailwind CSS 3.3.3, Lucide React 0.446.0, Recharts 3.11.0.
- **Application Shell (`components/layout/`):**
  - `sidebar.tsx`: Grouped navigation (`Operations`, `Intelligence & Platform`, `Workspace`), collapsible mode (68px / 256px) with Radix UI `Tooltip` components, notification badges, active state indicators.
  - `topbar.tsx`: Dynamic section/title breadcrumb context, active workspace selector dropdown with `DEMO` tagging (`Acme Commerce (Global)`), keyboard-accessible search trigger (`⌘K` / `Ctrl+K`), simulated operational notifications panel, theme switcher (Light / Dark / System via `useSyncExternalStore`), and non-authenticated sign-in preview link.
  - `app-shell.tsx`: Full-height layout with thin scrollbar utilities, sticky blurred headers, and responsive margins.
  - `page-header.tsx`, `stat-card.tsx`, `status-pill.tsx`: Modular layout helpers with semantic status tones (`success`, `warning`, `destructive`, `info`, `neutral`, `ai`).
- **Design System Tokens (`app/globals.css`, `tailwind.config.ts`):**
  - Electric Indigo primary (`hsl(228 89% 60%)`), AI Violet accent (`hsl(262 83% 58%)`), crisp neutral canvas (`hsl(210 20% 98%)` light / `hsl(222 47% 7%)` dark), elevated card surfaces, and accessible contrast ratios.
- **Shared UI Primitives (`components/ui/`):**
  - 47 Radix UI-based primitives (Button, Card, Badge, Input, Textarea, Table, Dialog, DropdownMenu, Sheet, Avatar, Skeleton, EmptyState, ScrollArea, Tabs, etc.).

### 1.2 Identified Gaps in Current Frontend
While the infrastructure and layout shell are complete, the product screens currently exhibit key architectural limitations:
1. **Generic SaaS Mock Data:** The current `lib/mock-data.ts` presents generic software-developer tickets (e.g., "Cannot integrate webhook with Zapier", "Billing discrepancy on invoice", "2FA login failure"). It lacks e-commerce domain entities (orders, shipments, tracking IDs, items, return windows, refund eligibility).
2. **Missing Detail View:** Navigating to `/tickets` displays only a flat table. There is no route or split-pane view for viewing a single ticket in depth (`/tickets/[ticketId]`).
3. **Fragmented Conversation Workflow:** `/conversations` exists as a disconnected 2-panel chat interface without customer context, order facts, or AI insights.
4. **No Three-Panel Investigation Workspace:** The central product workflow defined in Section 5 of the M5 architecture—integrating the Ticket Queue, Customer Conversation Timeline, and AI Investigation Panel—is not yet implemented.
5. **Disconnected Approval Flow:** The Approval Center (`/approvals`) currently displays an informational placeholder created during M6 rather than an operational queue of pending high-impact actions.

---

## 2. Target Product Experience (M7 Vision)

SupportFlow AI is an e-commerce customer-support operations platform. During support triage shifts, support agents handle complex customer scenarios requiring rapid context synthesis:
- Damaged items and quality defects on arrival.
- Courier transit delays, lost packages, and tracking discrepancies.
- Return authorization and prepaid return label requests.
- Refund requests, partial refunds, and store credit calculations.
- Product exchange and replacement orders.
- Order cancellations for orders in pre-shipment states.

### 2.1 The Support Operator Journey
1. **Inbox & Triage:** The operator lands on the Dashboard or Ticket Inbox, reviewing incoming volume filtered by urgency, SLA risk, and status.
2. **Workspace Selection:** Selecting a ticket immediately opens the **Three-Panel Ticket Resolution Workspace**.
3. **Queue Navigation (Left Panel):** Allows quick switching between tickets with live status indicators, channel badges, and customer names.
4. **Conversation Investigation (Center Panel):** The operator reads the customer's chronological message timeline, inspects inbound photos/attachments, and composes customer replies or internal team notes.
5. **AI Evidence & Action Verification (Right Panel):** The operator examines:
   - Intent classification and customer sentiment.
   - Verified customer profile and order history (items purchased, delivery date, return eligibility window).
   - Knowledge base citations with exact policy excerpts (e.g., "Damaged Item Replacement Policy §3.2").
   - Tool execution audit trail (read-only order lookup, carrier tracking check, refund eligibility rule calculation).
   - Grounded draft response generated from retrieved policy evidence.
   - Proposed sensitive action (e.g., $89.00 refund) with human-in-the-loop approval gating.
6. **Resolution & Approval:** The operator reviews the proposed action. If policy thresholds require supervisor sign-off, the action is routed to the **Approval Center**; if within operator limits, the operator accepts or edits the drafted reply and updates the ticket.

---

## 3. Route-by-Route Implementation Plan

| Route | Purpose in M7 | Implementation Strategy | Components Involved |
|---|---|---|---|
| `/dashboard` | Operations & AI Triage Overview | Overhaul metrics and charts to represent e-commerce customer operations (orders, returns, refunds, SLA breaches) using synthetic data. | `DashboardOverview`, `StatCard`, `TicketVolumeChart`, `CategoryDistribution`, `RecentTriageFeed` |
| `/tickets` | Filterable, Searchable Ticket Inbox | Upgrade inbox with rich filtering (Channel, Priority, Status, Issue Category, SLA State) and saved view presets. | `TicketInboxTable`, `TicketFilterBar`, `TicketBatchActions`, `TicketStatusPill` |
| `/tickets/[ticketId]` | Three-Panel Resolution Workspace | Build the core resolution workspace: Left panel (Queue), Center panel (Conversation & Composer), Right panel (AI Investigation). | `TicketResolutionWorkspace`, `TicketQueuePanel`, `ConversationTimelinePanel`, `AiInvestigationPanel` |
| `/approvals` | Human-in-the-Loop Review Center | Implement interactive queue of pending sensitive actions (refunds, replacements, cancellations) with policy rationale and decision actions. | `ApprovalQueue`, `ApprovalCard`, `PolicyEvidenceBadge`, `ApprovalDecisionModal` |
| `/conversations` | Synchronized Channel Inbox | Synchronize with e-commerce ticket data or provide full-screen customer message thread view. | `ConversationThreadView`, `ChannelBadge` |
| `/knowledge-base` | Policy & Knowledge Library | Align articles with e-commerce policies (Return Windows, Damaged Goods, Lost in Transit, International Customs). | `PolicyArticleGrid`, `PolicyViewerModal`, `CategoryFilter` |
| `/chat` (AI Copilot) | Operator Assistant | Context-aware AI Copilot grounded in the active ticket and store policies with prompt starters. | `CopilotChatPanel`, `SuggestedPromptList`, `CitationBadge` |
| `/workflow-logs` | Agent Execution Traces | Display structured agent execution runs (triage, policy lookup, eligibility check, tool calls, redactions). | `WorkflowRunTimeline`, `ToolCallTraceCard`, `ExecutionDurationBadge` |
| `/analytics` | Operational & Quality Metrics | Show resolution time, first contact resolution (FCR), return rate, AI draft acceptance rate, and grounding scores. | `AnalyticsDashboard`, `MetricComparisonCard`, `SlaPerformanceGauge` |

---

## 4. Three-Panel Ticket Resolution Workspace Architecture

The Ticket Resolution Workspace is the operational core of SupportFlow AI. It must be resilient, performant, responsive, and clear.

```
+---------------------------------------------------------------------------------------------------------+
| Topbar: Acme Commerce (Global) [DEMO] | Operations / Tickets / TKT-1042 | Demo Environment              |
+---------------------------------------------------------------------------------------------------------+
|                                    TICKET RESOLUTION WORKSPACE                                          |
+----------------------------------+------------------------------------+---------------------------------+
| LEFT PANEL (Queue)               | CENTER PANEL (Conversation)        | RIGHT PANEL (AI Investigation)  |
| Width: 320px (Collapsible)       | Width: Flexible (Min 480px)        | Width: 380px (Collapsible)      |
|                                  |                                    |                                 |
| [Search tickets...       ]       | Ticket Header: #TKT-1042           | 1. Intent & Sentiment           |
| Filters: All | Urgent | Returns  | Subject: Damaged Cashmere Sweater  |    - Category: Return/Damaged   |
|                                  | Customer: Emily Watson             |    - Confidence: 96%            |
| +------------------------------+ | Channel: Email | SLA: 24m remaining|    - Sentiment: Frustrated      |
| | Emily Watson           2m ago| +----------------------------------+ +---------------------------------+
| | TKT-1042 · Damaged Sweater   | | Customer Message (10:14 AM):     | 2. Customer & Order Context     |
| | [High] [Return] [Open]       | | "My sweater arrived with a torn  |    - Customer: Emily Watson     |
| +------------------------------+ |  seam along the collar..."       |    - Order: #ORD-89211 ($148.00)|
| | Marcus Vance          14m ago| | [Attached Photo: seam_tear.jpg]  |    - Delivered: Yesterday       |
| | TKT-1041 · Lost Courier Box  | +----------------------------------+    - Return Window: Valid (28d)   |
| | [Urgent] [Shipping] [Pending]| | Internal Note (10:20 AM):        | +---------------------------------+
| +------------------------------+ | "Order verified; item delivered  | 3. Policy Evidence Citations    |
| | Sophia Chen           42m ago| |  yesterday via FedEx."           |    - Return Policy §3.2 (98%)   |
| | TKT-1040 · Exchange Request  | +----------------------------------+    - Damaged Item Clause (94%)   |
| | [Medium] [Exchange] [Resolved| | Reply Composer:                  | +---------------------------------+
| +------------------------------+ | [Public Reply] [Internal Note]   | 4. Tool Execution Trace         |
|                                  | [Insert AI Draft          ]      |    - order_lookup (210ms)       |
|                                  | "Dear Emily, I apologize for the |    - carrier_tracking (180ms)   |
|                                  |  damage to your sweater..."      |    - refund_eligibility (45ms)  |
|                                  |                                  | +---------------------------------+
|                                  | [Discard]          [Send Reply]  | 5. Proposed Action & Approval   |
|                                  |                                  |    - Action: Replacement & Label|
|                                  |                                  |    - Gate: Human Approval Req.  |
|                                  |                                  |    - Status: Pending Review     |
+----------------------------------+------------------------------------+---------------------------------+
```

### 4.1 Left Panel — Ticket Queue Component (`components/tickets/ticket-queue-panel.tsx`)
- **Search & Quick Filters:** Search by ticket ID, customer name, order number, or keywords. Quick filters: All, Mine, Unassigned, Pending Approval, Urgent, Returns.
- **Queue Item Cards (`components/tickets/ticket-queue-item.tsx`):** Compact rows showing customer avatar, display ID (`#TKT-1042`), relative time (`2m ago`), subject line, priority pill (`High`), status badge (`Open`), and channel icon (Email, Chat, Web).
- **Selection State:** Active item highlighted with `bg-primary/10`, left border accent, and aria-selected state.

### 4.2 Center Panel — Conversation Timeline & Composer (`components/tickets/conversation-timeline-panel.tsx`)
- **Ticket Header:** Display ID, customer name, order link, assignee selector, priority badge, status selector, SLA countdown timer with breach warning.
- **Message Feed (`components/tickets/ticket-message-bubble.tsx`):**
  - Customer messages: Left-aligned, light surface, timestamp, channel indicator, attached images (e.g., photo of damaged product).
  - Support agent replies: Right-aligned, primary-tinted surface, agent avatar, delivery status.
  - Internal team notes: Distinct amber-bordered banner with padlock icon, clearly distinguishing private notes from customer-visible correspondence.
- **Reply Composer (`components/tickets/ticket-reply-composer.tsx`):**
  - Tabbed mode: `Public Customer Reply` vs. `Private Internal Note`.
  - Action bar: "Use AI Suggested Draft" button, template shortcuts, attachment upload preview.
  - Send button with keyboard accelerator (`Ctrl+Enter` / `Cmd+Enter`) and confirmation toast.

### 4.3 Right Panel — AI Investigation & Resolution (`components/tickets/ai-investigation-panel.tsx`)
Organized into 5 inspectable accordions/cards:
1. **Classification Card:** Detected Intent (e.g., `Damaged Goods / Replacement`), Urgency level (`Urgent`), Sentiment score (`Frustrated`), Model confidence (`96%`).
2. **Customer & Commerce Context Card:**
   - Customer profile: Total orders, lifetime spend, customer since date, churn risk tag.
   - Order summary: Order ID (`#ORD-89211`), purchase date, delivery date, carrier tracking status (`Delivered`), items in order with SKUs and thumbnails.
   - Policy eligibility evaluation: Return window status (28 days remaining), item condition eligibility (Eligible for exchange/refund).
3. **Knowledge Base Citations Card:**
   - Retrieved article titles, versions, and direct excerpt passages with confidence match percentages.
   - Click-to-inspect modal displaying full policy context.
4. **Tool Activity Traces Card:**
   - Step-by-step tool invocation cards: `store_order_lookup`, `carrier_tracking_verify`, `refund_policy_rules`.
   - Tool execution status (`Success`), latency (`180ms`), and safe redacted parameter inputs/outputs.
5. **Proposed Resolution & Approval Gate Card:**
   - Recommended action: Replacement order creation or refund amount.
   - Eligibility rule evaluation: "Order delivered within 48h with verified damage photo. Eligible for no-return replacement."
   - Approval gate indicator: "Requires Supervisor Review (Threshold > $100.00)".
   - Action buttons: "Submit for Approval", "Override & Approve" (role-dependent), or "Apply AI Draft to Composer".

---

## 5. Synthetic E-Commerce Data Model

All synthetic data must be explicitly modeled, strongly typed in TypeScript, isolated in a dedicated demo directory (`lib/demo/`), and clearly designated as synthetic fixtures.

### 5.1 Proposed TypeScript Schema (`lib/demo/types.ts`)

```typescript
export type TicketStatus = 'open' | 'pending' | 'resolved' | 'closed';
export type TicketPriority = 'low' | 'normal' | 'high' | 'urgent';
export type TicketCategory = 'damaged_item' | 'delivery_delay' | 'return_refund' | 'order_cancellation' | 'product_inquiry' | 'billing_issue';
export type CommunicationChannel = 'email' | 'chat' | 'web' | 'phone';

export interface CustomerOrderSummary {
  orderId: string;
  orderNumber: string;
  orderDate: string;
  deliveredDate?: string;
  currency: string;
  totalMinor: number; // Stored in cents (e.g. 14800 = $148.00)
  status: 'processing' | 'shipped' | 'delivered' | 'returned' | 'cancelled';
  trackingNumber: string;
  carrier: 'FedEx' | 'UPS' | 'USPS' | 'DHL';
  items: Array<{
    sku: string;
    title: string;
    quantity: number;
    unitPriceMinor: number;
    imageUrl?: string;
    returnEligible: boolean;
  }>;
}

export interface CustomerProfile {
  id: string;
  name: string;
  email: string;
  avatar: string;
  tier: 'Standard' | 'VIP' | 'Wholesale';
  lifetimeOrders: number;
  lifetimeSpendMinor: number;
  memberSince: string;
}

export interface TicketMessage {
  id: string;
  ticketId: string;
  authorType: 'customer' | 'agent' | 'system';
  authorName: string;
  authorAvatar?: string;
  visibility: 'public' | 'internal';
  content: string;
  timestamp: string;
  attachments?: Array<{
    id: string;
    name: string;
    sizeBytes: number;
    mimeType: string;
    previewUrl?: string;
  }>;
}

export interface PolicyCitation {
  articleId: string;
  articleTitle: string;
  section: string;
  version: string;
  relevanceScore: number; // 0.0 - 1.0
  excerpt: string;
  citationUrl: string;
}

export interface ToolExecutionRecord {
  id: string;
  toolName: string;
  status: 'success' | 'failed' | 'cached';
  durationMs: number;
  invokedAt: string;
  inputSummary: string;
  outputSummary: string;
}

export interface ProposedAction {
  id: string;
  ticketId: string;
  type: 'refund' | 'replacement' | 'cancel_order' | 'return_label';
  amountMinor?: number;
  currency?: string;
  status: 'draft' | 'pending_approval' | 'approved' | 'rejected' | 'executed';
  rationale: string;
  requiresSupervisorApproval: boolean;
  eligibilityCheck: {
    passed: boolean;
    ruleName: string;
    details: string;
  };
}

export interface AiInvestigationSummary {
  intent: TicketCategory;
  confidenceScore: number; // 0.0 - 1.0
  urgency: 'low' | 'medium' | 'high' | 'urgent';
  sentiment: 'positive' | 'neutral' | 'frustrated' | 'angry';
  suggestedDraftReply: string;
  citations: PolicyCitation[];
  toolTraces: ToolExecutionRecord[];
  proposedAction: ProposedAction;
}

export interface SupportTicketDetail {
  id: string;
  displayId: string; // e.g. "TKT-1042"
  subject: string;
  status: TicketStatus;
  priority: TicketPriority;
  category: TicketCategory;
  channel: CommunicationChannel;
  customer: CustomerProfile;
  order?: CustomerOrderSummary;
  assignedAgent?: string;
  createdAt: string;
  updatedAt: string;
  slaDeadline: string;
  slaRemainingMinutes: number;
  messages: TicketMessage[];
  aiInvestigation: AiInvestigationSummary;
}
```

### 5.2 Synthetic Scenario Catalog (`lib/demo/ecommerce-fixtures.ts`)
To demonstrate rich investigation depth across diverse e-commerce edge cases, M7 will define 6 realistic scenarios:
1. **Scenario 1 (Damaged Item - #TKT-1042):** Emily Watson received a cashmere sweater with a torn collar seam. Order #ORD-89211. Damage photo attached. AI suggests an immediate no-charge replacement and drafting a heartfelt apology. Action requires supervisor review because order total is $148.00.
2. **Scenario 2 (Transit Delay - #TKT-1041):** Marcus Vance's espresso machine has been stalled in transit for 5 days past estimated delivery. Order #ORD-89104 ($249.00). AI queries carrier tracking tool, identifies carrier hub delay, and drafts an reassurance message with revised tracking ETA.
3. **Scenario 3 (Wrong Size Return - #TKT-1040):** Sophia Chen purchased trail boots in size 8, needs size 8.5. Order #ORD-88942 ($135.00). Return window has 18 days remaining. AI drafts prepaid return label instructions and proposes an exchange shipment upon return carrier scan.
4. **Scenario 4 (Duplicate Charge - #TKT-1039):** David Miller experienced a checkout timeout and was charged twice on invoice for one order of organic coffee beans ($42.00). AI confirms two charges on single checkout session and proposes an immediate $42.00 refund with automatic eligibility approval.
5. **Scenario 5 (Cancellation Request - #TKT-1038):** Elena Rostova requested cancellation 30 minutes after ordering before warehouse fulfillment. AI checks warehouse status (status: `unfulfilled`), verifies eligibility, and proposes pre-dispatch order cancellation.
6. **Scenario 6 (Warranty Claim - #TKT-1037):** James Wilson's wireless headphones stopped charging after 4 months. Order #ORD-86102. AI references 1-Year Limited Hardware Warranty policy, verifies purchase date, and proposes warranty replacement RMA.

---

## 6. Interaction and State Management

### 6.1 State Boundaries
- **Route State (Next.js App Router):**
  - Selected ticket ID driven by URL parameter: `/tickets/[ticketId]` or `/tickets?selected=TKT-1042`.
  - Filter state driven by URL search params (`?status=open&priority=high&category=damaged_item`) to ensure bookmarkable, sharable views.
- **Client Workspace State (`useTicketWorkspaceStore` or React Context):**
  - Active ticket selection.
  - Active composer state (mode: `public` vs. `internal`, draft text, attached files).
  - Collapsed panel toggles (Queue panel collapsed, AI Investigation panel collapsed).
  - Draft dirty state tracking (warning before switching tickets if draft message is unsubmitted).
  - Approval queue decision state (local optimistic approval/rejection updates).

### 6.2 Interactive Workflows
1. **"Use AI Draft" Action:** Clicking the button in the AI Investigation panel populates the composer in the center panel with animated highlight, smoothly transitioning the operator to review/edit mode.
2. **Tabbed Composer Switching:** Switching between `Public Reply` and `Internal Note` updates composer background styling (neutral for public, warm amber for internal) to prevent accidental disclosure of private notes.
3. **Approval Submission:** Clicking "Submit for Approval" on the proposed action card updates the status pill to `Pending Supervisor Review` and reflects the item inside `/approvals`.
4. **Keyboard Shortcuts:**
   - `Ctrl/Cmd + Enter`: Submit active reply.
   - `J` / `K` or `ArrowDown` / `ArrowUp`: Navigate between tickets in queue.
   - `[` / `]`: Toggle Left (Queue) and Right (AI) panels.
   - `Esc`: Clear focus or close open modals.

---

## 7. Responsive Design & Panel Adaptability

The three-panel layout must gracefully adapt from ultra-wide 4K workstations down to tablet and mobile screens without horizontal clipping:

| Breakpoint | Viewport Width | Layout Mode | Left Panel (Queue) | Center Panel (Timeline) | Right Panel (AI Investigation) |
|---|---|---|---|---|---|
| **XL & 2XL** | `> 1440px` | Full Three-Panel | Fixed 320px width | Flexible auto-width | Fixed 380px width |
| **LG** | `1024px - 1439px` | Dual-Panel with Drawer | Fixed 280px width | Flexible auto-width | Collapsible drawer / tab toggle |
| **MD** | `768px - 1023px` | Focused Single-Panel | Hidden by default (Sheet toggle) | Full width | Collapsible slide-over drawer |
| **SM & Mobile** | `< 768px` | Segmented Tab View | Tab 1: Queue | Tab 2: Conversation | Tab 3: AI Investigation & Order |

---

## 8. Loading, Empty, Error, and Success States

Every screen and panel must provide deterministic states:
1. **Loading Skeletons:**
   - Ticket Queue Skeleton: 5 pulsing row cards with avatar and text blocks.
   - Conversation Timeline Skeleton: Alternating left/right speech bubbles.
   - AI Panel Skeleton: Structured card headers with placeholder shimmer blocks.
2. **Empty States (`components/ui/empty-state.tsx`):**
   - Inbox Empty: "No tickets matching current filters" with a "Clear Filters" action.
   - Queue Empty: "All caught up! Zero tickets waiting in this view."
   - Search Empty: "No tickets or orders found for '{query}'."
   - Approvals Empty: "Zero pending approvals waiting for supervisor review."
3. **Error Boundaries:**
   - Ticket Load Error: "Unable to load ticket details" with a "Retry" button.
   - Composer Error: Visual validation error banner if message content is empty or exceeds length limit.
4. **Success Feedback:**
   - Toast notification via Sonner on reply dispatch, note saved, or approval submission.

---

## 9. Accessibility (a11y) Requirements

- **WCAG 2.1 AA Compliance:** Minimum 4.5:1 text contrast for body text; 3:1 for large headings and icons.
- **Focus Management:** Visible, non-intrusive focus rings (`focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2`).
- **Screen Reader Support:**
  - Semantic HTML (`<main>`, `<section>`, `<nav>`, `<aside>`, `<article>`).
  - `aria-expanded` and `aria-controls` on collapsible panels.
  - `role="feed"` or `role="log"` on live conversation timelines with `aria-live="polite"`.
  - Accessible labels on icon-only buttons (`aria-label="Toggle ticket queue"`).
- **Reduced Motion:** Honor `prefers-reduced-motion` across shimmers, transitions, and collapsible drawers.

---

## 10. File-by-File Implementation Sequence

To ensure reviewable, non-breaking progress during Milestone 7, the work is sequenced into 5 logical phases:

### Phase 1: Synthetic Data Layer & Domain Models
- `lib/demo/types.ts`: TypeScript contracts for tickets, orders, customers, policies, tool traces, and actions.
- `lib/demo/ecommerce-fixtures.ts`: 6 rich, realistic e-commerce scenarios with customer profiles, orders, and AI investigation packets.
- `lib/demo/demo-helpers.ts`: Lookup, filtering, pagination, and synthetic update helpers.

### Phase 2: Three-Panel Ticket Resolution Workspace Components
- `components/tickets/ticket-queue-item.tsx`: Compact queue card with priority, status, and channel indicators.
- `components/tickets/ticket-queue-panel.tsx`: Left panel container with search, filter tabs, and scrollable list.
- `components/tickets/ticket-message-bubble.tsx`: Accessible message component distinguishing customer, agent, and internal notes.
- `components/tickets/ticket-reply-composer.tsx`: Dual-mode composer with "Use AI Draft", attachment bar, and keyboard shortcuts.
- `components/tickets/conversation-timeline-panel.tsx`: Center panel container with ticket header, SLA countdown, and message feed.
- `components/tickets/ai-investigation-panel.tsx`: Right panel container organizing Classification, Order Context, Citations, Tool Traces, and Proposed Actions.
- `components/tickets/ticket-resolution-workspace.tsx`: Unified three-panel layout orchestrating panel toggles and responsive modes.

### Phase 3: Route Integration & Ticket Details Page
- `app/(app)/tickets/[ticketId]/page.tsx`: Dynamic route hosting the Three-Panel Resolution Workspace for a selected ticket.
- `app/(app)/tickets/page.tsx`: Upgraded Ticket Inbox with filter bar, search, KPI summary, and one-click navigation to ticket details.

### Phase 4: Supporting E-Commerce Screen Upgrades
- `app/(app)/dashboard/page.tsx`: E-commerce metrics overhaul (Open tickets, FCR, returns, pending refunds, category volume).
- `app/(app)/approvals/page.tsx`: Interactive human-in-the-loop approval center for proposed refunds, replacements, and cancellations.
- `app/(app)/knowledge-base/page.tsx`: E-commerce policy library (Returns, Damaged Items, Transit Delays, Warranty).
- `app/(app)/workflow-logs/page.tsx`: Agent run timeline showing synthetic tool calls and policy lookups.

### Phase 5: Verification & End-to-End Validation
- Full test pass: `npm.cmd run lint`, `npm.cmd run typecheck`, and `npm.cmd run build`.
- Manual walkthrough in light and dark modes across mobile, tablet, and desktop viewports.

---

## 11. Testing and Acceptance Criteria

### 11.1 Build & Code Quality Criteria
- `npm.cmd run lint` must pass with 0 errors.
- `npm.cmd run typecheck` must pass with 0 errors.
- `npm.cmd run build` must compile all routes and static pages successfully without warnings.
- Zero `any` casts in newly introduced TypeScript modules.
- No Bolt-related dependencies, packages, or remnants.

### 11.2 Functional Acceptance Scenarios
1. **Scenario 1 — Triage to Workspace:**
   - Support agent navigates to `/tickets`.
   - Filter by `Damaged Item` or `High Priority`.
   - Click ticket `#TKT-1042`.
   - URL updates to `/tickets/TKT-1042` and the Three-Panel Workspace opens.
2. **Scenario 2 — AI Draft & Reply Workflow:**
   - In `#TKT-1042`, agent reviews Emily Watson's damaged sweater report.
   - Agent inspects the AI investigation panel: intent `Damaged Item`, confidence `96%`, Return Policy §3.2 citation.
   - Agent clicks "Use AI Suggested Draft". Composer populates with the grounded draft reply.
   - Agent switches tab to `Internal Note`, types an internal note, and logs it. Note displays with amber private styling.
   - Agent switches back to `Public Reply` and clicks "Send Reply". Toast confirms dispatch, and message appends to timeline.
3. **Scenario 3 — Human-in-the-Loop Approval:**
   - Proposed replacement shipment card indicates "Requires Supervisor Review".
   - Agent clicks "Submit for Approval".
   - Item status updates to `Pending Approval`.
   - Agent navigates to `/approvals` and observes the submitted approval request with order facts and policy justification.
4. **Scenario 4 — Responsive Behavior:**
   - At desktop width (>1440px), all 3 panels are visible.
   - Toggle buttons collapse Left or Right panels smoothly.
   - On mobile screen (<768px), workspace transitions to accessible segmented view without overflowing viewport.
