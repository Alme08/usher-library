import { useCallback, useEffect, useState } from "react";
import type { JSX, MouseEvent } from "react";

import { appInfo } from "./appInfo.ts";
import { AdminView } from "./features/admin/AdminView.tsx";
import { useAuth } from "./features/auth/useAuth.ts";
import { ProfileView } from "./features/profile/ProfileView.tsx";
import { LibraryView } from "./features/reader/LibraryView.tsx";
import { ReaderView } from "./features/reader/ReaderView.tsx";
import { buildLibraryPath, parseRoute } from "./lib/routing.ts";

/**
 * Root application component coordinating lightweight History API routing
 * between the public library cover (`/`) and direct book reading (`/books/:slug`).
 */
export default function App(): JSX.Element {
  const [pathname, setPathname] = useState<string>(() => window.location.pathname);
  const auth = useAuth();

  useEffect(() => {
    const handlePopState = (): void => {
      setPathname(window.location.pathname);
    };
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  const navigate = useCallback((nextPath: string) => {
    if (nextPath !== window.location.pathname) {
      window.history.pushState(null, "", nextPath);
      setPathname(nextPath);
      window.scrollTo({ top: 0 });
    }
  }, []);

  const route = parseRoute(pathname);

  useEffect(() => {
    if (route.kind === "not_found") {
      document.title = `Page not found — ${appInfo.name}`;
    }
  }, [route.kind]);

  if (route.kind === "library") {
    return <LibraryView auth={auth} onNavigate={navigate} />;
  }

  if (route.kind === "book") {
    return <ReaderView slug={route.slug} auth={auth} onNavigate={navigate} />;
  }

  if (route.kind === "profile") {
    return <ProfileView auth={auth} onNavigate={navigate} />;
  }

  if (route.kind === "admin") {
    return <AdminView auth={auth} onNavigate={navigate} />;
  }

  function handleReturnHome(event: MouseEvent<HTMLAnchorElement>): void {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
      return;
    }
    event.preventDefault();
    navigate(buildLibraryPath());
  }

  return (
    <div className="status-panel">
      <div className="status-sheet">
        <h1>Page not found</h1>
        <p>The requested address is not part of the reading room.</p>
        <div className="status-actions">
          <a
            href={buildLibraryPath()}
            className="editorial-button"
            onClick={handleReturnHome}
          >
            Return to library
          </a>
        </div>
      </div>
    </div>
  );
}
