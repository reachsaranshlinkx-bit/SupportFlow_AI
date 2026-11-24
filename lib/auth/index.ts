'use client';

export {
  AuthContext,
  AuthProvider,
  AUTH_SYNC_CHANNEL_NAME,
} from './auth-context';
export type { AuthStatus, AuthContextValue } from './auth-context';
export { useAuth } from './use-auth';
export {
  EMAIL_REGEX,
  validateEmail,
  validatePassword,
  validateLoginForm,
  getSafeRedirectUrl,
  createLoginRedirectUrl,
  mapAuthError,
  type LoginFormValues,
  type LoginFormErrors,
  type MappedAuthError,
} from './login-utils';
