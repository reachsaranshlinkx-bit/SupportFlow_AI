# SupportFlow AI — Phase 4 M5: Frontend Architecture

**Status:** Planning baseline, ready for review
**Branch:** `feature/phase-4-custom-frontend`
**Product direction:** E-commerce customer-support operations with an integrated AI resolution workflow

> This document separates capabilities verified in the repository inspection from proposed product capabilities. A frontend screen, mock-data type, permission constant, or dependency is not evidence that a production API or service already exists.

## 1. Executive summary

SupportFlow AI should be a customer-support operations platform used by support teams every day, with an AI resolution agent embedded into the ticket workflow. The most important experience is a ticket-resolution workspace where a human operator can inspect the customer conversation, order context, policy evidence, AI analysis, recommended response, proposed action, and approval status.

The current repository has a substantial Next.js frontend scaffold and a useful FastAPI foundation. The frontend includes dashboard, tickets, conversations, chat, knowledge-base, analytics, profile, settings, workflow-log, login and preview pages. Many displayed product records currently come from `lib/mock-data.ts` and are not proof of persisted backend data.

The inspected backend has authentication, health, workspace and invitation APIs; the `services` directory contains session-management code only. The inspected SQLAlchemy domain models are User, Workspace, WorkspaceMembership and RefreshToken. The scanned backend dependency file did not show LangGraph, LangChain, an LLM SDK, vector-store or embedding packages. No ticket, customer, order, conversation, document-ingestion, approval or agent-run domain service/model was identified in the inspected `backend/app` tree.

**Recommendation:** retain the current Next.js foundation and useful UI primitives, then reshape the product experience around an e-commerce ticket-resolution workflow. Initially use clearly labeled synthetic demo data. Build and integrate real support-domain APIs and AI capabilities in later backend milestones.

## 2. Product goals and non-goals

### Goals

- Give agents one place to triage, investigate and resolve customer-support tickets.
- Make AI work inspectable: classification, retrieved evidence, tool activity, errors, retries, latency and cost.
- Ground generated responses in approved knowledge documents and verified order/customer data.
- Enforce human approval for sensitive actions such as refunds and replacements.
- Support workspace isolation and role-aware access using the existing authentication and RBAC foundation.
- Provide operational analytics and workflow traces that demonstrate reliability, not just chatbot output.

### Initial scope

Use e-commerce support as the consistent demonstration scenario. Example issue categories include damaged product, delivery delay, return/refund request, missing item, duplicate payment and order cancellation. Use a simulated store/order integration and synthetic records for the portfolio MVP; do not connect real payment processing.

### Non-goals for the first frontend milestone

- Real payment/refund execution.
- A general-purpose workflow builder.
- Enterprise billing or subscription management.
- Full model-provider administration or evaluation-management UI before the core ticket workflow works.
- Treating static mock records or visual prototypes as production data.

## 3. Verified repository baseline

### Frontend baseline

- Next.js App Router, React, TypeScript and Tailwind CSS are present.
- Existing route pages include `/`, `/dashboard`, `/analytics`, `/chat`, `/conversations`, `/knowledge-base`, `/login`, `/preview`, `/profile`, `/settings`, `/tickets` and `/workflow-logs`.
- Existing layout components include the application shell, sidebar, topbar, page header, stat card and status pill.
- `lib/mock-data.ts` provides demo-oriented types/data for tickets, conversations, chat messages, knowledge articles, workflow logs and activity.
- Existing UI primitives can be reused selectively; they should not dictate the finished SupportFlow visual identity.

### Backend baseline verified from the user's repository inspection

| Area | Verified implementation | Frontend implication |
|---|---|---|
| Authentication | Registration, login, refresh, logout and current-user/profile flows in `auth.py`; auth schemas exist | Build auth screens and session bootstrap against the actual OpenAPI contract |
| Health | Health/readiness routes in `health.py` | Use for service status/diagnostics where appropriate |
| Workspaces | Workspace lifecycle and member/role operations in `workspaces.py` | Build workspace switcher and team/settings screens using real contracts |
| Sessions | `backend/app/services/session.py` | Reuse the established session lifecycle; do not invent a second token store |
| RBAC | Workspace roles Owner, Admin, Agent, Viewer and permission definitions | Hide/disable UI actions for usability, but always rely on backend authorization |
| Security/audit/rate limit | Security, audit and rate-limiting foundation exists from previous phases | Surface safe status/trace information; do not expose secrets or raw token data |

### Verified domain models and schemas

SQLAlchemy models inspected: `User`, `Workspace`, `WorkspaceMembership`, `RefreshToken`. Auth schemas include registration/login requests, browser/mobile/CLI token responses, user response/profile and workspace membership summaries. Workspace schemas include create/update, invitation, member role update and workspace/member responses.

The `permissions.py` file contains ticket permission names. Those constants alone do **not** establish that ticket endpoints, ticket tables or ticket services exist.

### Not found in the inspected backend tree

No implementation was identified for ticket persistence/API, customer/order domain services, conversation/message persistence/API, knowledge-document ingestion/chunking/retrieval, approval lifecycle, LangGraph orchestration, LLM classification/generation, agent runs or tool-call persistence. Re-check the complete repository/OpenAPI schema before creating duplicate modules; this baseline reflects the inspection performed for M5.

## 4. Product information architecture and route proposal

Keep existing routes where they are useful; add routes only when a distinct workflow requires them.

| Proposed route | Purpose | Baseline decision |
|---|---|---|
| `/dashboard` | Support and AI operations overview | Keep and redesign |
| `/tickets` | Searchable, filterable ticket inbox | Keep and redesign |
| `/tickets/[ticketId]` | Three-panel ticket resolution workspace | Add; can begin with selected-ticket state if needed, then use a route |
| `/approvals` | Human review of proposed sensitive actions | Add; initially demo state until API exists |
| `/knowledge-base` | Policy/document library and indexing status | Keep and redesign; ingestion APIs are a backend gap |
| `/copilot` | Contextual assistant for support staff | Proposed clearer product route; current `/chat` can be retained/redirected during transition |
| `/workflow-logs` | Agent execution timeline and tool-call traces | Keep and redesign; actual agent-run API is a backend gap |
| `/analytics` | Support operations and AI reliability metrics | Keep and redesign; mark demo metrics clearly until API exists |
| `/conversations` | Conversation history | Retain only if it adds a distinct workflow beyond ticket details; otherwise consolidate into ticket details |
| `/team` | Workspace members, roles and invitations | Add or expand Settings using existing workspace APIs |
| `/settings` | Personal, workspace and product settings | Keep; separate verified settings from future integration/model configuration |
| `/profile` | User profile | Keep and connect to real user profile |
| `/login` | Authentication | Keep and connect to backend |
| `/preview` | Internal design/prototype route | Keep only as a development preview; remove from production navigation if not needed |

The root route should redirect to the authenticated dashboard only after session bootstrap; unauthenticated users should reach the login flow.

## 5. Primary UX: three-panel ticket-resolution workspace

This is the center of the product and should receive the most design and implementation attention.

### Left panel — ticket queue

- Search by subject, ticket ID, customer or order ID.
- Filter by status, priority, category, channel, assignee and SLA state.
- Saved views such as Unassigned, Mine, Urgent, Pending approval and Recently updated.
- Compact rows showing customer, subject, priority, status and last activity.
- Keyboard-friendly selection and accessible focus states.

### Center panel — customer conversation

- Ticket header with ID, subject, state, priority, channel and assignee.
- Chronological customer/support message history.
- Clear distinction between customer-visible messages and internal notes.
- Reply composer with draft, send and internal-note modes.
- Customer timeline and ticket events where available.
- Explicit unsaved/draft state and send confirmation.

### Right panel — AI investigation and resolution

Organize into inspectable sections:

1. **Classification:** intent/category, sentiment, urgency and confidence, with an explicit pending/failed state when classification is unavailable.
2. **Customer and order context:** verified customer/order facts with source and last-checked time.
3. **Knowledge evidence:** document title, version/effective date, retrieved passage, relevance and citation link.
4. **Tool activity:** tool name, status, duration, safe input/output summary, retry/error information.
5. **Suggested response:** editable draft with evidence references.
6. **Proposed action:** e.g. replacement/refund recommendation, eligibility result and rationale.
7. **Decision state:** approval required, approved, rejected, escalated or blocked.

Never invent a confidence score, customer/order fact, document citation, eligibility result or action outcome. When a real service is unavailable, show a clearly labeled demo fixture or an unavailable state.

## 6. Supporting page specifications

### Dashboard

- KPI cards: open tickets, first-response time, resolution time, pending approvals and SLA-at-risk count.
- Ticket volume trend and category distribution.
- Recent ticket activity.
- AI activity summary: successful runs, failures and escalations.
- Label all seeded figures as demo data until wired to real analytics endpoints.

### Approval Center

- Queue of proposed refunds, replacements, cancellations or other configured actions.
- Show requester/agent, ticket/customer/order context, amount where relevant, policy evidence, eligibility result and risk reason.
- Actions: approve, reject, request information or escalate.
- Require explicit confirmation and show the final server-reported outcome.
- Backend authorization and approval state transitions are mandatory; frontend role checks are supplementary only.

### Knowledge Base

- Document list, category, status, version, owner and effective date.
- Upload PDF/DOCX/TXT only after secure ingestion endpoints exist.
- Show parsing/chunking/embedding/indexing status and errors.
- Preserve document version used for each AI answer.

### AI Copilot

- Contextual chat tied to the active ticket/customer when applicable.
- Suggested prompts for summaries, policy lookup and response drafting.
- Distinguish grounded answers with citations from general suggestions.
- No action execution directly from chat without server-side policy and approval checks.

### Workflow Logs

- Agent run timeline: ticket received, classification, retrieval, tool checks, response draft, approval and final action/escalation.
- Run status, duration, retry count and safe error details.
- Expandable tool-call details with sensitive values redacted.
- Model and token/cost metrics only when provided by a real tracing/usage service.

### Analytics

- Business measures: ticket volume, first response, resolution time, CSAT, escalation and SLA performance.
- AI measures: classification accuracy, retrieval Recall@K/MRR, citation grounding, tool success, escalation accuracy, latency and cost.
- Evaluation dashboard is advanced scope; it should display results produced by a test/evaluation pipeline, not compute or fabricate them in the browser.

## 7. Design system direction

Use a clean, premium SaaS support-operations interface with a light neutral canvas, white/near-white content surfaces, restrained borders, clear typography, compact but breathable data density and a single distinctive SupportFlow accent color. Add dark mode only after the light theme and contrast system are stable.

Design tokens should cover:

- Color roles: background, surface, elevated surface, text, muted text, border, primary, success, warning, danger and informational.
- Typography: page title, section title, body, supporting text, table text and numeric KPI.
- Spacing/radius/shadow scales.
- Semantic status colors for ticket state, priority, AI run state and approval state.
- Responsive breakpoints and panel collapse behavior.
- Focus rings, keyboard navigation, reduced motion and accessible contrast.

Avoid hardcoding color values inside individual pages. Define tokens centrally in CSS variables/Tailwind and build components against semantic roles.

## 8. Frontend architecture proposal

### Application layers

- **App Router pages:** route composition and page-level loading/error boundaries.
- **Feature modules:** tickets, approvals, knowledge, copilot, analytics, workspace and auth.
- **Shared UI:** layout, navigation, form controls, data display, status badges, dialogs and notifications.
- **API client:** one typed fetch layer for the FastAPI origin, error normalization, credentials and request IDs.
- **Session provider:** access-token lifecycle and current-user/workspace bootstrap, following the backend's actual browser cookie/CSRF contract.
- **Demo fixtures:** isolated, explicitly synthetic fixtures used only where a real endpoint does not yet exist.

### Suggested feature structure

```text
src/ (optional; adopt only if consistent with the current repository)
features/
  auth/
  workspace/
  tickets/
  approvals/
  knowledge/
  copilot/
  analytics/
  workflows/
components/
  layout/
  ui/
lib/
  api/
  auth/
  demo/
  validation/
```

Do not reorganize the entire repository just to match this proposal. Introduce feature folders incrementally and preserve import stability.

### Data fetching and state

- Use typed server/client fetch functions appropriate to each route.
- Keep server state distinct from transient UI state (selected ticket, open panels, composer draft, filters).
- The current dependency inventory does not establish that a server-state library is installed; do not add one during architecture planning. Start with a small typed API client and route-level data functions. Reassess a query/cache library when real ticket APIs and invalidation needs are implemented.
- Handle loading, empty, permission-denied, validation-error, network-error, stale and session-expired states explicitly.

## 9. TypeScript domain contracts — proposed, not existing backend schemas

These are frontend planning interfaces. They must be reconciled with Pydantic request/response schemas when backend domain APIs are implemented.

```ts
 type TicketStatus = "open" | "pending" | "resolved" | "closed";
 type TicketPriority = "low" | "normal" | "high" | "urgent";

 interface TicketSummary {
   id: string;
   displayId: string;
   subject: string;
   status: TicketStatus;
   priority: TicketPriority;
   category?: string;
   channel: "email" | "chat" | "web" | "phone";
   customerId: string;
   assigneeId?: string;
   workspaceId: string;
   createdAt: string;
   updatedAt: string;
   lastMessageAt?: string;
 }

 interface CustomerSummary {
   id: string;
   name: string;
   email: string;
   createdAt?: string;
 }

 interface OrderSummary {
   id: string;
   customerId: string;
   status: string;
   currency: string;
   totalMinor: number;
   createdAt: string;
   deliveredAt?: string;
 }

 interface TicketMessage {
   id: string;
   ticketId: string;
   authorType: "customer" | "agent" | "ai" | "system";
   visibility: "public" | "internal";
   body: string;
   createdAt: string;
 }

 interface KnowledgeCitation {
   documentId: string;
   documentTitle: string;
   version: string;
   chunkId: string;
   excerpt: string;
   score?: number;
 }

 interface AgentRunSummary {
   id: string;
   ticketId: string;
   status: "queued" | "running" | "succeeded" | "failed" | "escalated";
   startedAt: string;
   completedAt?: string;
   durationMs?: number;
   citations: KnowledgeCitation[];
 }

 interface ProposedAction {
   id: string;
   ticketId: string;
   kind: "refund" | "replacement" | "cancel_order" | "other";
   status: "pending_approval" | "approved" | "rejected" | "executed" | "blocked";
   rationale: string;
   requiresApproval: boolean;
 }

 interface ApprovalRecord {
   id: string;
   proposedActionId: string;
   status: "pending" | "approved" | "rejected" | "expired";
   requestedAt: string;
   decidedAt?: string;
   decidedBy?: string;
 }
```

Use backend UUIDs as opaque strings in TypeScript. Store timestamps as ISO-8601 strings at API boundaries. Avoid representing money as floating-point values; use integer minor units plus currency.

## 10. Backend API mapping and gaps

| Capability | Current status | Required next backend work |
|---|---|---|
| Register/login/refresh/logout/current user | Exists | Generate typed client from verified OpenAPI or map schemas manually |
| Workspaces/members/invitations/roles | Exists | Connect workspace selection and member-management UI |
| Health/readiness | Exists | Add safe service-status display if needed |
| Tickets | Not found in inspected app tree | Ticket model, migration, schemas, tenant-scoped CRUD/list/search/assignment/status APIs |
| Customers and orders | Not found | Synthetic commerce data models/service and tenant-scoped lookup APIs |
| Conversations/messages | Not found | Message persistence, public/internal visibility and conversation endpoints |
| Knowledge documents | Not found | Secure upload, document metadata, versions, parsing and indexing lifecycle |
| Retrieval/RAG | Not found | Chunking, embeddings, metadata filters, retrieval/reranking and citation contract |
| Agent orchestration | Not found | LangGraph execution service, run lifecycle and structured events |
| Tool execution | Not found | Allowlisted read tools and simulated refund/replacement tools with strict policy checks |
| Approvals | Not found | Approval model, permission checks, state transitions and idempotent action execution |
| Agent runs/tool traces | Not found | Persist safe run events, tool-call status, duration, retries and redacted outputs |
| Evaluation | Not found | Scenario dataset, evaluation runner and persisted results/metrics |

Exact endpoint paths, cookie names, CSRF header names, response envelopes and OpenAPI schemas must be confirmed from the running FastAPI app before frontend integration. Do not hardcode guessed paths from function names.

## 11. Authentication, authorization and security requirements

- Use the backend's browser authentication transport: refresh token in an HttpOnly cookie; follow the actual CSRF token/header contract for refresh/logout and other protected cookie-authenticated operations.
- Do not store refresh tokens in `localStorage`, `sessionStorage`, logs or browser-readable state.
- Keep short-lived access-token handling aligned with the backend contract; never expose token values in logs or analytics.
- Bootstrap the session on app load and handle refresh failure by clearing client auth state and routing to login.
- Scope every support-domain request to the active workspace; send workspace identifiers only as required by the actual API contract and never treat a client-provided workspace ID as authorization.
- Hide unauthorized actions for usability, but rely on server-side RBAC for enforcement.
- Use generic error messages where detailed server errors could disclose sensitive information.
- Redact email, IP, tokens, order/payment details and other sensitive values from telemetry and workflow logs.
- Financial or account-changing actions require backend authorization, eligibility checks, approval state validation, idempotency and audit events.

## 12. Implementation roadmap

### M6 — SupportFlow design system and application shell

- Approve brand direction and semantic design tokens.
- Refine typography, spacing, layout, responsive sidebar/topbar and reusable components.
- Establish accessible table, badge, card, dialog, drawer, form and empty/loading/error patterns.
- Remove template-only patterns that do not fit the SupportFlow product.

### M7 — Frontend MVP with synthetic e-commerce data

1. Dashboard.
2. Ticket inbox.
3. Three-panel ticket details/resolution workspace.
4. Approval Center.
5. Knowledge Base.
6. AI Copilot.
7. Workflow Logs and Analytics.

Use clearly labeled demo fixtures; make no fake backend calls and do not imply seeded values are real customer or AI results.

### M8 — Backend support-domain foundation and integration

- Define Pydantic schemas, SQLAlchemy models and migrations for tickets, customers, orders and messages.
- Implement tenant-scoped services/routes and integration tests.
- Add typed frontend API integration and replace each demo fixture only when the corresponding endpoint is verified.

### M9 — Knowledge retrieval and AI agent

- Add document ingestion/chunking/embedding/retrieval and citation schemas.
- Implement structured classification and LangGraph orchestration.
- Implement read-only order lookup and eligibility-check tools first.
- Persist agent runs, tool calls, citations, errors and safe execution events.

### M10 — Human approvals, evaluation and observability

- Implement approval records and secure state transitions.
- Add simulated financial actions behind server-side eligibility, approval and idempotency controls.
- Build 50–100 support scenarios and measure classification accuracy, retrieval Recall@K/MRR, grounded answer correctness, tool success, escalation accuracy, latency and cost.
- Integrate tracing/monitoring once the backend emits stable run events.

### M11 — Deployment and documentation

- Dockerize the frontend/backend deployment path.
- Configure environment-specific origins, cookies, CORS and secrets.
- Add production setup, screenshots, architecture diagrams, demo scenarios and operational runbooks.

## 13. Testing and acceptance criteria

### Frontend

- TypeScript passes with strict checks.
- ESLint has no errors; unused-variable warnings are progressively removed.
- Component tests cover ticket filters, status changes, composer modes, citation display and approval confirmation.
- Browser tests cover login/session refresh/logout, workspace switching, ticket workflow, permission-denied UI and responsive layouts.
- Accessibility checks cover keyboard navigation, focus visibility, labels, semantic headings and contrast.

### Backend integration

- Tenant isolation is tested for every support-domain resource.
- Unauthorized role/action combinations are rejected server-side.
- Approval and simulated action endpoints are idempotent and audited.
- Retrieval answers expose source citations and document versions.
- Agent failures, retries and partial tool failures produce inspectable run states.

### Product acceptance

A demonstrable end-to-end scenario should show: customer ticket received → classified → relevant policy retrieved → order facts checked → eligibility calculated by backend rules → grounded reply drafted → sensitive action submitted for approval → human decision recorded → simulated action executed or rejected → ticket updated and audit trail available.

## 14. Immediate next steps

1. Review this architecture baseline and confirm whether e-commerce support remains the primary MVP scenario.
2. Create `docs/frontend/phase-4-m5-frontend-architecture.md` in the repository using this document.
3. Review the exact FastAPI OpenAPI schema and auth cookie/CSRF contract before implementing the API client.
4. Keep M5 planning-only until the document is reviewed. Do not install more packages, delete additional frontend pages, or create ticket/AI backend code in the same change.
5. After M5 approval, start M6 with the design tokens and app shell, then implement the ticket-resolution workspace as the first major product screen.
