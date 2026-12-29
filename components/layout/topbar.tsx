'use client';

import * as React from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { useTheme } from 'next-themes';
import {
  Search,
  Bell,
  Menu,
  Sparkles,
  Settings,
  UserCircle,
  LayoutDashboard,
  Bot,
  BookOpen,
  Ticket,
  MessagesSquare,
  BarChart3,
  Workflow,
  ShieldCheck,
  Building2,
  ChevronDown,
  Check,
  Sun,
  Moon,
  Laptop,
  LogOut,
  Loader2,
  AlertCircle,
  Clock,
  ExternalLink,
  type LucideIcon,
} from 'lucide-react';

import { useAuth, getUserInitials, getActiveWorkspaces } from '@/lib/auth';

import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { getTicketById } from '@/lib/demo/demo-helpers';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuPortal,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '@/components/ui/sheet';
import { navSections, type NavItem } from '@/lib/nav';

const iconMap: Record<string, LucideIcon> = {
  LayoutDashboard,
  Ticket,
  MessagesSquare,
  Bot,
  ShieldCheck,
  BookOpen,
  Workflow,
  BarChart3,
  Settings,
  UserCircle,
};

const routeMetadata: Record<
  string,
  { section: string; title: string; subtitle?: string }
> = {
  '/': { section: 'Operations', title: 'Dashboard' },
  '/dashboard': { section: 'Operations', title: 'Dashboard' },
  '/tickets': { section: 'Operations', title: 'Ticket Inbox' },
  '/conversations': { section: 'Operations', title: 'Conversations' },
  '/chat': { section: 'Operations', title: 'AI Copilot' },
  '/approvals': { section: 'Operations', title: 'Approval Center' },
  '/knowledge-base': { section: 'Intelligence', title: 'Knowledge Base' },
  '/workflow-logs': { section: 'Intelligence', title: 'Workflow Logs' },
  '/analytics': { section: 'Intelligence', title: 'Analytics' },
  '/settings': { section: 'Workspace', title: 'Settings' },
  '/profile': { section: 'Workspace', title: 'Profile & Team' },
  '/preview': { section: 'Internal', title: 'Component Preview' },
};

export function Topbar() {
  const router = useRouter();
  const pathname = usePathname();
  const { theme, setTheme } = useTheme();
  const { user, activeWorkspace, selectWorkspace, logout } = useAuth();
  const [isSigningOut, setIsSigningOut] = React.useState(false);

  const mounted = React.useSyncExternalStore(
    () => () => {},
    () => true,
    () => false
  );
  const [mobileOpen, setMobileOpen] = React.useState(false);
  const searchInputRef = React.useRef<HTMLInputElement>(null);

  const activeWorkspaces = React.useMemo(
    () => getActiveWorkspaces(user?.workspaces),
    [user?.workspaces]
  );
  const userInitials = getUserInitials(user?.full_name, user?.email);
  const displayName = user?.full_name?.trim() || user?.email || 'User';
  const displayEmail = user?.email || '';
  const displayRole = activeWorkspace?.role
    ? activeWorkspace.role.charAt(0).toUpperCase() + activeWorkspace.role.slice(1)
    : 'Member';

  const handleSignOut = async () => {
    if (isSigningOut) return;
    setIsSigningOut(true);
    try {
      await logout();
    } catch {
      // Local session cleanup is already performed by AuthProvider even on server failure
    } finally {
      setIsSigningOut(false);
      router.replace('/login');
    }
  };

  React.useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.key === 'k' || e.key === 'K') && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        searchInputRef.current?.focus();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  const currentMeta = React.useMemo(() => {
    if (routeMetadata[pathname]) {
      return routeMetadata[pathname];
    }
    if (pathname.startsWith('/tickets/')) {
      const ticketParam = pathname.replace('/tickets/', '');
      const ticket = getTicketById(ticketParam);
      return {
        section: 'Operations',
        title: ticket ? `Ticket ${ticket.displayId}` : `Ticket ${ticketParam.toUpperCase()}`,
      };
    }
    return {
      section: 'SupportFlow',
      title: 'Operations',
    };
  }, [pathname]);

  const renderMobileNavItem = (item: NavItem) => {
    const Icon = iconMap[item.icon] || Sparkles;
    const active =
      item.href === '/dashboard'
        ? pathname === '/dashboard' || pathname === '/'
        : pathname === item.href || pathname.startsWith(`${item.href}/`);

    return (
      <Link
        key={item.href}
        href={item.href}
        onClick={() => setMobileOpen(false)}
        className={cn(
          'flex items-center justify-between rounded-lg px-3 py-2.5 text-sm font-medium transition-colors',
          active
            ? 'bg-primary/10 text-primary font-semibold'
            : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground'
        )}
      >
        <div className="flex items-center gap-3">
          <Icon className="h-4 w-4" />
          <span>{item.label}</span>
        </div>
        {item.badge && (
          <Badge
            variant={
              item.badgeVariant === 'warning'
                ? 'warning'
                : item.badgeVariant === 'ai'
                  ? 'ai'
                  : 'secondary'
            }
            className="text-[10px] h-5 px-1.5"
          >
            {item.badge}
          </Badge>
        )}
      </Link>
    );
  };

  return (
    <header className="sticky top-0 z-30 flex h-16 items-center gap-3 border-b bg-background/85 px-4 backdrop-blur-md md:px-6">
      {/* Mobile Menu Sheet */}
      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <SheetTrigger asChild>
          <Button
            variant="ghost"
            size="icon"
            className="md:hidden shrink-0"
            aria-label="Open mobile navigation menu"
          >
            <Menu className="h-5 w-5" />
          </Button>
        </SheetTrigger>
        <SheetContent side="left" className="w-72 p-0 flex flex-col">
          <SheetHeader className="h-16 flex-row items-center justify-start border-b px-4 space-y-0 gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-primary to-ai text-white shadow-sm">
              <Sparkles className="h-5 w-5" />
            </div>
            <div className="flex items-center gap-1.5">
              <SheetTitle className="text-base font-semibold">
                SupportFlow
              </SheetTitle>
              <span className="rounded bg-primary/10 px-1.5 py-0.5 text-[10px] font-bold text-primary">
                AI
              </span>
            </div>
          </SheetHeader>

          {/* Mobile workspace indicator */}
          <div className="border-b bg-muted/30 px-4 py-2.5 flex items-center justify-between text-xs">
            <div className="flex items-center gap-2 truncate">
              <Building2 className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
              <span className="font-medium text-foreground truncate">
                {activeWorkspace?.workspace_name || 'No Active Workspace'}
              </span>
            </div>
            {activeWorkspace?.role && (
              <Badge variant="outline" className="text-[10px] uppercase font-mono">
                {activeWorkspace.role}
              </Badge>
            )}
          </div>

          <div className="flex-1 overflow-y-auto p-4 space-y-5">
            {navSections.map((section) => (
              <div key={section.title} className="space-y-1">
                <div className="px-3 pb-1 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground/70">
                  {section.title}
                </div>
                <div className="space-y-0.5">
                  {section.items.map(renderMobileNavItem)}
                </div>
              </div>
            ))}
          </div>

          <div className="border-t p-3 bg-muted/20">
            <div className="flex items-center gap-3 px-2 py-1.5">
              <Avatar className="h-8 w-8">
                <AvatarFallback className="bg-primary/10 text-primary text-xs font-semibold">
                  {userInitials}
                </AvatarFallback>
              </Avatar>
              <div className="truncate">
                <div className="text-xs font-semibold text-foreground truncate">
                  {displayName}
                </div>
                {displayEmail && (
                  <div className="text-[11px] text-muted-foreground truncate">
                    {displayEmail}
                  </div>
                )}
              </div>
            </div>
          </div>
        </SheetContent>
      </Sheet>

      {/* Breadcrumb Context Area */}
      <div className="flex items-center gap-2.5 truncate">
        <div className="hidden sm:flex items-center gap-1.5 text-xs text-muted-foreground">
          <span>{currentMeta.section}</span>
          <span className="text-muted-foreground/40">/</span>
        </div>
        <h1 className="text-base font-semibold tracking-tight text-foreground truncate md:text-lg">
          {currentMeta.title}
        </h1>
        <Badge
          variant="outline"
          className="hidden md:inline-flex items-center gap-1.5 border-warning/30 bg-warning/10 text-warning text-xs font-medium"
        >
          <span className="h-1.5 w-1.5 rounded-full bg-warning" />
          Demo Environment
        </Badge>
      </div>

      {/* Right Utility Bar */}
      <div className="ml-auto flex items-center gap-2 md:gap-3">
        {/* Workspace Switcher */}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="outline"
              size="sm"
              className="hidden lg:flex items-center gap-2 h-9 px-3 border-border/80 bg-background/50 hover:bg-accent/60 text-xs font-medium max-w-[220px]"
            >
              <Building2 className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
              <span className="truncate">
                {activeWorkspace?.workspace_name || 'No Active Workspace'}
              </span>
              {activeWorkspace?.role && (
                <Badge
                  variant="outline"
                  className="text-[9px] uppercase font-mono px-1 py-0 h-4 leading-none text-muted-foreground border-border/80 shrink-0"
                >
                  {activeWorkspace.role}
                </Badge>
              )}
              <ChevronDown className="h-3.5 w-3.5 text-muted-foreground shrink-0 ml-auto" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-64">
            <DropdownMenuLabel className="text-xs text-muted-foreground font-normal">
              Workspaces
            </DropdownMenuLabel>
            {activeWorkspaces.length === 0 ? (
              <div className="px-3 py-3 text-xs text-muted-foreground text-center">
                No active workspace memberships found.
              </div>
            ) : (
              activeWorkspaces.map((ws) => (
                <DropdownMenuItem
                  key={ws.workspace_id}
                  onClick={() => selectWorkspace(ws.workspace_id)}
                  className="flex items-center justify-between cursor-pointer py-2"
                >
                  <div className="flex items-center gap-2 truncate">
                    <Building2 className="h-4 w-4 text-muted-foreground shrink-0" />
                    <span
                      className={cn(
                        'text-xs truncate',
                        ws.workspace_id === activeWorkspace?.workspace_id &&
                          'font-semibold text-primary'
                      )}
                    >
                      {ws.workspace_name}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <Badge variant="outline" className="text-[10px] font-mono capitalize">
                      {ws.role}
                    </Badge>
                    {ws.workspace_id === activeWorkspace?.workspace_id && (
                      <Check className="h-3.5 w-3.5 text-primary" />
                    )}
                  </div>
                </DropdownMenuItem>
              ))
            )}
            <DropdownMenuSeparator />
            <DropdownMenuItem asChild>
              <Link
                href="/settings"
                className="flex items-center gap-2 text-xs cursor-pointer"
              >
                <Settings className="h-3.5 w-3.5 text-muted-foreground" />
                <span>Workspace Settings</span>
              </Link>
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>

        {/* Global Search Trigger */}
        <div className="relative hidden md:block">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            ref={searchInputRef}
            placeholder="Search tickets, orders... (Preview)"
            className="h-9 w-48 lg:w-64 pl-8 pr-12 text-xs bg-muted/40 border-border/80 focus-visible:bg-background focus-visible:border-primary/50 transition-all"
            aria-label="Global search preview (shortcut: Ctrl or Command + K)"
            title="Global search is a preview and not yet connected to backend search"
          />
          <kbd
            className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 select-none rounded border border-border/80 bg-background/80 px-1.5 py-0.5 text-[10px] font-mono font-medium text-muted-foreground"
            aria-hidden="true"
          >
            ⌘K
          </kbd>
        </div>

        {/* Operational Notifications Popover */}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              className="relative text-muted-foreground hover:text-foreground"
              aria-label="Operational Notifications (Demo Feed)"
            >
              <Bell className="h-4 w-4" />
              <span className="absolute top-2.5 right-2.5 h-1.5 w-1.5 rounded-full bg-muted-foreground/60" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-80 p-0 shadow-lg">
            <div className="flex items-center justify-between border-b px-4 py-3">
              <div className="flex items-center gap-2">
                <span className="text-xs font-semibold text-foreground">
                  Operational Alerts
                </span>
                <Badge variant="outline" className="text-[9px] uppercase font-mono px-1 py-0 h-3.5 text-muted-foreground">
                  DEMO
                </Badge>
              </div>
              <Badge variant="secondary" className="text-[10px]">
                Sample Events
              </Badge>
            </div>
            <div className="bg-muted/40 px-3 py-2 text-[11px] text-muted-foreground border-b leading-normal">
              <span className="font-medium text-foreground">Simulated Feed:</span> Sample events for UI evaluation. Live notifications require backend event streaming.
            </div>
            <div className="divide-y divide-border/50 text-xs">
              <div className="flex items-start gap-3 p-3 hover:bg-muted/40 transition-colors">
                <AlertCircle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
                <div className="space-y-0.5">
                  <div className="font-medium text-foreground">
                    Sample: SLA Breach Warning
                  </div>
                  <div className="text-muted-foreground text-[11px]">
                    Ticket #TIK-1042 response SLA breach in 12 minutes.
                  </div>
                  <div className="flex items-center gap-1 text-[10px] text-muted-foreground/70 pt-0.5">
                    <Clock className="h-3 w-3" /> 2m ago (Simulated)
                  </div>
                </div>
              </div>
              <div className="flex items-start gap-3 p-3 hover:bg-muted/40 transition-colors">
                <ShieldCheck className="h-4 w-4 text-warning shrink-0 mt-0.5" />
                <div className="space-y-0.5">
                  <div className="font-medium text-foreground">
                    Sample: Action Approval Needed
                  </div>
                  <div className="text-muted-foreground text-[11px]">
                    $129.99 refund recommendation waiting for supervisor approval.
                  </div>
                  <div className="flex items-center gap-1 text-[10px] text-muted-foreground/70 pt-0.5">
                    <Clock className="h-3 w-3" /> 15m ago (Simulated)
                  </div>
                </div>
              </div>
              <div className="flex items-start gap-3 p-3 hover:bg-muted/40 transition-colors">
                <Bot className="h-4 w-4 text-ai shrink-0 mt-0.5" />
                <div className="space-y-0.5">
                  <div className="font-medium text-foreground">
                    Sample: Knowledge Base Sync
                  </div>
                  <div className="text-muted-foreground text-[11px]">
                    Policy article &ldquo;Return Eligibility 2026&rdquo; re-indexed.
                  </div>
                  <div className="flex items-center gap-1 text-[10px] text-muted-foreground/70 pt-0.5">
                    <Clock className="h-3 w-3" /> 1h ago (Simulated)
                  </div>
                </div>
              </div>
            </div>
            <div className="border-t p-2 text-center bg-muted/20">
              <Link
                href="/workflow-logs"
                className="text-[11px] font-medium text-primary hover:underline flex items-center justify-center gap-1"
              >
                View sample execution traces in Workflow Logs
                <ExternalLink className="h-3 w-3" />
              </Link>
            </div>
          </DropdownMenuContent>
        </DropdownMenu>

        <div className="h-5 w-px bg-border/80 hidden sm:block" />

        {/* User Profile & Theme Menu */}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              className="relative h-9 w-9 rounded-full p-0 ring-offset-background hover:ring-2 hover:ring-primary/40 focus-visible:ring-2 focus-visible:ring-primary"
              aria-label="User account menu"
            >
              <Avatar className="h-8 w-8">
                <AvatarFallback className="bg-primary/10 text-primary text-xs font-semibold">
                  {userInitials}
                </AvatarFallback>
              </Avatar>
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-60">
            <DropdownMenuLabel className="font-normal p-3">
              <div className="flex flex-col space-y-1.5">
                <div className="flex items-center justify-between">
                  <p className="text-xs font-semibold text-foreground leading-none truncate max-w-[140px]">
                    {displayName}
                  </p>
                  <Badge variant="outline" className="text-[10px] uppercase font-mono">
                    {displayRole}
                  </Badge>
                </div>
                {displayEmail && (
                  <p className="text-[11px] leading-none text-muted-foreground truncate">
                    {displayEmail}
                  </p>
                )}
              </div>
            </DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuGroup>
              <DropdownMenuItem asChild>
                <Link
                  href="/profile"
                  className="flex items-center gap-2 cursor-pointer text-xs"
                >
                  <UserCircle className="h-4 w-4 text-muted-foreground" />
                  <span>Profile & Team</span>
                </Link>
              </DropdownMenuItem>
              <DropdownMenuItem asChild>
                <Link
                  href="/settings"
                  className="flex items-center gap-2 cursor-pointer text-xs"
                >
                  <Settings className="h-4 w-4 text-muted-foreground" />
                  <span>Settings</span>
                </Link>
              </DropdownMenuItem>
            </DropdownMenuGroup>
            <DropdownMenuSeparator />

            {/* Theme switcher */}
            {mounted && (
              <DropdownMenuSub>
                <DropdownMenuSubTrigger className="flex items-center gap-2 text-xs">
                  {theme === 'dark' ? (
                    <Moon className="h-4 w-4 text-muted-foreground" />
                  ) : theme === 'light' ? (
                    <Sun className="h-4 w-4 text-muted-foreground" />
                  ) : (
                    <Laptop className="h-4 w-4 text-muted-foreground" />
                  )}
                  <span>Appearance</span>
                </DropdownMenuSubTrigger>
                <DropdownMenuPortal>
                  <DropdownMenuSubContent className="text-xs">
                    <DropdownMenuItem
                      onClick={() => setTheme('light')}
                      className="flex items-center justify-between cursor-pointer"
                    >
                      <div className="flex items-center gap-2">
                        <Sun className="h-3.5 w-3.5" />
                        <span>Light</span>
                      </div>
                      {theme === 'light' && <Check className="h-3.5 w-3.5 text-primary" />}
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      onClick={() => setTheme('dark')}
                      className="flex items-center justify-between cursor-pointer"
                    >
                      <div className="flex items-center gap-2">
                        <Moon className="h-3.5 w-3.5" />
                        <span>Dark</span>
                      </div>
                      {theme === 'dark' && <Check className="h-3.5 w-3.5 text-primary" />}
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      onClick={() => setTheme('system')}
                      className="flex items-center justify-between cursor-pointer"
                    >
                      <div className="flex items-center gap-2">
                        <Laptop className="h-3.5 w-3.5" />
                        <span>System</span>
                      </div>
                      {theme === 'system' && <Check className="h-3.5 w-3.5 text-primary" />}
                    </DropdownMenuItem>
                  </DropdownMenuSubContent>
                </DropdownMenuPortal>
              </DropdownMenuSub>
            )}

            <DropdownMenuSeparator />
            <DropdownMenuItem
              onClick={handleSignOut}
              disabled={isSigningOut}
              className="flex items-center gap-2 text-xs text-destructive focus:text-destructive cursor-pointer"
            >
              {isSigningOut ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  <span>Signing out...</span>
                </>
              ) : (
                <>
                  <LogOut className="h-4 w-4" />
                  <span>Sign out</span>
                </>
              )}
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </header>
  );
}
