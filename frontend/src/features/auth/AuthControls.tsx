import { useEffect, useId, useRef, useState } from "react";
import type { JSX, MouseEvent } from "react";

import {
  ChevronDownIcon,
  LogOutIcon,
  ShieldIcon,
  UserIcon,
} from "../../components/Icons.tsx";
import { buildLoginUrl } from "../../lib/api/auth.ts";
import { DEFAULT_INK_STYLE_SLUG } from "../../lib/api/profile.ts";
import { buildAdminPath, buildProfilePath } from "../../lib/routing.ts";
import type { AuthState } from "./useAuth.ts";

interface AuthControlsProps {
  readonly auth: AuthState;
  readonly returnTo: string;
  readonly surface: "desk" | "paper";
  readonly onNavigate?: (path: string) => void;
}

/**
 * Quiet authentication menu for Library, Reader, Profile, and Moderation headers.
 * Collapses Reader identity, Moderation (ADMIN only), and Sign out under a single
 * calm reader anchor so topbars stay uncluttered around the book.
 */
export function AuthControls({
  auth,
  returnTo,
  surface,
  onNavigate,
}: AuthControlsProps): JSX.Element | null {
  const [menuOpen, setMenuOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuId = useId();

  useEffect(() => {
    if (!menuOpen) {
      return;
    }

    function handlePointerDown(event: globalThis.MouseEvent): void {
      if (
        containerRef.current &&
        event.target instanceof Node &&
        !containerRef.current.contains(event.target)
      ) {
        setMenuOpen(false);
      }
    }

    function handleKeyDown(event: KeyboardEvent): void {
      if (event.key === "Escape") {
        setMenuOpen(false);
        triggerRef.current?.focus();
      }
    }

    document.addEventListener("mousedown", handlePointerDown);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [menuOpen]);

  if (auth.status === "loading") {
    return null;
  }

  const isPaper = surface === "paper";
  const currentPath = typeof window !== "undefined" ? window.location.pathname : "";

  function handleClientLink(event: MouseEvent<HTMLAnchorElement>, path: string): void {
    setMenuOpen(false);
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
    const inkSlug = auth.profile?.ink_style?.slug ?? DEFAULT_INK_STYLE_SLUG;

    return (
      <div ref={containerRef} className="auth-menu-wrap">
        <button
          ref={triggerRef}
          type="button"
          className={
            isPaper
              ? "nav-link nav-link--paper auth-menu-trigger"
              : "nav-link auth-menu-trigger"
          }
          aria-expanded={menuOpen}
          aria-haspopup="menu"
          aria-controls={menuId}
          onClick={() => setMenuOpen((prev) => !prev)}
        >
          <span
            className="auth-ink-dot"
            data-ink-swatch={inkSlug}
            aria-hidden="true"
          />
          <span className="auth-reader-label">{auth.user.display_name}</span>
          <ChevronDownIcon
            className={menuOpen ? "auth-chevron auth-chevron--open" : "auth-chevron"}
          />
        </button>

        {menuOpen && (
          <div
            id={menuId}
            className={isPaper ? "auth-popover auth-popover--paper" : "auth-popover"}
            role="menu"
            aria-label="Reader account"
          >
            <div className="auth-popover-header">
              <span className="auth-popover-name">{auth.user.display_name}</span>
              <span className="auth-popover-handle">@{auth.user.username}</span>
            </div>

            <a
              href={profileHref}
              role="menuitem"
              className="auth-popover-item"
              aria-current={currentPath === profileHref ? "page" : undefined}
              onClick={(event) => handleClientLink(event, profileHref)}
            >
              <UserIcon />
              <span>Reader identity</span>
            </a>

            {auth.user.role === "ADMIN" && (
              <a
                href={adminHref}
                role="menuitem"
                className="auth-popover-item"
                aria-current={currentPath === adminHref ? "page" : undefined}
                onClick={(event) => handleClientLink(event, adminHref)}
              >
                <ShieldIcon />
                <span>Moderation desk</span>
              </a>
            )}

            <hr className="auth-popover-rule" />

            <button
              type="button"
              role="menuitem"
              className="auth-popover-item auth-popover-item--signout"
              disabled={auth.isSigningOut}
              onClick={() => {
                setMenuOpen(false);
                void auth.signOut();
              }}
            >
              <LogOutIcon />
              <span>{auth.isSigningOut ? "Signing out…" : "Sign out"}</span>
            </button>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="auth-controls">
      <a
        href={buildLoginUrl(returnTo)}
        className={isPaper ? "nav-signin nav-signin--paper" : "nav-signin"}
      >
        Sign in
      </a>
    </div>
  );
}
