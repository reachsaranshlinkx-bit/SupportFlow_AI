/**
 * SupportFlow AI Authentication API Foundation Test Suite.
 *
 * Runs on Node.js native test runner (node:test + node:assert) without external test dependencies.
 * Validates:
 * 1. CSRF cookie extraction and requirement enforcement.
 * 2. In-memory token management and listener subscriptions.
 * 3. API client header injection (Authorization, X-CSRF-Token, credentials).
 * 4. Structured HTTP error parsing and status code preservation.
 * 5. Refresh mutex concurrency: guarantees exactly 1 refresh call for multiple simultaneous 401s.
 * 6. Single-retry bounded limit: prevents infinite refresh recursion.
 * 7. Authentication high-level functions (login, refreshSession, logout, getMe).
 */

import { test, describe, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';

import { CSRF_COOKIE_NAME, getCsrfToken, requireCsrfToken } from '../lib/api/csrf';
import {
  clearAccessToken,
  getAccessToken,
  onAccessTokenChange,
  setAccessToken,
} from '../lib/api/token';
import {
  ApiError,
  apiClient,
  getApiBaseUrl,
  _resetRefreshMutexForTesting,
} from '../lib/api/client';
import { getMe, login, logout, refreshSession } from '../lib/api/auth';
import type {
  AuthTokenResponse,
  MessageResponse,
  TokenRefreshResponse,
  UserProfileResponse,
} from '../lib/types/auth';

// Mock Document and Global Fetch Environment
const originalFetch = globalThis.fetch;

class MockCookieStore {
  private cookieStr = '';

  get cookie(): string {
    return this.cookieStr;
  }

  set cookie(val: string) {
    if (!val) {
      this.cookieStr = '';
      return;
    }
    // Parse single key=val or appended string
    const parts = val.split(';');
    const mainPair = parts[0].trim();
    if (mainPair.includes('=')) {
      const [key] = mainPair.split('=');
      const existing = this.cookieStr ? this.cookieStr.split(';').map((s) => s.trim()) : [];
      const filtered = existing.filter((c) => !c.startsWith(`${key}=`));
      filtered.push(mainPair);
      this.cookieStr = filtered.join('; ');
    }
  }

  clear(): void {
    this.cookieStr = '';
  }
}

const mockDoc = new MockCookieStore();

describe('1. CSRF Token Utility', () => {
  beforeEach(() => {
    (globalThis as unknown as { document: unknown }).document = mockDoc;
    mockDoc.clear();
  });

  afterEach(() => {
    mockDoc.clear();
  });

  test('returns null when document.cookie is empty', () => {
    assert.equal(getCsrfToken(), null);
  });

  test('extracts and decodes supportflow_csrf_token correctly', () => {
    mockDoc.cookie = `${CSRF_COOKIE_NAME}=token_abc_123%2Efamily_1; path=/`;
    assert.equal(getCsrfToken(), 'token_abc_123.family_1');
  });

  test('ignores other cookies and extracts only supportflow_csrf_token', () => {
    mockDoc.cookie = 'theme=dark; path=/';
    mockDoc.cookie = 'session_id=xyz; path=/';
    mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_val_999; path=/`;
    assert.equal(getCsrfToken(), 'csrf_val_999');
  });

  test('requireCsrfToken() throws descriptive error when cookie is absent', () => {
    assert.throws(
      () => requireCsrfToken(),
      /CSRF token is missing\. Please authenticate or refresh your session\./
    );
  });

  test('requireCsrfToken() returns the value when cookie is present', () => {
    mockDoc.cookie = `${CSRF_COOKIE_NAME}=signed_csrf_valid; path=/`;
    assert.equal(requireCsrfToken(), 'signed_csrf_valid');
  });
});

describe('2. In-Memory Access Token Store', () => {
  beforeEach(() => {
    clearAccessToken();
  });

  test('initial access token is null', () => {
    assert.equal(getAccessToken(), null);
  });

  test('stores access token in memory and retrieves it', () => {
    setAccessToken('jwt.test.token');
    assert.equal(getAccessToken(), 'jwt.test.token');
  });

  test('clearAccessToken() sets token back to null', () => {
    setAccessToken('jwt.test.token');
    clearAccessToken();
    assert.equal(getAccessToken(), null);
  });

  test('notifies registered listeners on token change and supports unsubscribe', () => {
    const events: (string | null)[] = [];
    const unsubscribe = onAccessTokenChange((token) => {
      events.push(token);
    });

    setAccessToken('token_1');
    setAccessToken('token_2');
    clearAccessToken();

    unsubscribe();
    setAccessToken('token_3'); // Should not be recorded

    assert.deepEqual(events, ['token_1', 'token_2', null]);
  });
});

describe('3. API Client Headers & Credentials', () => {
  beforeEach(() => {
    clearAccessToken();
    _resetRefreshMutexForTesting();
    (globalThis as unknown as { document: unknown }).document = mockDoc;
    mockDoc.clear();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  test('attaches credentials: "include" and Content-Type: application/json for requests', async () => {
    let capturedOptions: RequestInit | undefined;

    globalThis.fetch = (async (_url: string | URL | Request, init?: RequestInit) => {
      capturedOptions = init;
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }) as typeof fetch;

    await apiClient('/api/v1/test', {
      method: 'POST',
      body: { key: 'value' },
      skipAuth: true,
    });

    assert.ok(capturedOptions);
    assert.equal(capturedOptions.credentials, 'include');
    const headers = new Headers(capturedOptions.headers);
    assert.equal(headers.get('Content-Type'), 'application/json');
  });

  test('attaches Authorization: Bearer <token> when token exists and skipAuth is false', async () => {
    setAccessToken('my_access_jwt');
    let capturedHeaders: Headers | undefined;

    globalThis.fetch = (async (_url: string | URL | Request, init?: RequestInit) => {
      capturedHeaders = new Headers(init?.headers);
      return new Response(JSON.stringify({ data: 'protected' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }) as typeof fetch;

    await apiClient('/api/v1/protected');

    assert.ok(capturedHeaders);
    assert.equal(capturedHeaders.get('Authorization'), 'Bearer my_access_jwt');
  });

  test('omits Authorization header when skipAuth is true even if token exists', async () => {
    setAccessToken('my_access_jwt');
    let capturedHeaders: Headers | undefined;

    globalThis.fetch = (async (_url: string | URL | Request, init?: RequestInit) => {
      capturedHeaders = new Headers(init?.headers);
      return new Response(JSON.stringify({ data: 'public' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }) as typeof fetch;

    await apiClient('/api/v1/public', { skipAuth: true });

    assert.ok(capturedHeaders);
    assert.equal(capturedHeaders.get('Authorization'), null);
  });

  test('automatically injects X-CSRF-Token from cookie on mutating methods (POST/PUT/DELETE)', async () => {
    mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_header_test; path=/`;
    let capturedHeaders: Headers | undefined;

    globalThis.fetch = (async (_url: string | URL | Request, init?: RequestInit) => {
      capturedHeaders = new Headers(init?.headers);
      return new Response(JSON.stringify({ success: true }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }) as typeof fetch;

    await apiClient('/api/v1/action', { method: 'POST', body: {} });

    assert.ok(capturedHeaders);
    assert.equal(capturedHeaders.get('X-CSRF-Token'), 'csrf_header_test');
  });

  test('getApiBaseUrl() returns configured NEXT_PUBLIC_API_URL or defaults to port 8001', () => {
    const originalEnv = process.env.NEXT_PUBLIC_API_URL;
    try {
      delete process.env.NEXT_PUBLIC_API_URL;
      assert.equal(getApiBaseUrl(), 'http://localhost:8001');

      process.env.NEXT_PUBLIC_API_URL = '   ';
      assert.equal(getApiBaseUrl(), 'http://localhost:8001');

      process.env.NEXT_PUBLIC_API_URL = 'http://localhost:8001/';
      assert.equal(getApiBaseUrl(), 'http://localhost:8001');

      process.env.NEXT_PUBLIC_API_URL = 'https://api.supportflow.ai///';
      assert.equal(getApiBaseUrl(), 'https://api.supportflow.ai');
    } finally {
      process.env.NEXT_PUBLIC_API_URL = originalEnv;
    }
  });
});

describe('4. Error Handling & Status Preservation', () => {
  beforeEach(() => {
    clearAccessToken();
    _resetRefreshMutexForTesting();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  test('preserves HTTP status code and extracts message from FastAPI error format', async () => {
    globalThis.fetch = (async () => {
      return new Response(
        JSON.stringify({
          error: { code: 403, message: 'Inactive user account' },
        }),
        {
          status: 403,
          statusText: 'Forbidden',
          headers: { 'Content-Type': 'application/json' },
        }
      );
    }) as typeof fetch;

    await assert.rejects(
      async () => apiClient('/api/v1/auth/me'),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.status, 403);
        assert.equal(err.statusText, 'Forbidden');
        assert.equal(err.message, 'Inactive user account');
        return true;
      }
    );
  });

  test('does NOT automatically attempt refresh on HTTP 403 Forbidden', async () => {
    let callCount = 0;
    globalThis.fetch = (async () => {
      callCount++;
      return new Response(JSON.stringify({ error: { message: 'Forbidden' } }), {
        status: 403,
        statusText: 'Forbidden',
        headers: { 'Content-Type': 'application/json' },
      });
    }) as typeof fetch;

    await assert.rejects(
      async () => apiClient('/api/v1/resource'),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.status, 403);
        return true;
      }
    );

    // Only 1 call was made (no refresh attempt)
    assert.equal(callCount, 1);
  });

  test('handles network failure as status 0 Network Error', async () => {
    globalThis.fetch = (async () => {
      throw new Error('Failed to fetch (ECONNREFUSED)');
    }) as typeof fetch;

    await assert.rejects(
      async () => apiClient('/api/v1/test'),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.status, 0);
        assert.equal(err.statusText, 'Network Error');
        assert.match(err.message, /Failed to fetch/);
        return true;
      }
    );
  });
});

describe('5. Refresh Mutex Concurrency & Single-Flight Coordination', () => {
  beforeEach(() => {
    clearAccessToken();
    _resetRefreshMutexForTesting();
    (globalThis as unknown as { document: unknown }).document = mockDoc;
    mockDoc.cookie = `${CSRF_COOKIE_NAME}=valid_refresh_csrf; path=/`;
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    mockDoc.clear();
  });

  test('multiple simultaneous 401 responses share EXACTLY ONE refresh call and replay', async () => {
    setAccessToken('expired_token');

    let refreshCallCount = 0;
    let dataCallCount = 0;

    globalThis.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
      const urlStr = url.toString();

      if (urlStr.includes('/api/v1/auth/refresh')) {
        refreshCallCount++;
        // Small delay to simulate realistic network latency during which concurrent calls arrive
        await new Promise((resolve) => setTimeout(resolve, 25));
        return new Response(
          JSON.stringify({
            access_token: 'new_rotated_token',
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

      if (urlStr.includes('/api/v1/data')) {
        dataCallCount++;
        const headers = new Headers(init?.headers);
        const auth = headers.get('Authorization');

        if (auth === 'Bearer expired_token') {
          return new Response(
            JSON.stringify({ error: { message: 'Token has expired' } }),
            {
              status: 401,
              statusText: 'Unauthorized',
              headers: { 'Content-Type': 'application/json' },
            }
          );
        }

        if (auth === 'Bearer new_rotated_token') {
          return new Response(JSON.stringify({ data: 'success_payload' }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          });
        }
      }

      return new Response('Not Found', { status: 404 });
    }) as typeof fetch;

    // Dispatch 4 concurrent requests at the exact same instant
    const [res1, res2, res3, res4] = await Promise.all([
      apiClient<{ data: string }>('/api/v1/data'),
      apiClient<{ data: string }>('/api/v1/data'),
      apiClient<{ data: string }>('/api/v1/data'),
      apiClient<{ data: string }>('/api/v1/data'),
    ]);

    // Critical assertion: EXACTLY 1 refresh call was made despite 4 simultaneous 401s!
    assert.equal(refreshCallCount, 1);

    // Initial 4 calls (expired) + 4 replay calls (with new token) = 8 data calls
    assert.equal(dataCallCount, 8);

    // All callers received the successful replayed response
    assert.equal(res1.data, 'success_payload');
    assert.equal(res2.data, 'success_payload');
    assert.equal(res3.data, 'success_payload');
    assert.equal(res4.data, 'success_payload');

    // In-memory token was updated to the rotated token
    assert.equal(getAccessToken(), 'new_rotated_token');
  });

  test('retries at most once and does not infinitely loop if replayed request returns 401 again', async () => {
    setAccessToken('expired_token');

    let refreshCount = 0;
    let endpointCount = 0;

    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        refreshCount++;
        return new Response(
          JSON.stringify({
            access_token: 'fresh_token',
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

      endpointCount++;
      // Still returns 401 even with fresh token
      return new Response(
        JSON.stringify({ error: { message: 'Still unauthorized' } }),
        {
          status: 401,
          statusText: 'Unauthorized',
          headers: { 'Content-Type': 'application/json' },
        }
      );
    }) as typeof fetch;

    await assert.rejects(
      async () => apiClient('/api/v1/failing-endpoint'),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.status, 401);
        return true;
      }
    );

    // Refresh was invoked exactly once
    assert.equal(refreshCount, 1);
    // Endpoint was called twice: 1st initial + 1 retry, then stopped!
    assert.equal(endpointCount, 2);
  });

  test('clears in-memory access token when refresh fails', async () => {
    setAccessToken('expired_token');

    globalThis.fetch = (async (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes('/api/v1/auth/refresh')) {
        return new Response(
          JSON.stringify({ error: { message: 'Refresh token expired' } }),
          {
            status: 401,
            statusText: 'Unauthorized',
            headers: { 'Content-Type': 'application/json' },
          }
        );
      }

      return new Response(
        JSON.stringify({ error: { message: 'Token expired' } }),
        {
          status: 401,
          statusText: 'Unauthorized',
          headers: { 'Content-Type': 'application/json' },
        }
      );
    }) as typeof fetch;

    await assert.rejects(
      async () => apiClient('/api/v1/failing-endpoint'),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        return true;
      }
    );

    // In-memory token was purged on refresh failure
    assert.equal(getAccessToken(), null);
  });
});

describe('6. High-Level Authentication Functions', () => {
  beforeEach(() => {
    clearAccessToken();
    _resetRefreshMutexForTesting();
    (globalThis as unknown as { document: unknown }).document = mockDoc;
    mockDoc.cookie = `${CSRF_COOKIE_NAME}=csrf_test_val; path=/`;
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    mockDoc.clear();
  });

  test('login() sends client_type: "browser", sets in-memory token, and returns profile', async () => {
    let capturedBody: string | undefined;

    globalThis.fetch = (async (_url: string | URL | Request, init?: RequestInit) => {
      capturedBody = init?.body as string;
      const responsePayload: AuthTokenResponse = {
        access_token: 'login_issued_jwt_123',
        token_type: 'Bearer',
        expires_in: 900,
        refresh_token: null,
        csrf_token: 'csrf_login_tok',
        user: {
          id: 'user-uuid-1',
          email: 'alex@supportflow.ai',
          full_name: 'Alex Rivera',
          is_active: true,
          is_verified: true,
          created_at: '2026-11-20T10:00:00Z',
        },
      };
      return new Response(JSON.stringify(responsePayload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }) as typeof fetch;

    const res = await login({ email: 'alex@supportflow.ai', password: 'SecretPassword123!' });

    assert.equal(res.access_token, 'login_issued_jwt_123');
    assert.equal(res.user.email, 'alex@supportflow.ai');
    assert.equal(getAccessToken(), 'login_issued_jwt_123');

    const parsed = JSON.parse(capturedBody || '{}');
    assert.equal(parsed.client_type, 'browser');
    assert.equal(parsed.email, 'alex@supportflow.ai');
  });

  test('refreshSession() delegates to coordinateTokenRefresh and updates token', async () => {
    globalThis.fetch = (async () => {
      const responsePayload: TokenRefreshResponse = {
        access_token: 'refreshed_jwt_456',
        token_type: 'Bearer',
        expires_in: 900,
        refresh_token: null,
        csrf_token: 'new_csrf',
      };
      return new Response(JSON.stringify(responsePayload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }) as typeof fetch;

    const res = await refreshSession();
    assert.equal(res.access_token, 'refreshed_jwt_456');
    assert.equal(getAccessToken(), 'refreshed_jwt_456');
  });

  test('logout() calls server logout endpoint, sends X-CSRF-Token, and clears in-memory token', async () => {
    setAccessToken('active_session_jwt');
    let capturedHeaders: Headers | undefined;
    let capturedOptions: RequestInit | undefined;

    globalThis.fetch = (async (_url: string | URL | Request, init?: RequestInit) => {
      capturedOptions = init;
      capturedHeaders = new Headers(init?.headers);
      const responsePayload: MessageResponse = {
        message: 'Successfully logged out',
      };
      return new Response(JSON.stringify(responsePayload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }) as typeof fetch;

    const res = await logout();
    assert.equal(res.message, 'Successfully logged out');
    assert.ok(capturedHeaders);
    assert.equal(capturedHeaders.get('X-CSRF-Token'), 'csrf_test_val');
    assert.ok(capturedOptions);
    assert.equal(capturedOptions.credentials, 'include');
    assert.equal(getAccessToken(), null);
  });

  test('logout() throws when CSRF token is missing and prevents sending the network request', async () => {
    setAccessToken('active_session_jwt');
    // Clear cookies so CSRF token is missing
    mockDoc.clear();

    let fetchCalled = false;
    globalThis.fetch = (async () => {
      fetchCalled = true;
      return new Response(JSON.stringify({ message: 'Should not be called' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }) as typeof fetch;

    await assert.rejects(
      async () => logout(),
      /CSRF token is missing/
    );

    // Verify network request was NEVER dispatched
    assert.equal(fetchCalled, false);

    // Verify in-memory access token was cleared in finally block
    assert.equal(getAccessToken(), null);
  });

  test('logout() clears in-memory token even if server request fails with network error', async () => {
    setAccessToken('active_session_jwt');

    globalThis.fetch = (async () => {
      throw new Error('Server connection lost during logout');
    }) as typeof fetch;

    await assert.rejects(
      async () => logout(),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        return true;
      }
    );

    // Token must be wiped even on network error
    assert.equal(getAccessToken(), null);
  });

  test('getMe() sends Bearer token and returns user profile with memberships', async () => {
    setAccessToken('valid_user_jwt');
    let capturedHeaders: Headers | undefined;

    globalThis.fetch = (async (_url: string | URL | Request, init?: RequestInit) => {
      capturedHeaders = new Headers(init?.headers);
      const profile: UserProfileResponse = {
        id: 'user-uuid-1',
        email: 'alex@supportflow.ai',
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
      return new Response(JSON.stringify(profile), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }) as typeof fetch;

    const profile = await getMe();

    assert.ok(capturedHeaders);
    assert.equal(capturedHeaders.get('Authorization'), 'Bearer valid_user_jwt');
    assert.equal(profile.email, 'alex@supportflow.ai');
    assert.equal(profile.workspaces.length, 1);
    assert.equal(profile.workspaces[0].workspace_slug, 'acme-commerce');
  });
});
