'use client';

import React, {
  createContext,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';

import {
  getMe,
  login as apiLogin,
  logout as apiLogout,
  refreshSession,
} from '../api/auth';
import { ApiError } from '../api/client';
import { clearAccessToken, onAccessTokenChange } from '../api/token';
import type { UserProfileResponse, UserWorkspaceMembershipSummary } from '../types/auth';
import { getActiveWorkspaces, resolveActiveWorkspace } from './workspace-utils';

export const AUTH_SYNC_CHANNEL_NAME = 'supportflow_auth_sync';

export type AuthStatus = 'loading' | 'authenticated' | 'unauthenticated' | 'error';

export interface AuthContextValue {
  user: UserProfileResponse | null;
  status: AuthStatus;
  isAuthenticated: boolean;
  isLoading: boolean;
  error: string | null;
  activeWorkspace: UserWorkspaceMembershipSummary | null;
  selectWorkspace: (workspaceId: string) => boolean;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
  refreshProfile: () => Promise<void>;
}

export const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<UserProfileResponse | null>(null);
  const [selectedWorkspaceId, setSelectedWorkspaceId] = useState<string | null>(null);
  const [status, setStatus] = useState<AuthStatus>('loading');
  const [error, setError] = useState<string | null>(null);

  const isMountedRef = useRef<boolean>(true);
  const authOperationIdRef = useRef<number>(0);
  const refreshTimerRef = useRef<NodeJS.Timeout | number | null>(null);
  const isRefreshingRef = useRef<boolean>(false);
  const broadcastChannelRef = useRef<BroadcastChannel | null>(null);

  // Tracks token issuance and lifetime to evaluate expiry on visibilitychange/focus
  const tokenIssuedAtRef = useRef<number>(0);
  const tokenExpiresInRef = useRef<number>(0);

  const clearRefreshTimer = useCallback(() => {
    if (refreshTimerRef.current !== null) {
      clearTimeout(refreshTimerRef.current);
      refreshTimerRef.current = null;
    }
  }, []);

  const broadcastEvent = useCallback((event: { type: string }) => {
    try {
      if (typeof BroadcastChannel !== 'undefined') {
        if (!broadcastChannelRef.current) {
          broadcastChannelRef.current = new BroadcastChannel(AUTH_SYNC_CHANNEL_NAME);
        }
        broadcastChannelRef.current.postMessage(event);
      }
    } catch {
      // Gracefully handle environments where BroadcastChannel is blocked or restricted
    }
  }, []);

  // Forward declaration for scheduleProactiveRefresh so it can invoke performRefresh
  const performRefreshRef = useRef<() => Promise<void>>(async () => {});

  const scheduleProactiveRefresh = useCallback(
    (expiresInSeconds: number) => {
      clearRefreshTimer();

      tokenIssuedAtRef.current = Date.now();
      tokenExpiresInRef.current = expiresInSeconds;

      // Recommended formula: refreshAt = tokenIssuedAt + expires_in * 1000 - 120000 (2 minutes before expiry)
      const leadTimeMs = 120_000;
      const totalLifetimeMs = expiresInSeconds * 1000;
      const delayMs = Math.max(totalLifetimeMs - leadTimeMs, 10_000);

      refreshTimerRef.current = setTimeout(async () => {
        if (!isMountedRef.current) return;
        try {
          await performRefreshRef.current();
        } catch {
          // performRefresh handles state cleanup and error mapping internally
        }
      }, delayMs);
    },
    [clearRefreshTimer]
  );

  const performRefresh = useCallback(async (): Promise<void> => {
    if (isRefreshingRef.current) {
      return;
    }
    isRefreshingRef.current = true;
    const opId = ++authOperationIdRef.current;

    try {
      const refreshResponse = await refreshSession();
      if (!isMountedRef.current || opId !== authOperationIdRef.current) return;

      scheduleProactiveRefresh(refreshResponse.expires_in);
    } catch (err) {
      if (!isMountedRef.current || opId !== authOperationIdRef.current) return;

      clearRefreshTimer();
      clearAccessToken();
      setUser(null);

      if (err instanceof ApiError) {
        if (err.status === 401 || err.status === 403) {
          setStatus('unauthenticated');
          setError(null);
          return;
        }
        if (err.status === 0 || err.status >= 500) {
          setStatus('error');
          setError(err.message || 'Network error during session refresh');
          return;
        }
      } else if (err instanceof Error && err.message.includes('CSRF token is missing')) {
        setStatus('unauthenticated');
        setError(null);
        return;
      }

      setStatus('error');
      setError(err instanceof Error ? err.message : 'Session refresh failed');
      throw err;
    } finally {
      isRefreshingRef.current = false;
    }
  }, [clearRefreshTimer, scheduleProactiveRefresh]);

  useEffect(() => {
    performRefreshRef.current = performRefresh;
  }, [performRefresh]);

  // Derive active workspace in-memory from user.workspaces and selectedWorkspaceId
  const activeWorkspace = useMemo<UserWorkspaceMembershipSummary | null>(() => {
    return resolveActiveWorkspace(user?.workspaces, selectedWorkspaceId);
  }, [user?.workspaces, selectedWorkspaceId]);

  const selectWorkspace = useCallback(
    (workspaceId: string): boolean => {
      const activeWorkspaces = getActiveWorkspaces(user?.workspaces);
      const target = activeWorkspaces.find((ws) => ws.workspace_id === workspaceId);
      if (target) {
        setSelectedWorkspaceId(target.workspace_id);
        return true;
      }
      return false;
    },
    [user?.workspaces]
  );

  const login = useCallback(
    async (email: string, password: string): Promise<void> => {
      const opId = ++authOperationIdRef.current;
      clearRefreshTimer();
      setError(null);

      try {
        const loginResponse = await apiLogin({ email, password });
        if (!isMountedRef.current || opId !== authOperationIdRef.current) return;

        const profile = await getMe();
        if (!isMountedRef.current || opId !== authOperationIdRef.current) return;

        setUser(profile);
        setStatus('authenticated');
        setError(null);

        scheduleProactiveRefresh(loginResponse.expires_in);
      } catch (err) {
        if (!isMountedRef.current || opId !== authOperationIdRef.current) return;

        clearAccessToken();
        setUser(null);
        setSelectedWorkspaceId(null);
        setStatus('unauthenticated');

        const message = err instanceof Error ? err.message : 'Login failed';
        setError(message);
        throw err;
      }
    },
    [clearRefreshTimer, scheduleProactiveRefresh]
  );

  const logout = useCallback(async (): Promise<void> => {
    authOperationIdRef.current += 1;
    clearRefreshTimer();

    // 1. Immediately clean up local authenticated UI state
    setUser(null);
    setSelectedWorkspaceId(null);
    setStatus('unauthenticated');
    setError(null);

    // 2. Broadcast non-sensitive logout event to other open tabs
    broadcastEvent({ type: 'LOGOUT' });

    // 3. Dispatch server logout request and always purge in-memory token
    try {
      await apiLogout();
    } finally {
      clearAccessToken();
    }
  }, [clearRefreshTimer, broadcastEvent]);

  // Track component mount status
  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      clearRefreshTimer();
    };
  }, [clearRefreshTimer]);

  // Session bootstrap on mount (Strict-Mode-safe via effect cleanup + sharedRefreshPromise mutex)
  useEffect(() => {
    const opId = ++authOperationIdRef.current;
    let isEffectActive = true;

    const bootstrap = async () => {
      try {
        const refreshResponse = await refreshSession();
        if (!isEffectActive || !isMountedRef.current || opId !== authOperationIdRef.current) {
          return;
        }

        const profile = await getMe();
        if (!isEffectActive || !isMountedRef.current || opId !== authOperationIdRef.current) {
          return;
        }

        setUser(profile);
        setStatus('authenticated');
        setError(null);

        scheduleProactiveRefresh(refreshResponse.expires_in);
      } catch (err) {
        if (!isEffectActive || !isMountedRef.current || opId !== authOperationIdRef.current) {
          return;
        }

        clearRefreshTimer();
        clearAccessToken();
        setUser(null);

        if (err instanceof ApiError) {
          // Expected unauthenticated states: expired cookie (401), invalid origin/CSRF (403)
          if (err.status === 401 || err.status === 403) {
            setStatus('unauthenticated');
            setError(null);
            return;
          }
          // Transient network failure (0) or backend server error (5xx)
          if (err.status === 0 || err.status >= 500) {
            setStatus('error');
            setError(err.message || 'Unable to connect to authentication server');
            return;
          }
        } else if (err instanceof Error && err.message.includes('CSRF token is missing')) {
          setStatus('unauthenticated');
          setError(null);
          return;
        }

        // Generic error fallback
        setStatus('error');
        setError(err instanceof Error ? err.message : 'Session initialization failed');
      }
    };

    bootstrap();

    return () => {
      isEffectActive = false;
    };
  }, [clearRefreshTimer, scheduleProactiveRefresh]);

  // Subscribe to external token changes (e.g. fatal 401 purge in API client)
  useEffect(() => {
    const unsubscribe = onAccessTokenChange((token) => {
      if (!token && status === 'authenticated' && isMountedRef.current) {
        clearRefreshTimer();
        setUser(null);
        setStatus('unauthenticated');
      }
    });

    return unsubscribe;
  }, [status, clearRefreshTimer]);

  // Cross-tab logout listener via BroadcastChannel
  useEffect(() => {
    if (typeof BroadcastChannel === 'undefined') return;

    let channel: BroadcastChannel | null = null;
    try {
      channel = new BroadcastChannel(AUTH_SYNC_CHANNEL_NAME);
      broadcastChannelRef.current = channel;

      channel.onmessage = (event: MessageEvent) => {
        if (!isMountedRef.current) return;

        if (event.data?.type === 'LOGOUT') {
          authOperationIdRef.current += 1;
          clearRefreshTimer();
          clearAccessToken();
          setUser(null);
          setStatus('unauthenticated');
          setError(null);
        }
      };
    } catch {
      // Fallback
    }

    return () => {
      if (channel) {
        channel.close();
        if (broadcastChannelRef.current === channel) {
          broadcastChannelRef.current = null;
        }
      }
    };
  }, [clearRefreshTimer]);

  // Window visibility change and focus listener for token freshness check
  useEffect(() => {
    if (typeof window === 'undefined') return;

    const checkTokenNearExpiry = () => {
      if (status !== 'authenticated' || !user || tokenExpiresInRef.current <= 0) {
        return;
      }

      const elapsedMs = Date.now() - tokenIssuedAtRef.current;
      const totalLifetimeMs = tokenExpiresInRef.current * 1000;
      const remainingMs = totalLifetimeMs - elapsedMs;

      // If token expires in less than 2 minutes (120s), proactively refresh
      if (remainingMs <= 120_000) {
        performRefresh().catch(() => {});
      }
    };

    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        checkTokenNearExpiry();
      }
    };

    const handleFocus = () => {
      checkTokenNearExpiry();
    };

    window.addEventListener('visibilitychange', handleVisibilityChange);
    window.addEventListener('focus', handleFocus);

    return () => {
      window.removeEventListener('visibilitychange', handleVisibilityChange);
      window.removeEventListener('focus', handleFocus);
    };
  }, [status, user, performRefresh]);

  const refreshProfile = useCallback(async () => {
    const opId = authOperationIdRef.current;
    const profile = await getMe();
    if (!isMountedRef.current || authOperationIdRef.current !== opId) {
      return;
    }
    setUser(profile);
  }, []);

  const contextValue = useMemo<AuthContextValue>(() => {
    const isAuthenticated = status === 'authenticated' && user !== null;
    const isLoading = status === 'loading';

    return {
      user,
      status,
      isAuthenticated,
      isLoading,
      error,
      activeWorkspace,
      selectWorkspace,
      login,
      logout,
      refresh: performRefresh,
      refreshProfile,
    };
  }, [
    user,
    status,
    error,
    activeWorkspace,
    selectWorkspace,
    login,
    logout,
    performRefresh,
    refreshProfile,
  ]);

  return (
    <AuthContext.Provider value={contextValue}>
      {children}
    </AuthContext.Provider>
  );
}
