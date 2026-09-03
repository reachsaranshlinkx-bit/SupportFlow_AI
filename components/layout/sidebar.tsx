'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import {
  LayoutDashboard,
  Bot,
  BookOpen,
  Ticket,
  MessagesSquare,
  BarChart3,
  Workflow,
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

interface SidebarProps {
  collapsed: boolean;
  onToggle: () => void;
}

export function Sidebar({ collapsed, onToggle }: SidebarProps) {
  const pathname = usePathname();

  const renderItem = (item: (typeof navItems)[number]) => {
    const Icon = iconMap[item.icon];
    const active = pathname === item.href;
    return (
      <Link
        key={item.href}
        href={item.href}
        title={collapsed ? item.label : undefined}
        className={cn(
          'group flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium transition-all duration-200',
          active
            ? 'bg-primary/10 text-primary'
            : 'text-muted-foreground hover:bg-accent hover:text-foreground'
        )}
      >
        <Icon
          className={cn(
            'h-[18px] w-[18px] shrink-0 transition-transform group-hover:scale-110',
            active ? 'text-primary' : ''
          )}
        />
        <span
          className={cn(
            'truncate transition-all duration-200',
            collapsed ? 'w-0 opacity-0' : 'w-auto opacity-100'
          )}
        >
          {item.label}
        </span>
      </Link>
    );
  };

  return (
    <aside
      className={cn(
        'hidden md:flex flex-col border-r bg-card/50 backdrop-blur-sm transition-all duration-300 ease-in-out',
        collapsed ? 'w-[68px]' : 'w-[240px]'
      )}
    >
      <div className="flex h-16 items-center justify-between px-4 border-b">
        <Link href="/" className="flex items-center gap-2.5 overflow-hidden">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-sm">
            <Sparkles className="h-5 w-5" />
          </div>
          <span
            className={cn(
              'font-semibold tracking-tight whitespace-nowrap transition-all duration-200',
              collapsed ? 'w-0 opacity-0' : 'w-auto opacity-100'
            )}
          >
            SupportFlow
          </span>
        </Link>
      </div>

      <ScrollArea className="flex-1 px-3 py-4">
        <nav className="flex flex-col gap-1">{navItems.map(renderItem)}</nav>

        <Separator className="my-4" />

        <div className="flex flex-col gap-1">
          {secondaryNavItems.map((item) => {
            const Icon = iconMap[item.icon];
            const active = pathname === item.href;
            return (
              <Link
                key={item.href}
                href={item.href}
                title={collapsed ? item.label : undefined}
                className={cn(
                  'group flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium transition-all duration-200',
                  active
                    ? 'bg-primary/10 text-primary'
                    : 'text-muted-foreground hover:bg-accent hover:text-foreground'
                )}
              >
                <Icon className="h-[18px] w-[18px] shrink-0 transition-transform group-hover:scale-110" />
                <span
                  className={cn(
                    'truncate transition-all duration-200',
                    collapsed ? 'w-0 opacity-0' : 'w-auto opacity-100'
                  )}
                >
                  {item.label}
                </span>
              </Link>
            );
          })}
        </div>
      </ScrollArea>

      <div className="border-t p-3">
        <Button
          variant="ghost"
          size="sm"
          onClick={onToggle}
          className="w-full justify-center text-muted-foreground hover:text-foreground"
        >
          <ChevronLeft
            className={cn(
              'h-4 w-4 transition-transform duration-300',
              collapsed && 'rotate-180'
            )}
          />
          {!collapsed && <span className="ml-2">Collapse</span>}
        </Button>
      </div>
    </aside>
  );
}
