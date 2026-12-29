'use client';

import { useContext } from 'react';
import { AuthContext, type AuthContextValue } from './auth-context';

/**
 * Accesses the global SupportFlow authentication state and lifecycle actions.
 *
 * @throws Error if invoked outside the tree of an `<AuthProvider>`.
 */
export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}
