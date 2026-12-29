/**
 * SupportFlow AI Authentication API Functions.
 *
 * Provides typed interaction methods for native FastAPI authentication endpoints:
 * - POST /api/v1/auth/login: Browser credential verification and cookie issuance.
 * - POST /api/v1/auth/refresh: Single-use rotation coordinated via mutex.
 * - POST /api/v1/auth/logout: Session revocation and cookie cleanup.
 * - GET  /api/v1/auth/me: User profile and workspace membership resolution.
 */

import { apiClient, coordinateTokenRefresh } from './client';
import { requireCsrfToken } from './csrf';
import { clearAccessToken, setAccessToken } from './token';
import type {
  AuthTokenResponse,
  MessageResponse,
  TokenRefreshResponse,
  UserProfileResponse,
} from '../types/auth';

/**
 * Authenticates user credentials against the FastAPI backend.
 *
 * Enforces client_type: "browser" so the backend issues:
 * 1. An HttpOnly refresh token cookie on path /api/v1/auth.
 * 2. A readable CSRF cookie on path /.
 *
 * Stores the short-lived access JWT strictly in memory.
 */
export async function login(credentials: {
  email: string;
  password: string;
}): Promise<AuthTokenResponse> {
  const response = await apiClient<AuthTokenResponse>('/api/v1/auth/login', {
    method: 'POST',
    body: {
      email: credentials.email,
      password: credentials.password,
      client_type: 'browser',
    },
    skipAuth: true,
  });

  if (response.access_token) {
    setAccessToken(response.access_token);
  }

  return response;
}

/**
 * Rotates the active session refresh token and obtains a new access token.
 *
 * Uses the shared single-flight refresh mutex to protect against token replay
 * race conditions when multiple components encounter expired sessions.
 */
export async function refreshSession(): Promise<TokenRefreshResponse> {
  return await coordinateTokenRefresh();
}

/**
 * Terminates the authenticated session and revokes the refresh token on the server.
 *
 * Explicitly validates presence of the readable CSRF token cookie before dispatching
 * the request to prevent sending unauthenticated or invalid logout requests.
 *
 * Clears the in-memory access token even if the server request encounters a network error,
 * but propagates server errors to prevent reporting false-positive logout success.
 */
export async function logout(): Promise<MessageResponse> {
  try {
    const csrfToken = requireCsrfToken();
    const response = await apiClient<MessageResponse>('/api/v1/auth/logout', {
      method: 'POST',
      headers: {
        'X-CSRF-Token': csrfToken,
      },
      body: {},
      skipAuth: true,
    });
    return response;
  } finally {
    clearAccessToken();
  }
}

/**
 * Retrieves the authenticated user profile and active workspace memberships.
 *
 * Automatically attaches the in-memory access token via Bearer Authorization header.
 */
export async function getMe(): Promise<UserProfileResponse> {
  return await apiClient<UserProfileResponse>('/api/v1/auth/me', {
    method: 'GET',
  });
}
