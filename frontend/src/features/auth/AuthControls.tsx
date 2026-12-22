import type { JSX, MouseEvent } from "react";

import { buildLoginUrl } from "../../lib/api/auth.ts";
import { buildAdminPath, buildProfilePath } from "../../lib/routing.ts";
import type { AuthState } from "./useAuth.ts";

interface AuthControlsProps {
  readonly auth: AuthState;
  readonly returnTo: string;
  readonly surface: "desk" | "paper";
  readonly onNavigate?: (path: string) => void;
}

/**
 * Quiet authentication entry point for Library, Reader, and Profile headers.
 * Keeps the book as the focal point while letting readers access their profile
 * or sign in/out cleanly.
 */
export function AuthControls({
  auth,
  returnTo,
  surface,
  onNavigate,
}: AuthControlsProps): JSX.Element | null {
  if (auth.status === "loading") {
    return null;
  }

  const controlClass =
    surface === "paper" ? "ghost-control ghost-control--paper" : "ghost-control";
  const nameClass =
    surface === "paper"
      ? "auth-reader-name auth-reader-name--paper"
      : "auth-reader-name";

  function handleClientLink(event: MouseEvent<HTMLAnchorElement>, path: string): void {
    if (
      !onNavigate ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey ||
      event.button !== 0
    ) {
      return;
    }
    event.preventDefault();
    onNavigate(path);
  }

  if (auth.status === "authenticated" && auth.user) {
    const profileHref = buildProfilePath();
    const adminHref = buildAdminPath();
    return (
      <div className="auth-controls">
        {auth.user.role === "ADMIN" && (
          <a
            href={adminHref}
            className={controlClass}
            onClick={(event) => handleClientLink(event, adminHref)}
          >
            Moderation
          </a>
        )}
        <a
          href={profileHref}
          className={nameClass}
          title={`${auth.user.display_name} — Reader profile`}
          onClick={(event) => handleClientLink(event, profileHref)}
        >
          {auth.user.display_name}
        </a>
        <button
          type="button"
          className={controlClass}
          onClick={() => void auth.signOut()}
          disabled={auth.isSigningOut}
        >
          {auth.isSigningOut ? "Signing out…" : "Sign out"}
        </button>
      </div>
    );
  }

  return (
    <div className="auth-controls">
      <a href={buildLoginUrl(returnTo)} className={controlClass}>
        Sign in
      </a>
    </div>
  );
}
