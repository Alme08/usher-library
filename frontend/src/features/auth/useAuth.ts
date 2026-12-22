import { useCallback, useEffect, useState } from "react";

import { authApi } from "../../lib/api/auth.ts";
import type { AuthUser } from "../../lib/api/auth.ts";
import { DEFAULT_PAPER_TEXTURE_SLUG, profileApi } from "../../lib/api/profile.ts";
import type { ReaderProfile } from "../../lib/api/profile.ts";

export type AuthStatus = "loading" | "anonymous" | "authenticated";

export interface AuthState {
  readonly status: AuthStatus;
  readonly user: AuthUser | null;
  readonly profile: ReaderProfile | null;
  readonly paperTextureSlug: string;
  readonly isSigningOut: boolean;
  readonly signOut: () => Promise<void>;
  readonly applyUpdatedProfile: (nextProfile: ReaderProfile) => void;
}

/**
 * In-memory authentication and reader-profile state backed exclusively by
 * `/auth/me`, `/auth/logout`, and `/api/v1/users/me`. Degrades quietly to
 * anonymous mode when unauthenticated or degraded so public reading stays
 * uninterrupted.
 */
export function useAuth(): AuthState {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<AuthUser | null>(null);
  const [profile, setProfile] = useState<ReaderProfile | null>(null);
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
          try {
            const loadedProfile = await profileApi.getMyProfile({
              signal: controller.signal,
            });
            if (!controller.signal.aborted) {
              setProfile(loadedProfile);
            }
          } catch {
            // Keep default reading paper if profile lookup temporarily fails.
          }
        } else {
          setUser(null);
          setProfile(null);
          setStatus("anonymous");
        }
      } catch {
        if (!controller.signal.aborted) {
          setUser(null);
          setProfile(null);
          setStatus("anonymous");
        }
      }
    }

    void loadSession();
    return () => controller.abort();
  }, []);

  const applyUpdatedProfile = useCallback((nextProfile: ReaderProfile) => {
    setProfile(nextProfile);
    setUser((prev) =>
      prev
        ? {
            ...prev,
            username: nextProfile.username,
            display_name: nextProfile.display_name,
          }
        : prev,
    );
  }, []);

  const signOut = useCallback(async () => {
    if (!user || isSigningOut) {
      return;
    }
    setIsSigningOut(true);
    try {
      const result = await authApi.logout(user.csrf_token);
      setUser(null);
      setProfile(null);
      setStatus("anonymous");
      if (
        result.logout_url &&
        (result.logout_url.startsWith("https://") || result.logout_url.startsWith("http://"))
      ) {
        window.location.assign(result.logout_url);
      }
    } catch {
      try {
        const refreshed = await authApi.getCurrentUser();
        if (refreshed) {
          setUser(refreshed);
          setStatus("authenticated");
        } else {
          setUser(null);
          setProfile(null);
          setStatus("anonymous");
        }
      } catch {
        setUser(null);
        setProfile(null);
        setStatus("anonymous");
      }
    } finally {
      setIsSigningOut(false);
    }
  }, [isSigningOut, user]);

  const paperTextureSlug =
    status === "authenticated"
      ? (profile?.paper_texture?.slug ?? DEFAULT_PAPER_TEXTURE_SLUG)
      : DEFAULT_PAPER_TEXTURE_SLUG;

  return {
    status,
    user,
    profile,
    paperTextureSlug,
    isSigningOut,
    signOut,
    applyUpdatedProfile,
  };
}
