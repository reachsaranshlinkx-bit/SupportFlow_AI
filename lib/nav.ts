export interface NavItem {
  label: string;
  href: string;
  icon: string;
  badge?: string;
  badgeVariant?: 'default' | 'secondary' | 'warning' | 'ai';
  description?: string;
}

export interface NavSection {
  title: string;
  items: NavItem[];
}

export const navSections: NavSection[] = [
  {
    title: 'Operations',
    items: [
      {
        label: 'Dashboard',
        href: '/dashboard',
        icon: 'LayoutDashboard',
      },
      {
        label: 'Tickets',
        href: '/tickets',
        icon: 'Ticket',
        badge: '14',
      },
      {
        label: 'Conversations',
        href: '/conversations',
        icon: 'MessagesSquare',
      },
      {
        label: 'AI Copilot',
        href: '/chat',
        icon: 'Bot',
        badge: 'AI',
        badgeVariant: 'ai',
      },
      {
        label: 'Approval Center',
        href: '/approvals',
        icon: 'ShieldCheck',
        badge: '3',
        badgeVariant: 'warning',
      },
    ],
  },
  {
    title: 'Intelligence & Platform',
    items: [
      {
        label: 'Knowledge Base',
        href: '/knowledge-base',
        icon: 'BookOpen',
      },
      {
        label: 'Workflow Logs',
        href: '/workflow-logs',
        icon: 'Workflow',
      },
      {
        label: 'Analytics',
        href: '/analytics',
        icon: 'BarChart3',
      },
    ],
  },
  {
    title: 'Workspace',
    items: [
      {
        label: 'Settings',
        href: '/settings',
        icon: 'Settings',
      },
      {
        label: 'Profile & Team',
        href: '/profile',
        icon: 'UserCircle',
      },
    ],
  },
];

// Flat lists for backwards compatibility and simple lookups
export const navItems = [
  ...navSections[0].items,
  ...navSections[1].items,
];

export const secondaryNavItems = navSections[2].items;

export const allNavItems: NavItem[] = navSections.flatMap(
  (section) => section.items
);
