/**
 * SupportFlow AI CSRF Token Utilities.
 *
 * Safely parses the JavaScript-readable CSRF cookie set by the FastAPI backend
 * during authentication without logging or exposing sensitive tokens.
 */

export const CSRF_COOKIE_NAME = 'supportflow_csrf_token';

/**
 * Safely extracts the readable CSRF cookie value from document.cookie.
 *
 * Returns null if running in SSR environment, if document.cookie is empty,
 * or if the cookie is not present.
 */
export function getCsrfToken(): string | null {
  if (typeof document === 'undefined' || !document.cookie) {
    return null;
  }

  const cookies = document.cookie.split(';');
  for (let i = 0; i < cookies.length; i++) {
    const cookie = cookies[i].trim();
    if (cookie.startsWith(`${CSRF_COOKIE_NAME}=`)) {
      const rawValue = cookie.slice(CSRF_COOKIE_NAME.length + 1);
      try {
        return decodeURIComponent(rawValue);
      } catch {
        return rawValue;
      }
    }
  }

  return null;
}

/**
 * Retrieves the CSRF token or throws a descriptive error if missing.
 * Used for mutation operations (e.g., token refresh, logout) where the CSRF token
 * is strictly mandatory for double-submit origin verification.
 */
export function requireCsrfToken(): string {
  const token = getCsrfToken();
  if (!token) {
    throw new Error(
      'CSRF token is missing. Please authenticate or refresh your session.'
    );
  }
  return token;
}
