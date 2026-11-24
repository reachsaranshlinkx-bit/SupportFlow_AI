/**
 * SupportFlow AI Login Validation & Redirect Utilities.
 *
 * Implements pure, isolated security logic for:
 * - Strict open-redirect defense and local redirect sanitization.
 * - Email and password client-side validation rules.
 * - HTTP status code error mapping (401, 403, 429, 5xx, network error).
 */

export interface LoginFormValues {
  email: string;
  password: string;
  rememberMe?: boolean;
}

export interface LoginFormErrors {
  email?: string;
  password?: string;
}

export interface MappedAuthError {
  field?: 'email' | 'password';
  message: string;
  isRetryable: boolean;
}

/**
 * Standard RFC-compliant email regular expression for client-side format checks.
 */
export const EMAIL_REGEX = /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.[a-zA-Z]{2,}$/;

/**
 * Validates email format and requiredness.
 */
export function validateEmail(email: string | null | undefined): string | null {
  if (!email || !email.trim()) {
    return 'Email is required.';
  }
  const trimmed = email.trim();
  if (trimmed.includes('..') || !EMAIL_REGEX.test(trimmed)) {
    return 'Please enter a valid email address.';
  }
  return null;
}

/**
 * Validates password non-emptiness.
 */
export function validatePassword(password: string | null | undefined): string | null {
  if (!password || !password.trim()) {
    return 'Password is required.';
  }
  return null;
}

/**
 * Validates full login form inputs.
 */
export function validateLoginForm(values: {
  email?: string;
  password?: string;
}): { isValid: boolean; errors: LoginFormErrors } {
  const errors: LoginFormErrors = {};

  const emailError = validateEmail(values.email);
  if (emailError) {
    errors.email = emailError;
  }

  const passwordError = validatePassword(values.password);
  if (passwordError) {
    errors.password = passwordError;
  }

  return {
    isValid: Object.keys(errors).length === 0,
    errors,
  };
}

/**
 * Sanitizes a redirect query parameter to prevent open-redirect vulnerabilities.
 *
 * Rules:
 * 1. Must be a non-empty string.
 * 2. Must start with a single '/' and not with '//', '/\\', or '\\'.
 * 3. Cannot contain external origins, protocol-relative domains, or javascript:/data: schemes.
 * 4. Cannot contain backslashes anywhere in the pathname.
 * 5. Rejects redirecting to '/login' to avoid infinite redirect loops.
 * 6. Preserves valid relative path, query parameters, and hash fragments.
 * 7. Falls back to defaultPath (default: '/dashboard') upon any violation.
 */
export function getSafeRedirectUrl(
  redirectParam: string | null | undefined,
  defaultPath: string = '/dashboard'
): string {
  if (!redirectParam || typeof redirectParam !== 'string') {
    return defaultPath;
  }

  const trimmed = redirectParam.trim();
  if (!trimmed) {
    return defaultPath;
  }

  // Reject paths that do not start with '/' or start with protocol-relative '//' or contain any backslashes
  if (
    !trimmed.startsWith('/') ||
    trimmed.startsWith('//') ||
    trimmed.includes('\\')
  ) {
    return defaultPath;
  }

  try {
    // Parse using dummy base to test parsing behavior
    const parsed = new URL(trimmed, 'http://localhost');

    // Reject if origin changed (e.g. scheme injection or host override)
    if (parsed.origin !== 'http://localhost') {
      return defaultPath;
    }

    // Reject protocol-relative or backslash-escaped pathnames
    if (
      !parsed.pathname.startsWith('/') ||
      parsed.pathname.startsWith('//') ||
      parsed.pathname.includes('\\')
    ) {
      return defaultPath;
    }

    // Reject self-redirects to /login to prevent infinite loops
    if (parsed.pathname === '/login') {
      return defaultPath;
    }

    // Return the sanitized relative path + query + hash
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return defaultPath;
  }
}

/**
 * Maps raw API or network errors into clear, secure user-facing messages.
 * Prevents sensitive backend detail leakage while categorizing:
 * - HTTP 401: Invalid email or password.
 * - HTTP 403: Inactive account vs other authorization failure.
 * - HTTP 429: Account lockout or rate-limit message.
 * - HTTP 5xx / Network Error: Retryable service error.
 */
export function mapAuthError(error: unknown): MappedAuthError {
  if (error && typeof error === 'object' && 'status' in error) {
    const apiErr = error as { status: number; message?: string; data?: unknown };
    const status = apiErr.status;

    if (status === 401) {
      return {
        field: 'password',
        message: 'Invalid email or password.',
        isRetryable: true,
      };
    }

    if (status === 403) {
      const msg = typeof apiErr.message === 'string' ? apiErr.message.toLowerCase() : '';
      if (msg.includes('inactive') || msg.includes('disabled')) {
        return {
          message: 'Your account is inactive. Please contact your workspace administrator.',
          isRetryable: false,
        };
      }
      return {
        message: 'Access denied. You do not have permission to access this resource.',
        isRetryable: false,
      };
    }

    if (status === 429) {
      const backendMessage =
        apiErr.message && !apiErr.message.startsWith('HTTP ')
          ? apiErr.message
          : 'Account temporarily locked due to too many failed attempts. Please try again later.';
      return {
        message: backendMessage,
        isRetryable: false,
      };
    }

    if (status === 0 || status >= 500) {
      return {
        message: 'Unable to connect to the authentication service. Please check your connection and try again.',
        isRetryable: true,
      };
    }
  }

  if (error instanceof Error) {
    const lower = error.message.toLowerCase();
    if (lower.includes('fetch') || lower.includes('network')) {
      return {
        message: 'Unable to connect to the authentication service. Please check your connection and try again.',
        isRetryable: true,
      };
    }
    return {
      message: error.message || 'An unexpected error occurred during sign in. Please try again.',
      isRetryable: true,
    };
  }

  return {
    message: 'An unexpected error occurred during sign in. Please try again.',
    isRetryable: true,
  };
}

/**
 * Constructs a safe redirect URL to /login preserving the requested internal path and query string.
 * Avoids creating redirect loops if the current pathname is already /login.
 */
export function createLoginRedirectUrl(
  pathname: string | null | undefined,
  searchParams?: string | URLSearchParams | null
): string {
  if (!pathname || pathname === '/login' || pathname.startsWith('/login?')) {
    return '/login';
  }

  let queryStr = '';
  if (typeof searchParams === 'string') {
    queryStr = searchParams.startsWith('?') ? searchParams.slice(1) : searchParams;
  } else if (searchParams && typeof searchParams.toString === 'function') {
    queryStr = searchParams.toString();
  }

  const fullPath = queryStr ? `${pathname}?${queryStr}` : pathname;

  if (fullPath === '/' || fullPath === '/dashboard') {
    return '/login';
  }

  return `/login?redirect=${encodeURIComponent(fullPath)}`;
}
