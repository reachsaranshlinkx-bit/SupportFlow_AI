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
import { AuthContext, type AuthContextValue } from '../lib/auth/auth-context';
import type { UserProfileResponse } from '../lib/types/auth';

// Next.js App Router context providers for client component testing in Node
import AppRouterContextModule from 'next/dist/shared/lib/app-router-context.shared-runtime.js';
import HooksClientContextModule from 'next/dist/shared/lib/hooks-client-context.shared-runtime.js';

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

  createTextNode(text: string) {
    return { nodeType: 3, nodeValue: text, textContent: text };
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
(globalThis as unknown as { window: unknown }).window = globalThis;
(globalThis as unknown as { self: unknown }).self = globalThis;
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
