import type { JSX } from "react";

import { buildLoginUrl } from "../../lib/api/auth.ts";
import type { AuthState } from "./useAuth.ts";

interface AuthControlsProps {
  readonly auth: AuthState;
  readonly returnTo: string;
  readonly surface: "desk" | "paper";
}

/**
 * Quiet authentication entry point for Library and Reader headers.
 * Keeps the book as the focal point while letting readers sign in or out.
 */
export function AuthControls({ auth, returnTo, surface }: AuthControlsProps): JSX.Element | null {
  if (auth.status === "loading") {
    return null;
  }

  const controlClass =
    surface === "paper" ? "ghost-control ghost-control--paper" : "ghost-control";
  const nameClass =
    surface === "paper" ? "auth-reader-name auth-reader-name--paper" : "auth-reader-name";

  if (auth.status === "authenticated" && auth.user) {
    return (
      <div className="auth-controls">
        <span className={nameClass} title={auth.user.display_name}>
          {auth.user.display_name}
        </span>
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
