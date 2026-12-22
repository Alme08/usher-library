import type { JSX, MouseEvent } from "react";

import { buildLoginUrl } from "../../lib/api/auth.ts";
import { buildProfilePath } from "../../lib/routing.ts";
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

  function handleProfileClick(event: MouseEvent<HTMLAnchorElement>): void {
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
    onNavigate(buildProfilePath());
  }

  if (auth.status === "authenticated" && auth.user) {
    const profileHref = buildProfilePath();
    return (
      <div className="auth-controls">
        <a
          href={profileHref}
          className={nameClass}
          title={`${auth.user.display_name} — Reader profile`}
          onClick={handleProfileClick}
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
