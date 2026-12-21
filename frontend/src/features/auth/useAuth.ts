import { useCallback, useEffect, useState } from "react";

import { authApi } from "../../lib/api/auth.ts";
import type { AuthUser } from "../../lib/api/auth.ts";

export type AuthStatus = "loading" | "anonymous" | "authenticated";

export interface AuthState {
  readonly status: AuthStatus;
  readonly user: AuthUser | null;
  readonly isSigningOut: boolean;
  readonly signOut: () => Promise<void>;
}

/**
 * In-memory authentication state backed exclusively by `/auth/me` and
 * `/auth/logout`. Degrades quietly to anonymous mode when unauthenticated or
 * when the auth backend is temporarily unavailable so public reading stays
 * uninterrupted.
 */
export function useAuth(): AuthState {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<AuthUser | null>(null);
  const [isSigningOut, setIsSigningOut] = useState(false);

  useEffect(() => {
    const controller = new AbortController();

    async function loadSession(): Promise<void> {
      try {
        const current = await authApi.getCurrentUser({ signal: controller.signal });
        if (controller.signal.aborted) {
          return;
        }
        if (current) {
          setUser(current);
          setStatus("authenticated");
        } else {
          setUser(null);
          setStatus("anonymous");
        }
      } catch {
        if (!controller.signal.aborted) {
          setUser(null);
          setStatus("anonymous");
        }
      }
    }

    void loadSession();
    return () => controller.abort();
  }, []);

  const signOut = useCallback(async () => {
    if (!user || isSigningOut) {
      return;
    }
    setIsSigningOut(true);
    try {
      const result = await authApi.logout(user.csrf_token);
      setUser(null);
      setStatus("anonymous");
      if (
        result.logout_url &&
        (result.logout_url.startsWith("https://") || result.logout_url.startsWith("http://"))
      ) {
        window.location.assign(result.logout_url);
      }
    } catch {
      // Re-check session status if logout could not complete cleanly.
      try {
        const refreshed = await authApi.getCurrentUser();
        if (refreshed) {
          setUser(refreshed);
          setStatus("authenticated");
        } else {
          setUser(null);
          setStatus("anonymous");
        }
      } catch {
        setUser(null);
        setStatus("anonymous");
      }
    } finally {
      setIsSigningOut(false);
    }
  }, [isSigningOut, user]);

  return {
    status,
    user,
    isSigningOut,
    signOut,
  };
}
