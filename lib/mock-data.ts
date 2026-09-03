export const ticketVolumeData = [
  { day: 'Mon', tickets: 142, resolved: 128 },
  { day: 'Tue', tickets: 158, resolved: 144 },
  { day: 'Wed', tickets: 171, resolved: 159 },
  { day: 'Thu', tickets: 163, resolved: 150 },
  { day: 'Fri', tickets: 189, resolved: 172 },
  { day: 'Sat', tickets: 94, resolved: 88 },
  { day: 'Sun', tickets: 76, resolved: 71 },
];

export const satisfactionData = [
  { week: 'W1', score: 4.2 },
  { week: 'W2', score: 4.3 },
  { week: 'W3', score: 4.5 },
  { week: 'W4', score: 4.4 },
  { week: 'W5', score: 4.6 },
  { week: 'W6', score: 4.7 },
  { week: 'W7', score: 4.8 },
  { week: 'W8', score: 4.8 },
];

export const channelDistribution = [
  { name: 'Email', value: 38, color: 'hsl(var(--chart-1))' },
  { name: 'Chat', value: 28, color: 'hsl(var(--chart-2))' },
  { name: 'Phone', value: 18, color: 'hsl(var(--chart-3))' },
  { name: 'Social', value: 16, color: 'hsl(var(--chart-4))' },
];

export const aiAccuracyData = [
  { month: 'Jan', ai: 78, human: 92 },
  { month: 'Feb', ai: 82, human: 93 },
  { month: 'Mar', ai: 85, human: 94 },
  { month: 'Apr', ai: 88, human: 94 },
  { month: 'May', ai: 91, human: 95 },
  { month: 'Jun', ai: 93, human: 95 },
];

export type TicketStatus = 'open' | 'pending' | 'resolved' | 'escalated';

export interface Ticket {
  id: string;
  subject: string;
  customer: string;
  avatar: string;
  status: TicketStatus;
  priority: 'low' | 'medium' | 'high' | 'urgent';
  channel: 'email' | 'chat' | 'phone' | 'social';
  assignedTo: string;
  createdAt: string;
  tags: string[];
}

export const tickets: Ticket[] = [
  {
    id: 'TKT-3421',
    subject: 'Billing discrepancy on invoice #INV-2025-0891',
    customer: 'Sarah Chen',
    avatar: 'SC',
    status: 'open',
    priority: 'high',
    channel: 'email',
    assignedTo: 'Alex Kim',
    createdAt: '2m ago',
    tags: ['billing', 'enterprise'],
  },
  {
    id: 'TKT-3420',
    subject: 'Cannot integrate webhook with Zapier',
    customer: 'Marcus Webb',
    avatar: 'MW',
    status: 'pending',
    priority: 'medium',
    channel: 'chat',
    assignedTo: 'Priya Patel',
    createdAt: '18m ago',
    tags: ['api', 'integration'],
  },
  {
    id: 'TKT-3419',
    subject: 'Feature request: bulk export to CSV',
    customer: 'Elena Rodriguez',
    avatar: 'ER',
    status: 'open',
    priority: 'low',
    channel: 'email',
    assignedTo: 'Unassigned',
    createdAt: '1h ago',
    tags: ['feature-request'],
  },
  {
    id: 'TKT-3418',
    subject: 'Login fails after enabling 2FA — urgent',
    customer: 'James Okafor',
    avatar: 'JO',
    status: 'escalated',
    priority: 'urgent',
    channel: 'phone',
    assignedTo: 'Alex Kim',
    createdAt: '1h ago',
    tags: ['auth', 'security', 'enterprise'],
  },
  {
    id: 'TKT-3417',
    subject: 'Dashboard loads slowly with 10k+ records',
    customer: 'Yuki Tanaka',
    avatar: 'YT',
    status: 'pending',
    priority: 'medium',
    channel: 'chat',
    assignedTo: 'David Müller',
    createdAt: '3h ago',
    tags: ['performance', 'bug'],
  },
  {
    id: 'TKT-3416',
    subject: 'Requesting refund for duplicate charge',
    customer: 'Olivia Brooks',
    avatar: 'OB',
    status: 'resolved',
    priority: 'medium',
    channel: 'email',
    assignedTo: 'Priya Patel',
    createdAt: '5h ago',
    tags: ['billing', 'refund'],
  },
  {
    id: 'TKT-3415',
    subject: 'How to set up custom SLA policies?',
    customer: 'Hassan Ali',
    avatar: 'HA',
    status: 'resolved',
    priority: 'low',
    channel: 'chat',
    assignedTo: 'Alex Kim',
    createdAt: '6h ago',
    tags: ['how-to', 'sla'],
  },
  {
    id: 'TKT-3414',
    subject: 'API rate limit exceeded unexpectedly',
    customer: 'Linda Park',
    avatar: 'LP',
    status: 'open',
    priority: 'high',
    channel: 'social',
    assignedTo: 'David Müller',
    createdAt: '8h ago',
    tags: ['api', 'rate-limit'],
  },
];

export interface Conversation {
  id: string;
  customer: string;
  avatar: string;
  preview: string;
  channel: 'email' | 'chat' | 'phone' | 'social';
  unread: number;
  time: string;
  sentiment: 'positive' | 'neutral' | 'negative';
  status: 'active' | 'waiting' | 'resolved';
}

export const conversations: Conversation[] = [
  {
    id: 'CVS-901',
    customer: 'Sarah Chen',
    avatar: 'SC',
    preview: 'Hi, I noticed a discrepancy in my latest invoice...',
    channel: 'email',
    unread: 3,
    time: '2m',
    sentiment: 'neutral',
    status: 'active',
  },
  {
    id: 'CVS-900',
    customer: 'Marcus Webb',
    avatar: 'MW',
    preview: 'The webhook keeps returning 401 even with the right key',
    channel: 'chat',
    unread: 1,
    time: '8m',
    sentiment: 'negative',
    status: 'active',
  },
  {
    id: 'CVS-899',
    customer: 'Elena Rodriguez',
    avatar: 'ER',
    preview: 'Would love a bulk export feature for reports!',
    channel: 'email',
    unread: 0,
    time: '32m',
    sentiment: 'positive',
    status: 'waiting',
  },
  {
    id: 'CVS-898',
    customer: 'James Okafor',
    avatar: 'JO',
    preview: 'I enabled 2FA and now I cannot log in at all',
    channel: 'phone',
    unread: 0,
    time: '1h',
    sentiment: 'negative',
    status: 'active',
  },
  {
    id: 'CVS-897',
    customer: 'Yuki Tanaka',
    avatar: 'YT',
    preview: 'Thanks for the quick fix, the dashboard is fast now',
    channel: 'chat',
    unread: 0,
    time: '2h',
    sentiment: 'positive',
    status: 'resolved',
  },
  {
    id: 'CVS-896',
    customer: 'Hassan Ali',
    avatar: 'HA',
    preview: 'Can someone walk me through SLA configuration?',
    channel: 'chat',
    unread: 2,
    time: '3h',
    sentiment: 'neutral',
    status: 'waiting',
  },
];

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  time: string;
}

export const chatMessages: ChatMessage[] = [
  {
    id: 'm1',
    role: 'user',
    content:
      'A customer is asking why their webhook integration keeps returning 401 errors. What are the most common causes?',
    time: '10:32 AM',
  },
  {
    id: 'm2',
    role: 'assistant',
    content:
      'A 401 Unauthorized on webhook integrations is almost always one of three things:\n\n1. **Expired or rotated API key** — the secret used to sign the request is no longer valid. Verify the key in Settings → API.\n2. **Incorrect signature header** — our webhooks send an `X-SupportFlow-Signature` header (HMAC-SHA256). If the receiving server recomputes with a different key, it rejects.\n3. **IP allowlisting mismatch** — if the customer enabled IP restrictions, requests from our new egress range (announced Mar 14) may be blocked.\n\nI drafted a reply for ticket TKT-3420 covering all three. Want me to attach the IP allowlist KB article?',
    time: '10:32 AM',
  },
  {
    id: 'm3',
    role: 'user',
    content: 'Yes, attach the article and also add the troubleshooting steps.',
    time: '10:34 AM',
  },
  {
    id: 'm4',
    role: 'assistant',
    content:
      'Done. I attached **KB-204: Webhook IP Allowlisting & Troubleshooting** to the draft and added a 4-step diagnostic checklist the customer can run. The draft is ready for your review in TKT-3420. Predicted resolution confidence: 87%.',
    time: '10:34 AM',
  },
];

export interface KnowledgeArticle {
  id: string;
  title: string;
  category: string;
  author: string;
  updatedAt: string;
  views: number;
  helpful: number;
  status: 'published' | 'draft' | 'review';
}

export const knowledgeArticles: KnowledgeArticle[] = [
  {
    id: 'KB-204',
    title: 'Webhook IP Allowlisting & Troubleshooting',
    category: 'Integrations',
    author: 'Priya Patel',
    updatedAt: '2h ago',
    views: 12480,
    helpful: 94,
    status: 'published',
  },
  {
    id: 'KB-188',
    title: 'Setting Up Custom SLA Policies',
    category: 'Configuration',
    author: 'Alex Kim',
    updatedAt: '1d ago',
    views: 8920,
    helpful: 91,
    status: 'published',
  },
  {
    id: 'KB-176',
    title: 'Bulk Operations: Exporting 10k+ Records',
    category: 'Data Management',
    author: 'David Müller',
    updatedAt: '3d ago',
    views: 6740,
    helpful: 88,
    status: 'published',
  },
  {
    id: 'KB-163',
    title: 'Two-Factor Authentication Recovery Guide',
    category: 'Security',
    author: 'Alex Kim',
    updatedAt: '5d ago',
    views: 15230,
    helpful: 96,
    status: 'published',
  },
  {
    id: 'KB-155',
    title: 'API Rate Limits and Quota Management',
    category: 'API',
    author: 'David Müller',
    updatedAt: '1w ago',
    views: 9870,
    helpful: 89,
    status: 'published',
  },
  {
    id: 'KB-148',
    title: 'Migrating from Zendesk to SupportFlow',
    category: 'Migration',
    author: 'Priya Patel',
    updatedAt: '2w ago',
    views: 4320,
    helpful: 85,
    status: 'review',
  },
  {
    id: 'KB-141',
    title: 'Custom Workflow Triggers Reference',
    category: 'Automation',
    author: 'Alex Kim',
    updatedAt: '2w ago',
    views: 5610,
    helpful: 82,
    status: 'draft',
  },
];

export interface WorkflowLog {
  id: string;
  workflow: string;
  trigger: string;
  status: 'success' | 'failed' | 'running';
  duration: string;
  timestamp: string;
  steps: number;
}

export const workflowLogs: WorkflowLog[] = [
  {
    id: 'WF-9821',
    workflow: 'Auto-assign by category',
    trigger: 'New ticket: billing',
    status: 'success',
    duration: '0.4s',
    timestamp: '2025-08-04 10:34:12',
    steps: 3,
  },
  {
    id: 'WF-9820',
    workflow: 'AI sentiment escalation',
    trigger: 'Negative sentiment detected',
    status: 'success',
    duration: '1.2s',
    timestamp: '2025-08-04 10:28:04',
    steps: 5,
  },
  {
    id: 'WF-9819',
    workflow: 'SLA breach alert',
    trigger: 'Ticket approaching SLA limit',
    status: 'failed',
    duration: '0.1s',
    timestamp: '2025-08-04 10:15:50',
    steps: 2,
  },
  {
    id: 'WF-9818',
    workflow: 'Knowledge article suggestion',
    trigger: 'New conversation started',
    status: 'success',
    duration: '0.8s',
    timestamp: '2025-08-04 10:02:33',
    steps: 4,
  },
  {
    id: 'WF-9817',
    workflow: 'Auto-close resolved tickets',
    trigger: 'Scheduled: every 1h',
    status: 'success',
    duration: '3.4s',
    timestamp: '2025-08-04 09:00:00',
    steps: 7,
  },
  {
    id: 'WF-9816',
    workflow: 'Customer feedback request',
    trigger: 'Ticket marked resolved',
    status: 'success',
    duration: '0.3s',
    timestamp: '2025-08-04 08:47:21',
    steps: 2,
  },
  {
    id: 'WF-9815',
    workflow: 'VIP customer routing',
    trigger: 'New ticket: enterprise tier',
    status: 'running',
    duration: '—',
    timestamp: '2025-08-04 08:30:00',
    steps: 6,
  },
];

export const teamMembers = [
  { name: 'Alex Kim', avatar: 'AK', role: 'Lead Agent', tickets: 42, satisfaction: 4.9, online: true },
  { name: 'Priya Patel', avatar: 'PP', role: 'Senior Agent', tickets: 38, satisfaction: 4.8, online: true },
  { name: 'David Müller', avatar: 'DM', role: 'Agent', tickets: 31, satisfaction: 4.7, online: false },
  { name: 'Sofia Rossi', avatar: 'SR', role: 'Agent', tickets: 27, satisfaction: 4.6, online: true },
];

export interface Activity {
  id: string;
  actor: string;
  avatar: string;
  action: string;
  target: string;
  time: string;
  type: 'ticket' | 'chat' | 'workflow' | 'kb';
}

export const recentActivity: Activity[] = [
  {
    id: 'a1',
    actor: 'Alex Kim',
    avatar: 'AK',
    action: 'resolved ticket',
    target: 'TKT-3416',
    time: '5m ago',
    type: 'ticket',
  },
  {
    id: 'a2',
    actor: 'AI Assistant',
    avatar: 'AI',
    action: 'drafted reply for',
    target: 'TKT-3420',
    time: '8m ago',
    type: 'chat',
  },
  {
    id: 'a3',
    actor: 'Workflow Engine',
    avatar: 'WF',
    action: 'auto-assigned',
    target: 'TKT-3421',
    time: '12m ago',
    type: 'workflow',
  },
  {
    id: 'a4',
    actor: 'Priya Patel',
    avatar: 'PP',
    action: 'updated article',
    target: 'KB-204',
    time: '2h ago',
    type: 'kb',
  },
  {
    id: 'a5',
    actor: 'Sofia Rossi',
    avatar: 'SR',
    action: 'escalated ticket',
    target: 'TKT-3418',
    time: '3h ago',
    type: 'ticket',
  },
];

export const analyticsTimeSeries = [
  { period: '00:00', tickets: 12, avgResponse: 4.2, resolution: 89 },
  { period: '03:00', tickets: 5, avgResponse: 5.1, resolution: 84 },
  { period: '06:00', tickets: 18, avgResponse: 3.8, resolution: 91 },
  { period: '09:00', tickets: 47, avgResponse: 2.9, resolution: 93 },
  { period: '12:00', tickets: 63, avgResponse: 2.4, resolution: 95 },
  { period: '15:00', tickets: 58, avgResponse: 2.7, resolution: 94 },
  { period: '18:00', tickets: 34, avgResponse: 3.5, resolution: 90 },
  { period: '21:00', tickets: 22, avgResponse: 4.1, resolution: 87 },
];

export const topicDistribution = [
  { topic: 'Billing', count: 142, pct: 28 },
  { topic: 'Integration', count: 98, pct: 19 },
  { topic: 'How-to', count: 87, pct: 17 },
  { topic: 'Bug report', count: 64, pct: 13 },
  { topic: 'Feature request', count: 52, pct: 10 },
  { topic: 'Account', count: 41, pct: 8 },
  { topic: 'Other', count: 26, pct: 5 },
];
