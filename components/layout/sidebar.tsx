'use client';

import * as React from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import {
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
  ChevronLeft,
  Sparkles,
  type LucideIcon,
} from 'lucide-react';

import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { ScrollArea } from '@/components/ui/scroll-area';
import { Separator } from '@/components/ui/separator';
import { Badge } from '@/components/ui/badge';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip';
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

interface SidebarProps {
  collapsed: boolean;
  onToggle: () => void;
}

export function Sidebar({ collapsed, onToggle }: SidebarProps) {
  const pathname = usePathname();

  const isItemActive = (href: string) => {
    if (href === '/dashboard') {
      return pathname === '/dashboard' || pathname === '/';
    }
    return pathname === href || pathname.startsWith(`${href}/`);
  };

  const renderBadge = (item: NavItem) => {
    if (!item.badge) return null;

    let badgeClass = 'bg-muted text-muted-foreground border-transparent';
    if (item.badgeVariant === 'warning') {
      badgeClass = 'bg-warning/15 text-warning border-warning/30 font-semibold';
    } else if (item.badgeVariant === 'ai') {
      badgeClass = 'bg-ai/15 text-ai border-ai/30 font-semibold';
    } else if (item.badgeVariant === 'default') {
      badgeClass = 'bg-primary/15 text-primary border-primary/30 font-semibold';
    }

    return (
      <Badge
        variant="outline"
        className={cn(
          'ml-auto text-[11px] h-5 px-1.5 py-0 leading-none shrink-0 font-medium',
          badgeClass
        )}
      >
        {item.badge}
      </Badge>
    );
  };

  const renderNavItem = (item: NavItem) => {
    const Icon = iconMap[item.icon] || Sparkles;
    const active = isItemActive(item.href);

    const linkContent = (
      <Link
        href={item.href}
        className={cn(
          'group relative flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-all duration-150',
          active
            ? 'bg-primary/10 text-primary font-semibold'
            : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground'
        )}
      >
        {/* Active indicator bar */}
        {active && (
          <span
            className="absolute left-0 top-1.5 bottom-1.5 w-1 rounded-r-full bg-primary"
            aria-hidden="true"
          />
        )}

        <Icon
          className={cn(
            'h-4 w-4 shrink-0 transition-transform duration-150 group-hover:scale-105',
            active ? 'text-primary' : 'text-muted-foreground group-hover:text-foreground'
          )}
        />

        {!collapsed && (
          <>
            <span className="truncate">{item.label}</span>
            {renderBadge(item)}
          </>
        )}

        {/* Small notification dot in collapsed mode if badge exists */}
        {collapsed && item.badge && (
          <span
            className={cn(
              'absolute top-1.5 right-1.5 h-2 w-2 rounded-full ring-2 ring-card',
              item.badgeVariant === 'warning'
                ? 'bg-warning'
                : item.badgeVariant === 'ai'
                  ? 'bg-ai'
                  : 'bg-primary'
            )}
            aria-hidden="true"
          />
        )}
      </Link>
    );

    if (collapsed) {
      return (
        <Tooltip key={item.href} delayDuration={50}>
          <TooltipTrigger asChild>{linkContent}</TooltipTrigger>
          <TooltipContent side="right" className="flex items-center gap-2">
            <span>{item.label}</span>
            {item.badge && (
              <Badge variant="secondary" className="text-[10px] h-4 px-1 leading-none">
                {item.badge}
              </Badge>
            )}
          </TooltipContent>
        </Tooltip>
      );
    }

    return <div key={item.href}>{linkContent}</div>;
  };

  return (
    <TooltipProvider>
      <aside
        className={cn(
          'hidden md:flex flex-col border-r bg-card/60 backdrop-blur-md transition-all duration-300 ease-in-out select-none',
          collapsed ? 'w-[68px]' : 'w-[256px]'
        )}
      >
        {/* Brand header */}
        <div className="flex h-16 items-center px-4 border-b">
          <Link
            href="/dashboard"
            className="flex items-center gap-2.5 overflow-hidden group focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary rounded-lg p-1"
          >
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-primary via-primary to-ai text-white shadow-sm ring-1 ring-white/20 transition-transform duration-200 group-hover:scale-105">
              <Sparkles className="h-5 w-5" />
            </div>
            {!collapsed && (
              <div className="flex items-center gap-1.5 truncate">
                <span className="font-semibold text-base tracking-tight text-foreground">
                  SupportFlow
                </span>
                <span className="rounded bg-primary/10 px-1.5 py-0.5 text-[10px] font-bold text-primary tracking-wide">
                  AI
                </span>
              </div>
            )}
          </Link>
        </div>

        {/* Navigation list */}
        <ScrollArea className="flex-1 px-3 py-4">
          <nav className="flex flex-col gap-6">
            {navSections.map((section, idx) => (
              <div key={section.title} className="flex flex-col gap-1">
                {!collapsed ? (
                  <div className="px-3 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground/70">
                    {section.title}
                  </div>
                ) : idx > 0 ? (
                  <Separator className="my-2" />
                ) : null}

                <div className="flex flex-col gap-0.5">
                  {section.items.map(renderNavItem)}
                </div>
              </div>
            ))}
          </nav>
        </ScrollArea>

        {/* Footer with collapse toggle */}
        <div className="border-t p-3 bg-muted/20">
          <Button
            variant="ghost"
            size="sm"
            onClick={onToggle}
            className="w-full justify-center text-muted-foreground hover:text-foreground hover:bg-accent/60"
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          >
            <ChevronLeft
              className={cn(
                'h-4 w-4 transition-transform duration-300',
                collapsed && 'rotate-180'
              )}
            />
            {!collapsed && <span className="ml-2 text-xs font-medium">Collapse</span>}
          </Button>
        </div>
      </aside>
    </TooltipProvider>
  );
}
