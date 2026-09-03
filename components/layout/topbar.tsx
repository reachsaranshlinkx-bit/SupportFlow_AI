'use client';

import { useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import {
  Search,
  Bell,
  Menu,
  Sparkles,
  X,
  Settings,
  UserCircle,
  LayoutDashboard,
  Bot,
  BookOpen,
  Ticket,
  MessagesSquare,
  BarChart3,
  Workflow,
  type LucideIcon,
} from 'lucide-react';

import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '@/components/ui/sheet';
import { navItems, secondaryNavItems } from '@/lib/nav';

const iconMap: Record<string, LucideIcon> = {
  LayoutDashboard,
  Bot,
  BookOpen,
  Ticket,
  MessagesSquare,
  BarChart3,
  Workflow,
  Settings,
  UserCircle,
};

const pageTitles: Record<string, string> = {
  '/': 'Dashboard',
  '/chat': 'AI Chat',
  '/knowledge-base': 'Knowledge Base',
  '/tickets': 'Tickets',
  '/conversations': 'Conversations',
  '/analytics': 'Analytics',
  '/workflow-logs': 'Workflow Logs',
  '/settings': 'Settings',
  '/profile': 'Profile',
};

export function Topbar() {
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);
  const pageTitle = pageTitles[pathname] ?? 'SupportFlow AI';

  const renderMobileItem = (item: (typeof navItems)[number]) => {
    const Icon = iconMap[item.icon];
    const active = pathname === item.href;
    return (
      <Link
        key={item.href}
        href={item.href}
        onClick={() => setMobileOpen(false)}
        className={cn(
          'flex items-center gap-3 rounded-md px-3 py-2.5 text-sm font-medium transition-colors',
          active
            ? 'bg-primary/10 text-primary'
            : 'text-muted-foreground hover:bg-accent hover:text-foreground'
        )}
      >
        <Icon className="h-5 w-5" />
        {item.label}
      </Link>
    );
  };

  return (
    <header className="sticky top-0 z-30 flex h-16 items-center gap-3 border-b bg-background/80 px-4 backdrop-blur-lg md:px-6">
      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <SheetTrigger asChild>
          <Button
            variant="ghost"
            size="icon"
            className="md:hidden"
            aria-label="Open menu"
          >
            <Menu className="h-5 w-5" />
          </Button>
        </SheetTrigger>
        <SheetContent side="left" className="w-72 p-0">
          <SheetHeader className="h-16 flex-row items-center justify-start border-b px-4 space-y-0">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary text-primary-foreground">
              <Sparkles className="h-5 w-5" />
            </div>
            <SheetTitle className="ml-2.5">SupportFlow</SheetTitle>
          </SheetHeader>
          <div className="p-4 space-y-6">
            <nav className="flex flex-col gap-1">
              {navItems.map(renderMobileItem)}
            </nav>
            <div className="flex flex-col gap-1 border-t pt-4">
              {secondaryNavItems.map((item) => {
                const Icon = iconMap[item.icon];
                const active = pathname === item.href;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    onClick={() => setMobileOpen(false)}
                    className={cn(
                      'flex items-center gap-3 rounded-md px-3 py-2.5 text-sm font-medium transition-colors',
                      active
                        ? 'bg-primary/10 text-primary'
                        : 'text-muted-foreground hover:bg-accent hover:text-foreground'
                    )}
                  >
                    <Icon className="h-5 w-5" />
                    {item.label}
                  </Link>
                );
              })}
            </div>
          </div>
        </SheetContent>
      </Sheet>

      <div className="flex items-center gap-2 md:gap-3">
        <h1 className="text-base font-semibold tracking-tight md:text-lg">
          {pageTitle}
        </h1>
        <Badge
          variant="secondary"
          className="hidden sm:inline-flex bg-primary/10 text-primary border-primary/20"
        >
          <span className="mr-1 h-1.5 w-1.5 rounded-full bg-primary animate-pulse" />
          AI Online
        </Badge>
      </div>

      <div className="ml-auto flex items-center gap-2 md:gap-3">
        <div className="relative hidden lg:block">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            placeholder="Search anything..."
            className="h-9 w-56 pl-9 pr-12 text-sm bg-muted/50 border-transparent focus-visible:bg-background"
          />
          <kbd className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 select-none rounded border bg-muted px-1.5 py-0.5 text-[10px] font-mono font-medium text-muted-foreground">
            ⌘K
          </kbd>
        </div>

        <Button
          variant="ghost"
          size="icon"
          className="relative"
          aria-label="Notifications"
        >
          <Bell className="h-[18px] w-[18px]" />
          <span className="absolute right-2 top-2 h-2 w-2 rounded-full bg-destructive ring-2 ring-background" />
        </Button>

        <div className="h-6 w-px bg-border hidden md:block" />

        <Link href="/profile">
          <Avatar className="h-8 w-8 ring-2 ring-transparent transition-all hover:ring-primary/30 cursor-pointer">
            <AvatarFallback className="bg-primary/10 text-primary text-xs font-semibold">
              AK
            </AvatarFallback>
          </Avatar>
        </Link>
      </div>
    </header>
  );
}
