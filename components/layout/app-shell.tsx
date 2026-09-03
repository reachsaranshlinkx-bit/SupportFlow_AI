'use client';

import { Sidebar } from '@/components/layout/sidebar';
import { Topbar } from '@/components/layout/topbar';
import { useSidebarState } from '@/hooks/use-sidebar';

export function AppShell({ children }: { children: React.ReactNode }) {
  const { collapsed, toggle } = useSidebarState();

  return (
    <div className="flex h-screen overflow-hidden bg-muted/20">
      <Sidebar collapsed={collapsed} onToggle={toggle} />
      <div className="flex flex-1 flex-col overflow-hidden">
        <Topbar />
        <main className="flex-1 overflow-y-auto scrollbar-thin">
          <div className="mx-auto max-w-7xl px-4 py-6 md:px-6 md:py-8">
            {children}
          </div>
        </main>
      </div>
    </div>
  );
}
