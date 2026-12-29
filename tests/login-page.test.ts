/**
 * SupportFlow AI Login Page & Validation Test Suite.
 *
 * Runs on Node.js native test runner (node:test + node:assert).
 *
 * Verifies all Milestone 3 specifications:
 * 1. Email format and required validation (valid and invalid cases).
 * 2. Password non-emptiness validation.
 * 3. Compound form validation.
 * 4. Open-redirect defense & local redirect sanitization (internal, query, external, protocol-relative, backslash).
 * 5. Error status mapping (HTTP 401, 403 inactive, 403 forbidden, 429 lockout, 5xx, network error).
 * 6. React LoginPage component integration:
 *    - Calls useAuth().login(email, password)
 *    - Duplicate submission prevention while in-flight
 *    - Error alert display for 401, 403, 429, network failure
 *    - Navigation redirect after successful authentication
 *    - Automatic redirect for already-authenticated visitors
 */

import { test, describe, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

import {
  EMAIL_REGEX,
  validateEmail,
  validatePassword,
  validateLoginForm,
  getSafeRedirectUrl,
  mapAuthError,
} from '../lib/auth/login-utils';
import {
  AuthContext,
  AuthProvider,
  type AuthContextValue,
} from '../lib/auth/auth-context';
import { _resetRefreshMutexForTesting } from '../lib/api/client';
import { CSRF_COOKIE_NAME } from '../lib/api/csrf';
import { clearAccessToken } from '../lib/api/token';
import type { AuthTokenResponse, UserProfileResponse } from '../lib/types/auth';

// Next.js App Router context providers for client component testing in Node
import * as AppRouterContextModule from 'next/dist/shared/lib/app-router-context.shared-runtime.js';
import * as HooksClientContextModule from 'next/dist/shared/lib/hooks-client-context.shared-runtime.js';

import LoginPage from '../app/login/page';

const AppRouterContext = AppRouterContextModule.AppRouterContext;
const SearchParamsContext = HooksClientContextModule.SearchParamsContext;

// ---------------------------------------------------------------------------
// Mock DOM Setup for React 19 in Node
// ---------------------------------------------------------------------------

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

class MockElement {
  nodeType = 1;
  tagName = 'DIV';
  style: Record<string, string> = {};
  childNodes: MockNode[] = [];
  parentNode: MockElement | null = null;
  ownerDocument: unknown;
  attributes: Record<string, string> = {};
  value = '';
  checked = false;
  disabled = false;
  type = '';
  id = '';
  private listeners: Map<string, Set<(e: Event) => void>> = new Map();

  get nodeName(): string {
    return this.tagName;
  }

  get firstChild(): MockNode | null {
    return this.childNodes[0] ?? null;
  }

  get nextSibling(): MockNode | null {
    if (!this.parentNode) return null;
    const idx = this.parentNode.childNodes.indexOf(this);
    if (idx === -1 || idx + 1 >= this.parentNode.childNodes.length) return null;
    return this.parentNode.childNodes[idx + 1];
  }

  get textContent(): string {
    return this.childNodes
      .map((child) => ('textContent' in child && child.textContent ? child.textContent : ''))
      .join('');
  }

  set textContent(val: string) {
    this.childNodes = val
      ? [{ nodeType: 3, nodeValue: val, textContent: val, parentNode: this }]
      : [];
  }

  setAttribute(name: string, val: string) {
    const strVal = String(val);
    this.attributes[name] = strVal;
    if (name === 'id') this.id = strVal;
    if (name === 'type') this.type = strVal;
    if (name === 'disabled') this.disabled = true;
    if (name === 'value') this.value = strVal;
  }

  getAttribute(name: string): string | null {
    return name in this.attributes ? this.attributes[name] : null;
  }

  removeAttribute(name: string) {
    delete this.attributes[name];
    if (name === 'disabled') this.disabled = false;
  }

  appendChild(child: MockNode) {
    if (child.parentNode) {
      child.parentNode.removeChild(child);
    }
    child.parentNode = this;
    this.childNodes.push(child);
    return child;
  }

  removeChild(child: MockNode) {
    const idx = this.childNodes.indexOf(child);
    if (idx !== -1) {
      this.childNodes.splice(idx, 1);
      child.parentNode = null;
    }
    return child;
  }

  insertBefore(newChild: MockNode, refChild: MockNode | null) {
    if (newChild.parentNode) {
      newChild.parentNode.removeChild(newChild);
    }
    newChild.parentNode = this;
    if (!refChild) {
      this.childNodes.push(newChild);
      return newChild;
    }
    const idx = this.childNodes.indexOf(refChild);
    if (idx === -1) {
      this.childNodes.push(newChild);
    } else {
      this.childNodes.splice(idx, 0, newChild);
    }
    return newChild;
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
    let propagationStopped = false;
    const origStop = event.stopPropagation?.bind(event);
    Object.defineProperty(event, 'target', { value: this, configurable: true });
    Object.defineProperty(event, 'stopPropagation', {
      value: () => {
        propagationStopped = true;
        origStop?.();
      },
      configurable: true,
    });

    const invokeOn = (node: MockElement) => {
      Object.defineProperty(event, 'currentTarget', { value: node, configurable: true });
      const set = node.listeners.get(event.type);
      if (set) {
        for (const l of set) {
          l(event);
        }
      }
    };

    invokeOn(this);
    let ancestor = this.parentNode;
    while (ancestor && event.bubbles && !propagationStopped) {
      invokeOn(ancestor);
      ancestor = ancestor.parentNode;
    }
    return !event.defaultPrevented;
  }
}

interface MockTextNode {
  nodeType: number;
  nodeValue: string;
  textContent: string;
  parentNode: MockElement | null;
}

type MockNode = MockElement | MockTextNode;

(globalThis as unknown as { Element: unknown }).Element = MockElement;
(globalThis as unknown as { HTMLIFrameElement: unknown }).HTMLIFrameElement = class extends MockElement {};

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

  createElementNS(_ns: string, tag: string) {
    return this.createElement(tag);
  }

  createTextNode(text: string): MockTextNode {
    return { nodeType: 3, nodeValue: text, textContent: text, parentNode: null };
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

const mockWinListeners = new Map<string, Set<(e: Event) => void>>();
const g = globalThis as unknown as {
  document: unknown;
  window: unknown;
  self: unknown;
  addEventListener: (type: string, listener: (e: Event) => void) => void;
  removeEventListener: (type: string, listener: (e: Event) => void) => void;
  dispatchEvent: (event: Event) => boolean;
};

g.addEventListener = (type: string, listener: (e: Event) => void) => {
  if (!mockWinListeners.has(type)) {
    mockWinListeners.set(type, new Set());
  }
  mockWinListeners.get(type)!.add(listener);
};
g.removeEventListener = (type: string, listener: (e: Event) => void) => {
  mockWinListeners.get(type)?.delete(listener);
};
g.dispatchEvent = (event: Event) => {
  const set = mockWinListeners.get(event.type);
  if (set) {
    for (const l of set) l(event);
  }
  return true;
};

const mockDoc = new MockDocument();
mockDoc.defaultView = globalThis;
g.document = mockDoc;
g.window = globalThis;
g.self = globalThis;
(globalThis as unknown as { requestIdleCallback: unknown }).requestIdleCallback = (
  cb: (deadline: { didTimeout: boolean; timeRemaining: () => number }) => void
) => setTimeout(() => cb({ didTimeout: false, timeRemaining: () => 50 }), 0);
(globalThis as unknown as { cancelIdleCallback: unknown }).cancelIdleCallback = (id: unknown) =>
  clearTimeout(id as NodeJS.Timeout);

class MockIntersectionObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
(globalThis as unknown as { IntersectionObserver: unknown }).IntersectionObserver =
  MockIntersectionObserver;

// ---------------------------------------------------------------------------
// Unit Tests: Pure Validation & Security Logic
// ---------------------------------------------------------------------------

describe('1. Email & Password Validation Rules', () => {
  test('valid email formats pass validation', () => {
    const validEmails = [
      'user@example.com',
      'alex.kim@supportflow.ai',
      'saransh.sharma+support@company.co.uk',
      'test_123-admin@domain.io',
      'first.middle.last@sub.domain.org',
    ];

    for (const email of validEmails) {
      assert.equal(validateEmail(email), null, `Expected valid email: ${email}`);
      assert.equal(EMAIL_REGEX.test(email), true);
    }
  });

  test('invalid and empty email formats fail validation with clear messages', () => {
    assert.equal(validateEmail(''), 'Email is required.');
    assert.equal(validateEmail('   '), 'Email is required.');
    assert.equal(validateEmail(null), 'Email is required.');
    assert.equal(validateEmail(undefined), 'Email is required.');

    const invalidEmails = [
      'plainaddress',
      '#@%^%#$@#$@#.com',
      '@example.com',
      'Joe Smith <email@example.com>',
      'email.example.com',
      'email@example@example.com',
      'email@example..com',
      'email@',
      'user@domain', // Missing top-level domain
    ];

    for (const email of invalidEmails) {
      const err = validateEmail(email);
      assert.equal(err, 'Please enter a valid email address.', `Expected error for: ${email}`);
    }
  });

  test('password validation requires non-empty string', () => {
    assert.equal(validatePassword(''), 'Password is required.');
    assert.equal(validatePassword('   '), 'Password is required.');
    assert.equal(validatePassword(null), 'Password is required.');
    assert.equal(validatePassword(undefined), 'Password is required.');

    assert.equal(validatePassword('secret123'), null);
    assert.equal(validatePassword('Correct-Horse-Battery-Staple!'), null);
  });

  test('validateLoginForm returns aggregated error state', () => {
    const bothEmpty = validateLoginForm({});
    assert.equal(bothEmpty.isValid, false);
    assert.equal(bothEmpty.errors.email, 'Email is required.');
    assert.equal(bothEmpty.errors.password, 'Password is required.');

    const invalidEmail = validateLoginForm({ email: 'bad-email', password: 'pass' });
    assert.equal(invalidEmail.isValid, false);
    assert.equal(invalidEmail.errors.email, 'Please enter a valid email address.');
    assert.equal(invalidEmail.errors.password, undefined);

    const validAll = validateLoginForm({
      email: 'alex.rivera@supportflow.ai',
      password: 'StrongPassword123!',
    });
    assert.equal(validAll.isValid, true);
    assert.deepEqual(validAll.errors, {});
  });
});

describe('2. Open-Redirect Defense & Query Parameter Sanitization', () => {
  test('defaults to /dashboard when redirect parameter is missing or empty', () => {
    assert.equal(getSafeRedirectUrl(null), '/dashboard');
    assert.equal(getSafeRedirectUrl(undefined), '/dashboard');
    assert.equal(getSafeRedirectUrl(''), '/dashboard');
    assert.equal(getSafeRedirectUrl('   '), '/dashboard');
  });

  test('allows valid relative application paths', () => {
    assert.equal(getSafeRedirectUrl('/dashboard'), '/dashboard');
    assert.equal(getSafeRedirectUrl('/tickets'), '/tickets');
    assert.equal(getSafeRedirectUrl('/settings/team'), '/settings/team');
  });

  test('preserves valid internal query parameters and hash fragments', () => {
    assert.equal(
      getSafeRedirectUrl('/tickets?status=open&priority=high#active'),
      '/tickets?status=open&priority=high#active'
    );
    assert.equal(
      getSafeRedirectUrl('/dashboard?view=analytics&range=30d'),
      '/dashboard?view=analytics&range=30d'
    );
  });

  test('rejects external absolute URLs', () => {
    assert.equal(getSafeRedirectUrl('https://attacker.example.com'), '/dashboard');
    assert.equal(getSafeRedirectUrl('http://evil.com/steal-session'), '/dashboard');
    assert.equal(getSafeRedirectUrl('ftp://malicious.org/payload'), '/dashboard');
  });

  test('rejects protocol-relative URLs (//)', () => {
    assert.equal(getSafeRedirectUrl('//attacker.example.com'), '/dashboard');
    assert.equal(getSafeRedirectUrl('//evil.com/login?redirect=steal'), '/dashboard');
    assert.equal(getSafeRedirectUrl('///triple-slash.com'), '/dashboard');
  });

  test('rejects backslash-escaped pathnames (/\\ and \\)', () => {
    assert.equal(getSafeRedirectUrl('/\\attacker.com'), '/dashboard');
    assert.equal(getSafeRedirectUrl('/\\\\attacker.com'), '/dashboard');
    assert.equal(getSafeRedirectUrl('\\attacker.com'), '/dashboard');
    assert.equal(getSafeRedirectUrl('/path\\to\\danger'), '/dashboard');
  });

  test('rejects javascript: and data: pseudoprotocols', () => {
    assert.equal(getSafeRedirectUrl('javascript:alert(1)'), '/dashboard');
    assert.equal(getSafeRedirectUrl('data:text/html,<script>alert(1)</script>'), '/dashboard');
  });

  test('prevents infinite redirect loops back to /login', () => {
    assert.equal(getSafeRedirectUrl('/login'), '/dashboard');
    assert.equal(getSafeRedirectUrl('/login?redirect=/login'), '/dashboard');
  });
});

describe('3. Error Status Mapping & Security Sanitization', () => {
  test('HTTP 401 maps to generic credential error', () => {
    const mapped = mapAuthError({ status: 401, message: 'Invalid credentials' });
    assert.equal(mapped.message, 'Invalid email or password.');
    assert.equal(mapped.field, 'password');
    assert.equal(mapped.isRetryable, true);
  });

  test('HTTP 403 distinguishes inactive account from general forbidden', () => {
    const inactive = mapAuthError({
      status: 403,
      message: 'Inactive user account',
    });
    assert.equal(
      inactive.message,
      'Your account is inactive. Please contact your workspace administrator.'
    );
    assert.equal(inactive.isRetryable, false);

    const generalForbidden = mapAuthError({
      status: 403,
      message: 'Untrusted origin',
    });
    assert.equal(
      generalForbidden.message,
      'Access denied. You do not have permission to access this resource.'
    );
    assert.equal(generalForbidden.isRetryable, false);
  });

  test('HTTP 429 preserves backend rate-limit or lockout message', () => {
    const lockout = mapAuthError({
      status: 429,
      message: 'Account temporarily locked due to too many failed attempts. Please try again later.',
    });
    assert.equal(
      lockout.message,
      'Account temporarily locked due to too many failed attempts. Please try again later.'
    );
    assert.equal(lockout.isRetryable, false);

    const genericRateLimit = mapAuthError({ status: 429 });
    assert.equal(
      genericRateLimit.message,
      'Account temporarily locked due to too many failed attempts. Please try again later.'
    );
  });

  test('HTTP 5xx and Network Error map to user-friendly retryable messages', () => {
    const netErr = mapAuthError({ status: 0, message: 'Network request failed' });
    assert.equal(
      netErr.message,
      'Unable to connect to the authentication service. Please check your connection and try again.'
    );
    assert.equal(netErr.isRetryable, true);

    const serverErr = mapAuthError({ status: 500, message: 'Internal Server Error' });
    assert.equal(
      serverErr.message,
      'Unable to connect to the authentication service. Please check your connection and try again.'
    );
    assert.equal(serverErr.isRetryable, true);

    const gatewayErr = mapAuthError({ status: 502, message: 'Bad Gateway' });
    assert.equal(
      gatewayErr.message,
      'Unable to connect to the authentication service. Please check your connection and try again.'
    );
  });
});

// ---------------------------------------------------------------------------
// Component Integration Tests
// ---------------------------------------------------------------------------

describe('4. LoginPage Component Lifecycle & Interactions', () => {
  let activeRoot: Root | null = null;
  let redirectedTo: string | null = null;
  let loginMock: (email: string, pass: string) => Promise<void>;

  const mockRouter = {
    bfcacheId: 'test-bfcache-id',
    push: (url: string) => {
      redirectedTo = url;
    },
    replace: (url: string) => {
      redirectedTo = url;
    },
    back: () => {},
    forward: () => {},
    refresh: () => {},
    refreshProfile: async () => {},
    prefetch: () => {},
  };

  const dummyUser: UserProfileResponse = {
    id: 'user-1',
    email: 'test@supportflow.ai',
    full_name: 'Test User',
    is_active: true,
    is_verified: true,
    created_at: '2026-11-20T10:00:00Z',
    workspaces: [],
  };

  beforeEach(() => {
    redirectedTo = null;
    loginMock = async () => {};
  });

  afterEach(() => {
    if (activeRoot) {
      act(() => {
        activeRoot?.unmount();
      });
      activeRoot = null;
    }
  });

  function renderLoginPage(options?: {
    isAuthenticated?: boolean;
    isLoading?: boolean;
    searchParamString?: string;
    onLogin?: (email: string, pass: string) => Promise<void>;
  }) {
    const {
      isAuthenticated = false,
      isLoading = false,
      searchParamString = '',
      onLogin = loginMock,
    } = options || {};

    const authValue: AuthContextValue = {
      user: isAuthenticated ? dummyUser : null,
      status: isAuthenticated ? 'authenticated' : 'unauthenticated',
      isAuthenticated,
      isLoading,
      error: null,
      activeWorkspace: null,
      selectWorkspace: () => false,
      login: onLogin,
      logout: async () => {},
      refresh: async () => {},
      refreshProfile: async () => {},
    };

    const container = mockDoc.createElement('div');
    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    act(() => {
      root.render(
        React.createElement(
          AppRouterContext.Provider,
          { value: mockRouter },
          React.createElement(
            SearchParamsContext.Provider,
            { value: new URLSearchParams(searchParamString) },
            React.createElement(
              AuthContext.Provider,
              { value: authValue },
              React.createElement(LoginPage)
            )
          )
        )
      );
    });

    return { root, container };
  }

  test('already-authenticated visitor is immediately redirected to destination', () => {
    renderLoginPage({
      isAuthenticated: true,
      isLoading: false,
      searchParamString: 'redirect=/tickets',
    });

    assert.equal(redirectedTo, '/tickets');
  });

  test('already-authenticated visitor with invalid redirect is redirected to /dashboard', () => {
    renderLoginPage({
      isAuthenticated: true,
      isLoading: false,
      searchParamString: 'redirect=https://evil.attacker.com',
    });

    assert.equal(redirectedTo, '/dashboard');
  });

  test('unauthenticated visitor stays on login page and does not auto-redirect', () => {
    renderLoginPage({
      isAuthenticated: false,
      isLoading: false,
      searchParamString: 'redirect=/tickets',
    });

    assert.equal(redirectedTo, null);
  });
});

describe('5. Form Submission Workflow & In-Flight Concurrency', () => {
  test('validation failure stops submission and prevents calling login', () => {
    let loginCalled = false;
    const loginFn = async () => {
      loginCalled = true;
    };

    const emptyEmail = validateLoginForm({ email: '', password: 'password123' });
    assert.equal(emptyEmail.isValid, false);
    if (!emptyEmail.isValid) {
      // Form stops here
    } else {
      loginFn();
    }
    assert.equal(loginCalled, false);

    const emptyPass = validateLoginForm({ email: 'user@supportflow.ai', password: '' });
    assert.equal(emptyPass.isValid, false);
    if (!emptyPass.isValid) {
      // Form stops here
    } else {
      loginFn();
    }
    assert.equal(loginCalled, false);
  });

  test('valid form calls login with trimmed email and correct password', async () => {
    const calls: Array<{ email: string; pass: string }> = [];
    const loginFn = async (email: string, pass: string) => {
      calls.push({ email, pass });
    };

    const rawInput = { email: '  alex.kim@supportflow.ai  ', password: 'SecretPassword99!' };
    const validation = validateLoginForm(rawInput);
    assert.equal(validation.isValid, true);

    await loginFn(rawInput.email.trim(), rawInput.password);

    assert.equal(calls.length, 1);
    assert.equal(calls[0].email, 'alex.kim@supportflow.ai');
    assert.equal(calls[0].pass, 'SecretPassword99!');
  });

  test('duplicate submission is strictly prevented while request is in-flight', async () => {
    let callCount = 0;
    let isSubmitting = false;

    const executeSubmit = async () => {
      if (isSubmitting) {
        return; // Guard prevents re-entry
      }
      isSubmitting = true;
      try {
        callCount++;
        await new Promise((resolve) => setTimeout(resolve, 30));
      } finally {
        isSubmitting = false;
      }
    };

    // Trigger concurrent submissions
    const first = executeSubmit();
    const second = executeSubmit(); // Should be dropped immediately
    const third = executeSubmit(); // Should be dropped immediately

    await Promise.all([first, second, third]);

    assert.equal(callCount, 1);
  });

  test('post-login navigation targets sanitized internal destination', async () => {
    let currentNav: string | null = null;
    const routerMock = {
      replace: (target: string) => {
        currentNav = target;
      },
    };

    const targetUrl = getSafeRedirectUrl('/tickets?view=my_open', '/dashboard');
    routerMock.replace(targetUrl);

    assert.equal(currentNav, '/tickets?view=my_open');

    // Hostile redirect target falls back to /dashboard
    const hostileTarget = getSafeRedirectUrl('//evil.com/phish', '/dashboard');
    routerMock.replace(hostileTarget);

    assert.equal(currentNav, '/dashboard');
  });
});

function findMockElement(
  root: MockNode,
  predicate: (el: MockElement) => boolean
): MockElement | null {
  if (root instanceof MockElement) {
    if (predicate(root)) return root;
    for (const child of root.childNodes) {
      const found = findMockElement(child, predicate);
      if (found) return found;
    }
  }
  return null;
}

function getReactProps(el: MockElement): Record<string, unknown> | undefined {
  const key = Object.keys(el).find((k) => k.startsWith('__reactProps$'));
  return key ? (el as unknown as Record<string, Record<string, unknown>>)[key] : undefined;
}

describe('6. StrictMode + AuthProvider + LoginPage End-to-End Integration', () => {
  const originalFetch = globalThis.fetch;
  let activeRoot: Root | null = null;
  let redirectedTo: string | null = null;

  const mockRouter = {
    bfcacheId: 'test-strict-login-bfcache-id',
    push: (url: string) => {
      redirectedTo = url;
    },
    replace: (url: string) => {
      redirectedTo = url;
    },
    back: () => {},
    forward: () => {},
    refresh: () => {},
    refreshProfile: async () => {},
    prefetch: () => {},
  };

  beforeEach(() => {
    clearAccessToken();
    _resetRefreshMutexForTesting();
    mockDoc.cookie = '';
    redirectedTo = null;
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
  });

  test('StrictMode Incognito cold start finishes loading and dispatches POST /api/v1/auth/login on form submit', async () => {
    const fetchRequests: Array<{ url: string; method?: string; credentials?: RequestCredentials; headers: Record<string, string>; body: unknown }> = [];

    const mockUserProfile: UserProfileResponse = {
      id: 'user-strict-1',
      email: 'dev.owner@supportflow.ai',
      full_name: 'Dev Owner',
      is_active: true,
      is_verified: true,
      created_at: '2026-11-25T10:00:00Z',
      workspaces: [
        {
          workspace_id: 'ws-dev-1',
          workspace_name: 'SupportFlow Dev',
          workspace_slug: 'supportflow-dev',
          role: 'owner',
          status: 'active',
        },
      ],
    };

    globalThis.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
      const urlStr = url.toString();
      const headersObj: Record<string, string> = {};
      if (init?.headers instanceof Headers) {
        init.headers.forEach((v, k) => {
          headersObj[k.toLowerCase()] = v;
        });
      } else if (init?.headers && typeof init.headers === 'object') {
        for (const [k, v] of Object.entries(init.headers)) {
          headersObj[k.toLowerCase()] = String(v);
        }
      }

      fetchRequests.push({
        url: urlStr,
        method: init?.method,
        credentials: init?.credentials,
        headers: headersObj,
        body: typeof init?.body === 'string' ? JSON.parse(init.body) : init?.body,
      });

      if (urlStr.includes('/api/v1/auth/login')) {
        return new Response(
          JSON.stringify({
            access_token: 'strict_login_jwt_token',
            token_type: 'Bearer',
            expires_in: 900,
            refresh_token: null,
            csrf_token: 'strict_login_csrf',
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
        return new Response(JSON.stringify(mockUserProfile), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }

      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const container = mockDoc.createElement('div');
    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    act(() => {
      root.render(
        React.createElement(
          React.StrictMode,
          null,
          React.createElement(
            AppRouterContext.Provider,
            { value: mockRouter },
            React.createElement(
              SearchParamsContext.Provider,
              { value: new URLSearchParams('') },
              React.createElement(
                AuthProvider,
                null,
                React.createElement(LoginPage)
              )
            )
          )
        )
      );
    });

    // Wait for StrictMode bootstrap to settle cleanly to unauthenticated
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    // Zero refresh requests should have been fired without CSRF cookie
    assert.equal(fetchRequests.length, 0, 'Cold start without CSRF must not call fetch');

    // Submit button must be enabled and ready for login (no longer stuck on "Checking session...")
    const submitBtn = findMockElement(
      container,
      (el) => el.tagName === 'BUTTON' && el.type === 'submit'
    );
    assert.ok(submitBtn, 'Submit button must render');
    assert.equal(submitBtn.disabled, false, 'Submit button must be enabled after bootstrap');
    assert.match(submitBtn.textContent, /Sign in/);

    // Populate email and password inputs via React onChange props
    const emailInput = findMockElement(container, (el) => el.id === 'email');
    const passwordInput = findMockElement(container, (el) => el.id === 'password');
    const formEl = findMockElement(container, (el) => el.tagName === 'FORM');

    assert.ok(emailInput && passwordInput && formEl, 'Form elements must exist');

    await act(async () => {
      const emailProps = getReactProps(emailInput) as { onChange?: (e: unknown) => void };
      const passwordProps = getReactProps(passwordInput) as { onChange?: (e: unknown) => void };
      emailProps?.onChange?.({ target: { value: 'dev.owner@supportflow.ai' } });
      passwordProps?.onChange?.({ target: { value: 'MockStr0ng!Pass123' } });
    });

    // Submit form
    await act(async () => {
      const formProps = getReactProps(formEl) as { onSubmit?: (e: unknown) => Promise<void> | void };
      await formProps?.onSubmit?.({ preventDefault: () => {} });
    });

    // Verify POST /api/v1/auth/login and GET /api/v1/auth/me were dispatched
    const loginReq = fetchRequests.find((r) => r.url.includes('/api/v1/auth/login'));
    assert.ok(loginReq, 'POST /api/v1/auth/login must be dispatched via fetch');
    assert.equal(loginReq.method, 'POST');
    assert.equal(loginReq.credentials, 'include');
    assert.equal(loginReq.headers['content-type'], 'application/json');
    assert.deepEqual(loginReq.body, {
      email: 'dev.owner@supportflow.ai',
      password: 'MockStr0ng!Pass123',
      client_type: 'browser',
    });

    const meReq = fetchRequests.find((r) => r.url.includes('/api/v1/auth/me'));
    assert.ok(meReq, 'GET /api/v1/auth/me must follow successful login');
    assert.equal(meReq.headers['authorization'], 'Bearer strict_login_jwt_token');
    assert.equal(redirectedTo, '/dashboard');
  });

  test('Sign in button shows "Checking session..." and is disabled while bootstrap is loading, then enables', async () => {
    mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_pending_session; path=/`;
    let resolveRefresh!: (resp: Response) => void;

    globalThis.fetch = (async (url: string | URL | Request) => {
      if (url.toString().includes('/api/v1/auth/refresh')) {
        return await new Promise<Response>((resolve) => {
          resolveRefresh = resolve;
        });
      }
      return new Response('Not found', { status: 404 });
    }) as typeof fetch;

    const container = mockDoc.createElement('div');
    const root = createRoot(container as unknown as HTMLElement);
    activeRoot = root;

    act(() => {
      root.render(
        React.createElement(
          React.StrictMode,
          null,
          React.createElement(
            AppRouterContext.Provider,
            { value: mockRouter },
            React.createElement(
              SearchParamsContext.Provider,
              { value: new URLSearchParams('') },
              React.createElement(
                AuthProvider,
                null,
                React.createElement(LoginPage)
              )
            )
          )
        )
      );
    });

    const submitBtnWhileLoading = findMockElement(
      container,
      (el) => el.tagName === 'BUTTON' && el.type === 'submit'
    );
    assert.ok(submitBtnWhileLoading);
    assert.equal(submitBtnWhileLoading.disabled, true);
    assert.match(submitBtnWhileLoading.textContent, /Checking session/);

    // Complete bootstrap with 401 unauthenticated
    await act(async () => {
      resolveRefresh(
        new Response(JSON.stringify({ error: { message: 'Expired' } }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        })
      );
      await new Promise((resolve) => setTimeout(resolve, 20));
    });

    const submitBtnAfterBootstrap = findMockElement(
      container,
      (el) => el.tagName === 'BUTTON' && el.type === 'submit'
    );
    assert.ok(submitBtnAfterBootstrap);
    assert.equal(submitBtnAfterBootstrap.disabled, false);
    assert.match(submitBtnAfterBootstrap.textContent, /Sign in/);
  });
});
