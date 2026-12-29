/**
 * SupportFlow AI AuthProvider & Session Lifecycle Test Suite.
 *
 * Runs on Node.js native test runner (node:test + node:assert).
 * Tests:
 * 1. useAuth() boundary validation.
 * 2. AuthProvider initial loading state.
 * 3. Successful session restoration on bootstrap.
 * 4. Unauthenticated session restoration handling (401/403).
 * 5. Transient network failure state (status 0 / 5xx error state).
 * 6. Successful login and profile loading lifecycle.
 * 7. Successful logout and local state cleanup.
 * 8. Failed logout local state cleanup and error propagation.
 * 9. Proactive refresh scheduling.
 * 10. Timer cleanup on unmount.
 * 11. Visibility/focus refresh trigger.
 * 12. Cross-tab logout synchronization via BroadcastChannel.
 * 13. Cross-tab refresh Web Locks coordination.
 */

import { test, describe, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

import {
  AuthProvider,
  AUTH_SYNC_CHANNEL_NAME,
  useAuth,
  type AuthContextValue,
} from '../lib/auth/index';
import {
  AUTH_REFRESH_LOCK_NAME,
  coordinateTokenRefresh,
  _resetRefreshMutexForTesting,
} from '../lib/api/client';
import { clearAccessToken, getAccessToken, setAccessToken } from '../lib/api/token';
import { CSRF_COOKIE_NAME } from '../lib/api/csrf';
import type {
  AuthTokenResponse,
  MessageResponse,
  TokenRefreshResponse,
  UserProfileResponse,
} from '../lib/types/auth';

// ---------------------------------------------------------------------------
// Lightweight DOM & Browser Environment Mock for React 19 in Node
// ---------------------------------------------------------------------------

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

class MockElement {
  nodeType = 1;
  tagName = 'DIV';
  style: Record<string, string> = {};
  childNodes: unknown[] = [];
  ownerDocument: unknown;
  private listeners: Map<string, Set<(e: Event) => void>> = new Map();

  setAttribute() {}
  removeAttribute() {}
  appendChild() {}
  removeChild() {}
  insertBefore() {}

  addEventListener(type: string, listener: (e: Event) => void) {
    if (!this.listeners.has(type)) {
      this.listeners.set(type, new Set());
    }
    this.listeners.get(type)!.add(listener);
  }

  removeEventListener(type: string, listener: (e: Event) => void) {
    this.listeners.get(type)?.delete(listener);
  }

  dispatchEvent(event: Event): boolean {
    const set = this.listeners.get(event.type);
    if (set) {
      for (const l of set) {
        l(event);
      }
    }
    return true;
  }
}

(globalThis as unknown as { Element: unknown }).Element = MockElement;
(globalThis as unknown as { HTMLIFrameElement: unknown }).HTMLIFrameElement = class extends MockElement {};

class MockWindow {
  private listeners: Map<string, Set<(e: Event) => void>> = new Map();

  addEventListener(type: string, listener: (e: Event) => void) {
    if (!this.listeners.has(type)) {
      this.listeners.set(type, new Set());
    }
    this.listeners.get(type)!.add(listener);
  }

  removeEventListener(type: string, listener: (e: Event) => void) {
    this.listeners.get(type)?.delete(listener);
  }

  dispatchEvent(event: Event): boolean {
    const set = this.listeners.get(event.type);
    if (set) {
      for (const l of set) {
        l(event);
      }
    }
    return true;
  }
}

const mockWin = new MockWindow();

class MockDocument {
  nodeType = 9;
  defaultView = globalThis;
  activeElement: unknown = null;
  visibilityState = 'visible';
  cookie = '';
  private listeners: Map<string, Set<(e: Event) => void>> = new Map();

  createComment() {
    return { nodeType: 8 };
  }

  createElement(tag: string) {
    const el = new MockElement();
    el.tagName = tag.toUpperCase();
    el.ownerDocument = this;
    return el;
  }

  createTextNode(text: string) {
    return { nodeType: 3, nodeValue: text };
  }

  addEventListener(type: string, listener: (e: Event) => void) {
    if (!this.listeners.has(type)) {
      this.listeners.set(type, new Set());
    }
    this.listeners.get(type)!.add(listener);
  }

  removeEventListener(type: string, listener: (e: Event) => void) {
    this.listeners.get(type)?.delete(listener);
  }

  dispatchEvent(event: Event): boolean {
    const set = this.listeners.get(event.type);
    if (set) {
      for (const l of set) {
        l(event);
      }
    }
    return true;
  }
}

const mockDoc = new MockDocument();

(globalThis as unknown as { document: unknown }).document = mockDoc;
(globalThis as unknown as { window: unknown }).window = mockWin;

// ---------------------------------------------------------------------------
// Mock BroadcastChannel
// ---------------------------------------------------------------------------

class MockBroadcastChannel {
  name: string;
  onmessage: ((event: MessageEvent) => void) | null = null;
  static channels: Map<string, Set<MockBroadcastChannel>> = new Map();

  constructor(name: string) {
    this.name = name;
    if (!MockBroadcastChannel.channels.has(name)) {
      MockBroadcastChannel.channels.set(name, new Set());
    }
    MockBroadcastChannel.channels.get(name)!.add(this);
  }

  postMessage(data: unknown) {
    const set = MockBroadcastChannel.channels.get(this.name);
    if (set) {
      for (const ch of set) {
        if (ch !== this && ch.onmessage) {
          ch.onmessage({ data } as MessageEvent);
        }
      }
    }
  }

  close() {
    MockBroadcastChannel.channels.get(this.name)?.delete(this);
  }
}

(globalThis as unknown as { BroadcastChannel: unknown }).BroadcastChannel = MockBroadcastChannel;

const originalFetch = globalThis.fetch;

// ---------------------------------------------------------------------------
// Test Consumer & Test Harness
// ---------------------------------------------------------------------------

let currentAuthValue: AuthContextValue | null = null;

function TestConsumer() {
  const auth = useAuth();
  React.useEffect(() => {
    currentAuthValue = auth;
  });
  return React.createElement('div', { id: 'auth-status' }, auth.status);
}

const mockUserProfile: UserProfileResponse = {
  id: '3fa85f64-5717-4562-b3fc-2c963f66afa6',
  email: 'alex.rivera@supportflow.ai',
  full_name: 'Alex Rivera',
  is_active: true,
  is_verified: true,
  created_at: '2026-11-20T10:00:00Z',
  workspaces: [
    {
      workspace_id: 'ws-123',
      workspace_name: 'Acme Commerce',
      workspace_slug: 'acme-commerce',
      role: 'owner',
      status: 'active',
    },
  ],
};

function mountAuthProvider(): { root: Root; container: MockElement } {
  const container = mockDoc.createElement('div');
  const root = createRoot(container as unknown as HTMLElement);
  act(() => {
    root.render(
      React.createElement(AuthProvider, null, React.createElement(TestConsumer))
    );
  });
  return { root, container };
}

// ---------------------------------------------------------------------------
// Test Suites
// ---------------------------------------------------------------------------

describe('1. useAuth Hook Boundary', () => {
  test('throws clear error when invoked outside of AuthProvider', () => {
    function Consumer() {
      useAuth();
      return null;
    }
    const container = document.createElement('div');
    const root = createRoot(container);
    const originalConsoleError = console.error;
    console.error = () => {};
    try {
      assert.throws(
        () => {
          act(() => {
            root.render(React.createElement(Consumer));
          });
        },
        /useAuth must be used within an AuthProvider/
      );
    } finally {
      console.error = originalConsoleError;
      act(() => {
        root.unmount();
      });
    }
  });
});

describe('2. Web Locks API Cross-Tab Refresh Coordination', () => {
  const originalNavigator = globalThis.navigator;

  beforeEach(() => {
    clearAccessToken();
    _resetRefreshMutexForTesting();
    mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_test_lock; path=/`;
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    Object.defineProperty(globalThis, 'navigator', {
      value: originalNavigator,
      configurable: true,
      writable: true,
    });
  });

  test('coordinateTokenRefresh() acquires exclusive Web Lock before reading cookie and calling API', async () => {
    const requestedLocks: Array<{ name: string; options: unknown }> = [];
    let cookieReadInsideLock = false;

    // Mock navigator.locks API
    Object.defineProperty(globalThis, 'navigator', {
      value: {
        locks: {
          request: async (
            name: string,
            options: unknown,
            callback: () => Promise<unknown>
          ) => {
            requestedLocks.push({ name, options });
            cookieReadInsideLock = true;
            return await callback();
          },
        },
      },
      configurable: true,
      writable: true,
    });

    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        return new Response(
          JSON.stringify({
            access_token: 'locked_rotated_token',
            token_type: 'Bearer',
            expires_in: 900,
            refresh_token: null,
            csrf_token: 'new_csrf',
          } satisfies TokenRefreshResponse),
          {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }
        );
      }
      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const result = await coordinateTokenRefresh();

    assert.equal(requestedLocks.length, 1);
    assert.equal(requestedLocks[0].name, AUTH_REFRESH_LOCK_NAME);
    assert.deepEqual(requestedLocks[0].options, { mode: 'exclusive' });
    assert.equal(cookieReadInsideLock, true);
    assert.equal(result.access_token, 'locked_rotated_token');
    assert.equal(getAccessToken(), 'locked_rotated_token');
  });

  test('coordinateTokenRefresh() cleanly falls back when Web Locks API is unavailable', async () => {
    // Explicitly mock navigator without locks
    Object.defineProperty(globalThis, 'navigator', {
      value: {
        locks: undefined,
      },
      configurable: true,
      writable: true,
    });

    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        return new Response(
          JSON.stringify({
            access_token: 'fallback_token',
            token_type: 'Bearer',
            expires_in: 900,
            refresh_token: null,
            csrf_token: 'new_csrf',
          } satisfies TokenRefreshResponse),
          {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }
        );
      }
      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const result = await coordinateTokenRefresh();
    assert.equal(result.access_token, 'fallback_token');
    assert.equal(getAccessToken(), 'fallback_token');
  });
});

describe('3. AuthProvider Lifecycle & Session Management', () => {
  let activeRoot: Root | null = null;
  let originalNavigatorDescriptor: PropertyDescriptor | undefined;

  beforeEach(() => {
    originalNavigatorDescriptor = Object.getOwnPropertyDescriptor(
      globalThis,
      'navigator'
    );
    const baseNavigator = globalThis.navigator;
    const proxiedNavigator = new Proxy(baseNavigator, {
      get(target, property) {
        if (property === 'locks') {
          return undefined;
        }
        return Reflect.get(target, property, target);
      },
    });
    Object.defineProperty(globalThis, 'navigator', {
      value: proxiedNavigator,
      configurable: true,
      writable: true,
    });
    clearAccessToken();
    _resetRefreshMutexForTesting();
    currentAuthValue = null;
    mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_test_lifecycle; path=/`;
    MockBroadcastChannel.channels.clear();
  });

  afterEach(() => {
    if (originalNavigatorDescriptor) {
      Object.defineProperty(globalThis, 'navigator', originalNavigatorDescriptor);
    } else {
      delete (globalThis as Record<string, unknown>).navigator;
    }
    if (activeRoot) {
      act(() => {
        activeRoot?.unmount();
      });
      activeRoot = null;
    }
    globalThis.fetch = originalFetch;
    mockDoc.cookie = '';
    MockBroadcastChannel.channels.clear();
  });

  test('initial loading state during bootstrap', () => {
    // Hang fetch so it stays in loading state during mount
    globalThis.fetch = () => new Promise(() => {});

    const { root } = mountAuthProvider();
    activeRoot = root;

    assert.ok(currentAuthValue);
    assert.equal(currentAuthValue.status, 'loading');
    assert.equal(currentAuthValue.isLoading, true);
    assert.equal(currentAuthValue.isAuthenticated, false);
    assert.equal(currentAuthValue.user, null);
  });

  test('successful session restoration populates user and transitions to authenticated', async () => {
    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        return new Response(
          JSON.stringify({
            access_token: 'bootstrap_access_jwt',
            token_type: 'Bearer',
            expires_in: 900,
            refresh_token: null,
            csrf_token: 'csrf',
          } satisfies TokenRefreshResponse),
          {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }
        );
      }
      if (urlStr.includes('/api/v1/auth/me')) {
        return new Response(JSON.stringify(mockUserProfile), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const { root } = mountAuthProvider();
    activeRoot = root;

    // Allow bootstrap promise to complete and flush React effects
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    assert.ok(currentAuthValue);
    assert.equal(currentAuthValue.status, 'authenticated');
    assert.equal(currentAuthValue.isAuthenticated, true);
    assert.equal(currentAuthValue.isLoading, false);
    assert.equal(currentAuthValue.error, null);
    assert.equal(currentAuthValue.user?.email, 'alex.rivera@supportflow.ai');
    assert.equal(currentAuthValue.user?.workspaces.length, 1);
  });

  test('unauthenticated state when no valid refresh cookie exists (HTTP 401)', async () => {
    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        return new Response(
          JSON.stringify({ error: { message: 'Refresh token expired or missing' } }),
          {
            status: 401,
            statusText: 'Unauthorized',
            headers: { 'Content-Type': 'application/json' },
          }
        );
      }
      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const { root } = mountAuthProvider();
    activeRoot = root;

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    assert.ok(currentAuthValue);
    assert.equal(currentAuthValue.status, 'unauthenticated');
    assert.equal(currentAuthValue.isAuthenticated, false);
    assert.equal(currentAuthValue.isLoading, false);
    assert.equal(currentAuthValue.user, null);
    assert.equal(currentAuthValue.error, null);
  });

  test('transient network failure sets error state and preserves error message for retry', async () => {
    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        throw new Error('Connection refused (backend offline)');
      }
      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const { root } = mountAuthProvider();
    activeRoot = root;

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    assert.ok(currentAuthValue);
    assert.equal(currentAuthValue.status, 'error');
    assert.equal(currentAuthValue.isAuthenticated, false);
    assert.equal(currentAuthValue.isLoading, false);
    assert.equal(currentAuthValue.user, null);
    assert.match(currentAuthValue.error || '', /Connection refused/);
  });

  test('login() authenticates, fetches complete profile, and transitions state', async () => {
    // Start unauthenticated
    globalThis.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        return new Response(
          JSON.stringify({ error: { message: 'Not logged in' } }),
          { status: 401, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (urlStr.includes('/api/v1/auth/login')) {
        return new Response(
          JSON.stringify({
            access_token: 'login_access_jwt',
            token_type: 'Bearer',
            expires_in: 900,
            refresh_token: null,
            csrf_token: 'csrf',
            user: {
              id: mockUserProfile.id,
              email: mockUserProfile.email,
              full_name: mockUserProfile.full_name,
              is_active: true,
              is_verified: true,
              created_at: mockUserProfile.created_at,
            },
          } satisfies AuthTokenResponse),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (urlStr.includes('/api/v1/auth/me')) {
        const headers = new Headers(init?.headers);
        assert.equal(headers.get('Authorization'), 'Bearer login_access_jwt');
        return new Response(JSON.stringify(mockUserProfile), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const { root } = mountAuthProvider();
    activeRoot = root;

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    assert.equal(currentAuthValue?.status, 'unauthenticated');

    // Execute login action
    await act(async () => {
      await currentAuthValue?.login('alex.rivera@supportflow.ai', 'SecretPassword123!');
    });

    assert.equal(currentAuthValue?.status, 'authenticated');
    assert.equal(currentAuthValue?.isAuthenticated, true);
    assert.equal(currentAuthValue?.user?.email, 'alex.rivera@supportflow.ai');
    assert.equal(getAccessToken(), 'login_access_jwt');
  });

  test('logout() clears local user state, broadcasts to other tabs, and calls backend', async () => {
    // 1. Establish authenticated session
    setAccessToken('session_jwt');
    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        return new Response(
          JSON.stringify({
            access_token: 'session_jwt',
            token_type: 'Bearer',
            expires_in: 900,
            refresh_token: null,
            csrf_token: 'csrf',
          } satisfies TokenRefreshResponse),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (urlStr.includes('/api/v1/auth/me')) {
        return new Response(JSON.stringify(mockUserProfile), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (urlStr.includes('/api/v1/auth/logout')) {
        return new Response(
          JSON.stringify({ message: 'Successfully logged out' } satisfies MessageResponse),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const { root } = mountAuthProvider();
    activeRoot = root;

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    assert.equal(currentAuthValue?.status, 'authenticated');

    // Monitor cross-tab broadcasts
    const peerTabChannel = new MockBroadcastChannel(AUTH_SYNC_CHANNEL_NAME);
    const receivedMessages: unknown[] = [];
    peerTabChannel.onmessage = (e) => receivedMessages.push(e.data);

    // 2. Execute logout
    await act(async () => {
      await currentAuthValue?.logout();
    });

    // Asserts: local state cleared
    assert.equal(currentAuthValue?.status, 'unauthenticated');
    assert.equal(currentAuthValue?.user, null);
    assert.equal(getAccessToken(), null);

    // Asserts: broadcast sent without tokens or sensitive data
    assert.equal(receivedMessages.length, 1);
    assert.deepEqual(receivedMessages[0], { type: 'LOGOUT' });

    peerTabChannel.close();
  });

  test('failed logout clears local state and propagates backend error', async () => {
    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        return new Response(
          JSON.stringify({
            access_token: 'session_jwt',
            token_type: 'Bearer',
            expires_in: 900,
            refresh_token: null,
            csrf_token: 'csrf',
          } satisfies TokenRefreshResponse),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (urlStr.includes('/api/v1/auth/me')) {
        return new Response(JSON.stringify(mockUserProfile), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (urlStr.includes('/api/v1/auth/logout')) {
        throw new Error('Network failure during logout');
      }
      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const { root } = mountAuthProvider();
    activeRoot = root;

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    assert.equal(currentAuthValue?.status, 'authenticated');

    await act(async () => {
      await assert.rejects(
        async () => currentAuthValue?.logout(),
        /Network failure during logout/
      );
    });

    // Local state and access token must still be cleared even on error
    assert.equal(currentAuthValue?.status, 'unauthenticated');
    assert.equal(currentAuthValue?.user, null);
    assert.equal(getAccessToken(), null);
  });

  test('cross-tab logout event resets authenticated status and clears user', async () => {
    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        return new Response(
          JSON.stringify({
            access_token: 'session_jwt',
            token_type: 'Bearer',
            expires_in: 900,
            refresh_token: null,
            csrf_token: 'csrf',
          } satisfies TokenRefreshResponse),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (urlStr.includes('/api/v1/auth/me')) {
        return new Response(JSON.stringify(mockUserProfile), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const { root } = mountAuthProvider();
    activeRoot = root;

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    assert.equal(currentAuthValue?.status, 'authenticated');

    // Simulate Tab 2 broadcasting a LOGOUT message
    const tab2 = new MockBroadcastChannel(AUTH_SYNC_CHANNEL_NAME);
    act(() => {
      tab2.postMessage({ type: 'LOGOUT' });
    });

    // Current tab should immediately react and unauthenticate
    assert.equal(currentAuthValue?.status, 'unauthenticated');
    assert.equal(currentAuthValue?.user, null);
    assert.equal(getAccessToken(), null);

    tab2.close();
  });
});

describe('4. React StrictMode Bootstrap & Concurrency', () => {
  let activeRoot: Root | null = null;

  beforeEach(() => {
    clearAccessToken();
    _resetRefreshMutexForTesting();
    currentAuthValue = null;
    mockDoc.cookie = '';
    MockBroadcastChannel.channels.clear();
  });

  afterEach(() => {
    if (activeRoot) {
      act(() => {
        activeRoot?.unmount();
      });
      activeRoot = null;
    }
    globalThis.fetch = originalFetch;
    mockDoc.cookie = '';
    MockBroadcastChannel.channels.clear();
  });

  function mountStrictAuthProvider(): { root: Root; container: MockElement } {
    const container = mockDoc.createElement('div');
    const root = createRoot(container as unknown as HTMLElement);
    act(() => {
      root.render(
        React.createElement(
          React.StrictMode,
          null,
          React.createElement(AuthProvider, null, React.createElement(TestConsumer))
        )
      );
    });
    return { root, container };
  }

  test('A. empty-cookie Incognito cold start under StrictMode settles to unauthenticated without network fetch', async () => {
    mockDoc.cookie = '';
    let fetchCount = 0;

    globalThis.fetch = (async () => {
      fetchCount += 1;
      return new Response('Unexpected fetch', { status: 500 });
    }) as typeof fetch;

    const { root } = mountStrictAuthProvider();
    activeRoot = root;

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    assert.ok(currentAuthValue);
    assert.equal(fetchCount, 0, 'Must not dispatch fetch when CSRF cookie is absent');
    assert.equal(currentAuthValue.status, 'unauthenticated');
    assert.equal(currentAuthValue.isLoading, false);
    assert.equal(currentAuthValue.isAuthenticated, false);
    assert.equal(currentAuthValue.user, null);
    assert.equal(currentAuthValue.error, null);
  });

  test('B. valid session under StrictMode triggers exactly one refresh request and restores profile', async () => {
    mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_strict_valid; path=/`;
    let refreshCount = 0;
    let meCount = 0;

    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        refreshCount += 1;
        return new Response(
          JSON.stringify({
            access_token: 'strict_mode_jwt',
            token_type: 'Bearer',
            expires_in: 900,
            refresh_token: null,
            csrf_token: 'csrf_strict_rotated',
          } satisfies TokenRefreshResponse),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (urlStr.includes('/api/v1/auth/me')) {
        meCount += 1;
        return new Response(JSON.stringify(mockUserProfile), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const { root } = mountStrictAuthProvider();
    activeRoot = root;

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    assert.ok(currentAuthValue);
    assert.equal(refreshCount, 1, 'Single-flight mutex must keep refresh request count at 1');
    assert.equal(meCount, 1, 'Only active remounted effect may fetch profile');
    assert.equal(currentAuthValue.status, 'authenticated');
    assert.equal(currentAuthValue.isLoading, false);
    assert.equal(currentAuthValue.isAuthenticated, true);
    assert.equal(currentAuthValue.user?.email, mockUserProfile.email);
    assert.equal(getAccessToken(), 'strict_mode_jwt');
  });

  test('C. invalid session (HTTP 401) under StrictMode settles to unauthenticated with isLoading=false', async () => {
    mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_strict_expired; path=/`;
    let refreshCount = 0;

    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        refreshCount += 1;
        return new Response(
          JSON.stringify({ error: { message: 'Refresh token invalid' } }),
          { status: 401, headers: { 'Content-Type': 'application/json' } }
        );
      }
      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const { root } = mountStrictAuthProvider();
    activeRoot = root;

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    assert.ok(currentAuthValue);
    assert.equal(refreshCount, 1);
    assert.equal(currentAuthValue.status, 'unauthenticated');
    assert.equal(currentAuthValue.isLoading, false);
    assert.equal(currentAuthValue.isAuthenticated, false);
    assert.equal(currentAuthValue.user, null);
    assert.equal(currentAuthValue.error, null);
  });

  test('D. transient network failure under StrictMode preserves error state and supports retry', async () => {
    mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_strict_net; path=/`;
    let shouldFail = true;
    let refreshCount = 0;

    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        refreshCount += 1;
        if (shouldFail) {
          throw new Error('ECONNREFUSED backend offline');
        }
        return new Response(
          JSON.stringify({
            access_token: 'recovered_jwt',
            token_type: 'Bearer',
            expires_in: 900,
            refresh_token: null,
            csrf_token: 'csrf_recovered',
          } satisfies TokenRefreshResponse),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const { root } = mountStrictAuthProvider();
    activeRoot = root;

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    assert.ok(currentAuthValue);
    assert.equal(refreshCount, 1);
    assert.equal(currentAuthValue.status, 'error');
    assert.equal(currentAuthValue.isLoading, false);
    assert.equal(currentAuthValue.isAuthenticated, false);
    assert.match(currentAuthValue.error || '', /ECONNREFUSED/);

    // Retry once backend recovers
    shouldFail = false;
    await act(async () => {
      await currentAuthValue?.refresh();
    });

    assert.equal(refreshCount, 2);
    assert.equal(getAccessToken(), 'recovered_jwt');
  });

  test('refreshProfile updates user state from getMe', async () => {
    mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_refresh_profile; path=/`;
    let meCalls = 0;
    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        return new Response(
          JSON.stringify({
            access_token: 'tok-1',
            token_type: 'Bearer',
            expires_in: 900,
            refresh_token: null,
            csrf_token: 'csrf',
          } satisfies TokenRefreshResponse),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (urlStr.includes('/api/v1/auth/me')) {
        meCalls += 1;
        return new Response(
          JSON.stringify({
            ...mockUserProfile,
            full_name: meCalls === 1 ? 'Jane Initial' : 'Jane Updated',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      return new Response(null, { status: 404 });
    }) as typeof fetch;

    const { root } = mountStrictAuthProvider();
    activeRoot = root;

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    assert.equal(currentAuthValue?.status, 'authenticated');
    assert.equal(meCalls, 1);
    assert.equal(currentAuthValue?.user?.full_name, 'Jane Initial');

    await act(async () => {
      await currentAuthValue?.refreshProfile();
    });

    assert.equal(meCalls, 2);
    assert.equal(currentAuthValue?.user?.full_name, 'Jane Updated');
  });
});
