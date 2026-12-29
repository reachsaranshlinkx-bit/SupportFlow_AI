/**
 * SupportFlow AI In-Memory Access Token Store.
 *
 * Stores the short-lived JWT access token strictly in JavaScript heap memory.
 * Never writes or exposes tokens to localStorage, sessionStorage, IndexedDB,
 * or client-accessible cookies, mitigating token persistence and XSS exfiltration risks.
 */

import 'client-only';

type TokenChangeListener = (token: string | null) => void;

let inMemoryAccessToken: string | null = null;
const changeListeners = new Set<TokenChangeListener>();

/**
 * Retrieves the current in-memory access token.
 */
export function getAccessToken(): string | null {
  return inMemoryAccessToken;
}

/**
 * Sets or rotates the current in-memory access token and notifies registered listeners.
 */
export function setAccessToken(token: string | null): void {
  inMemoryAccessToken = token && typeof token === 'string' && token.trim() ? token.trim() : null;
  for (const listener of changeListeners) {
    try {
      listener(inMemoryAccessToken);
    } catch {
      // Prevent errors in external listeners from breaking token mutation
    }
  }
}

/**
 * Clears the in-memory access token.
 */
export function clearAccessToken(): void {
  setAccessToken(null);
}

/**
 * Subscribes a listener to in-memory access token changes.
 * Returns an unsubscribe callback.
 */
export function onAccessTokenChange(listener: TokenChangeListener): () => void {
  changeListeners.add(listener);
  return () => {
    changeListeners.delete(listener);
  };
}
