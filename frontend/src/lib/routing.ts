/**
 * Lightweight client-side route parsing and path builders for the public reader.
 *
 * Kept framework-free so route contracts are verified directly with `node --test`
 * and shared cleanly between links and History API navigation.
 */

export type AppRoute =
  | { readonly kind: "library" }
  | { readonly kind: "book"; readonly slug: string }
  | { readonly kind: "profile" }
  | { readonly kind: "admin" }
  | { readonly kind: "not_found"; readonly pathname: string };

export function parseRoute(pathname: string): AppRoute {
  const normalized = pathname.trim() === "" ? "/" : pathname;
  if (normalized === "/") {
    return { kind: "library" };
  }

  const trimmed = normalized.endsWith("/") ? normalized.slice(0, -1) : normalized;
  const segments = trimmed.split("/").filter(Boolean);

  if (segments.length === 1 && segments[0] === "profile") {
    return { kind: "profile" };
  }

  if (segments.length === 1 && segments[0] === "admin") {
    return { kind: "admin" };
  }

  if (segments.length === 2 && segments[0] === "books" && segments[1]) {
    try {
      const slug = decodeURIComponent(segments[1]);
      if (slug.trim().length > 0) {
        return { kind: "book", slug };
      }
    } catch {
      return { kind: "not_found", pathname: normalized };
    }
  }

  return { kind: "not_found", pathname: normalized };
}

export function buildLibraryPath(): string {
  return "/";
}

export function buildBookPath(slug: string): string {
  return `/books/${encodeURIComponent(slug)}`;
}

export function buildProfilePath(): string {
  return "/profile";
}

export function buildAdminPath(): string {
  return "/admin";
}
