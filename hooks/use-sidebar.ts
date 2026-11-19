'use client';

import { useState, useEffect } from 'react';

export function useSidebarState() {
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    const stored = localStorage.getItem('sf-sidebar-collapsed');
    if (stored === 'true') {
      queueMicrotask(() => setCollapsed(true));
    }
  }, []);

  useEffect(() => {
    localStorage.setItem('sf-sidebar-collapsed', String(collapsed));
  }, [collapsed]);

  const toggle = () => setCollapsed((c) => !c);

  return { collapsed, mobileOpen, setMobileOpen, toggle };
}
