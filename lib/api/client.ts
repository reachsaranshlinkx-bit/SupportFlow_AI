/**
 * SupportFlow AI API Client with Mutex-Coordinated Token Refresh.
 *
 * Implements a centralized, typed HTTP client for browser environments adhering to:
 * - credentials: "include" for secure cookie transport.
 * - Authorization: Bearer <token> injection from in-memory token store.
 * - Double-submit X-CSRF-Token injection from document.cookie for mutating endpoints.
 * - Single-flight refresh mutex preventing concurrent refresh token replay collisions.
 * - Single-retry bounded resilience on HTTP 401.
 * - Preservation of HTTP error status codes and structured backend error payloads.
 */

import { getCsrfToken } from './csrf';
import { clearAccessToken, getAccessToken, setAccessToken } from './token';
import type { ApiErrorResponse, TokenRefreshResponse } from '../types/auth';

export class ApiError extends Error {
  readonly status: number;
  readonly statusText: string;
  readonly data: unknown;

  constructor(status: number, statusText: string, data: unknown, overrideMessage?: string) {
    let resolvedMessage = overrideMessage;

    if (!resolvedMessage && data && typeof data === 'object') {
      const errResponse = data as ApiErrorResponse;
      if (errResponse.error?.message) {
        resolvedMessage = errResponse.error.message;
      } else if (typeof errResponse.detail === 'string') {
        resolvedMessage = errResponse.detail;
      } else if (Array.isArray(errResponse.detail) && errResponse.detail.length > 0) {
        const first = errResponse.detail[0];
        if (typeof first === 'object' && first?.msg) {
          resolvedMessage = first.msg;
        }
      }
    }

    super(resolvedMessage || `HTTP ${status}: ${statusText}`);
    this.name = 'ApiError';
    this.status = status;
    this.statusText = statusText;
    this.data = data;
  }
}

export interface RequestOptions extends Omit<RequestInit, 'body'> {
  body?: unknown;
  skipAuth?: boolean;
  _isRetry?: boolean;
}

/**
 * Returns the configured backend API base URL without trailing slash.
 */
export function getApiBaseUrl(): string {
  const envUrl = process.env.NEXT_PUBLIC_API_URL;
  if (envUrl && typeof envUrl === 'string' && envUrl.trim()) {
    return envUrl.trim().replace(/\/+$/, '');
  }
  return 'http://localhost:8000';
}

/**
 * Stable Web Lock name for cross-tab refresh coordination.
 */
export const AUTH_REFRESH_LOCK_NAME = 'supportflow-auth-refresh';

/**
 * Singleton in-flight token refresh promise for the current tab.
 *
 * Guarantees that multiple concurrent 401 errors within the same tab share exactly ONE
 * refresh request, preventing duplicate rotation requests.
 */
let sharedRefreshPromise: Promise<TokenRefreshResponse> | null = null;

/**
 * Mutex-protected token refresh coordinator.
 *
 * Coordinates refresh requests across both the same tab (via shared in-flight promise)
 * and across multiple browser tabs (via the Web Locks API).
 *
 * 1. Acquires the exclusive Web Lock 'supportflow-auth-refresh' across browser tabs.
 * 2. Reads the fresh CSRF cookie ONLY AFTER acquiring the lock, ensuring any rotation
 *    performed by a preceding tab has updated the cookie jar.
 * 3. Falls back to same-tab mutex if the Web Locks API is unsupported in the current runtime.
 * 4. Returns the TokenRefreshResponse and updates the in-memory access token.
 * 5. Purges the in-memory access token if refresh fails.
 */
export async function coordinateTokenRefresh(): Promise<TokenRefreshResponse> {
  if (sharedRefreshPromise) {
    return sharedRefreshPromise;
  }

  sharedRefreshPromise = (async () => {
    try {
      const executeRefresh = async (): Promise<TokenRefreshResponse> => {
        // Read fresh CSRF cookie ONLY AFTER acquiring the cross-tab lock
        const csrfToken = getCsrfToken();
        if (!csrfToken) {
          throw new ApiError(
            403,
            'Forbidden',
            null,
            'CSRF token missing for session refresh'
          );
        }

        const refreshUrl = `${getApiBaseUrl()}/api/v1/auth/refresh`;
        const response = await fetch(refreshUrl, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRF-Token': csrfToken,
          },
          credentials: 'include',
          body: JSON.stringify({}),
        });

        if (!response.ok) {
          let errData: unknown = null;
          try {
            errData = await response.json();
          } catch {
            // Non-JSON error body fallback
          }
          throw new ApiError(response.status, response.statusText, errData);
        }

        const data = (await response.json()) as TokenRefreshResponse;
        if (!data.access_token) {
          throw new ApiError(
            500,
            'Internal Server Error',
            data,
            'Malformed refresh response: access_token missing'
          );
        }

        setAccessToken(data.access_token);
        return data;
      };

      // Cross-tab coordination: Acquire exclusive Web Lock before reading cookie and refreshing
      if (
        typeof navigator !== 'undefined' &&
        navigator.locks &&
        typeof navigator.locks.request === 'function'
      ) {
        return await navigator.locks.request(
          AUTH_REFRESH_LOCK_NAME,
          { mode: 'exclusive' },
          executeRefresh
        );
      }

      // Fallback: Web Locks API is unavailable (e.g. Node.js, older browsers, or insecure context)
      return await executeRefresh();
    } catch (err) {
      clearAccessToken();
      throw err;
    } finally {
      sharedRefreshPromise = null;
    }
  })();

  return sharedRefreshPromise;
}

/**
 * Reset shared refresh promise helper strictly for testing suites.
 */
export function _resetRefreshMutexForTesting(): void {
  sharedRefreshPromise = null;
}

/**
 * Centralized typed fetch API client.
 */
export async function apiClient<T>(
  endpoint: string,
  options: RequestOptions = {}
): Promise<T> {
  const { body, skipAuth = false, _isRetry = false, headers: customHeaders, ...restOptions } = options;

  const normalizedEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
  const fullUrl = `${getApiBaseUrl()}${normalizedEndpoint}`;

  const headers = new Headers(customHeaders || {});

  // 1. Serialize request body if JSON
  let processedBody: BodyInit | undefined = undefined;
  if (body !== undefined && body !== null) {
    if (body instanceof FormData || body instanceof URLSearchParams || body instanceof Blob) {
      processedBody = body;
    } else {
      if (!headers.has('Content-Type')) {
        headers.set('Content-Type', 'application/json');
      }
      processedBody = JSON.stringify(body);
    }
  }

  // 2. Attach Authorization Bearer token from in-memory store
  if (!skipAuth) {
    const token = getAccessToken();
    if (token && !headers.has('Authorization')) {
      headers.set('Authorization', `Bearer ${token}`);
    }
  }

  // 3. Attach X-CSRF-Token for mutating methods if not explicitly supplied
  const method = (restOptions.method || 'GET').toUpperCase();
  if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method) && !headers.has('X-CSRF-Token')) {
    const csrf = getCsrfToken();
    if (csrf) {
      headers.set('X-CSRF-Token', csrf);
    }
  }

  const fetchOptions: RequestInit = {
    ...restOptions,
    method,
    headers,
    credentials: 'include',
    body: processedBody,
  };

  let response: Response;
  try {
    response = await fetch(fullUrl, fetchOptions);
  } catch (networkError) {
    throw new ApiError(
      0,
      'Network Error',
      null,
      networkError instanceof Error ? networkError.message : 'Network request failed'
    );
  }

  // 4. Handle 401 Unauthorized with single-retry silent refresh coordination
  if (
    response.status === 401 &&
    !_isRetry &&
    !skipAuth &&
    !normalizedEndpoint.includes('/api/v1/auth/refresh')
  ) {
    try {
      await coordinateTokenRefresh();
      // Replay request at most once with the newly obtained token
      return await apiClient<T>(endpoint, {
        ...options,
        _isRetry: true,
      });
    } catch {
      // If refresh fails, fall through to throw original 401 error or parse current response
    }
  }

  // 5. Handle non-2xx HTTP responses
  if (!response.ok) {
    let errorData: unknown = null;
    const contentType = response.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      try {
        errorData = await response.json();
      } catch {
        // Fallback if JSON parsing fails
      }
    } else {
      try {
        errorData = await response.text();
      } catch {
        // Fallback
      }
    }

    throw new ApiError(response.status, response.statusText, errorData);
  }

  // 6. Handle HTTP 204 No Content or empty responses
  if (response.status === 204) {
    return undefined as unknown as T;
  }

  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    return (await response.json()) as T;
  }

  return (await response.text()) as unknown as T;
}
