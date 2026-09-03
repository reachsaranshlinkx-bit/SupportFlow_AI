export const navItems = [
  {
    label: 'Dashboard',
    href: '/',
    icon: 'LayoutDashboard',
  },
  {
    label: 'AI Chat',
    href: '/chat',
    icon: 'Bot',
  },
  {
    label: 'Knowledge Base',
    href: '/knowledge-base',
    icon: 'BookOpen',
  },
  {
    label: 'Tickets',
    href: '/tickets',
    icon: 'Ticket',
  },
  {
    label: 'Conversations',
    href: '/conversations',
    icon: 'MessagesSquare',
  },
  {
    label: 'Analytics',
    href: '/analytics',
    icon: 'BarChart3',
  },
  {
    label: 'Workflow Logs',
    href: '/workflow-logs',
    icon: 'Workflow',
  },
] as const;

export const secondaryNavItems = [
  {
    label: 'Settings',
    href: '/settings',
    icon: 'Settings',
  },
  {
    label: 'Profile',
    href: '/profile',
    icon: 'UserCircle',
  },
] as const;

export type NavItem = (typeof navItems)[number];
