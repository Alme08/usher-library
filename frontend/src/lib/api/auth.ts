/**
 * Typed HTTP client for the backend-mediated `/auth/*` endpoints.
 *
 * Uses relative `/auth/...` paths with `credentials: "same-origin"` so
 * `HttpOnly` session cookies work seamlessly across Vite dev proxy and Caddy
 * in production. Tokens and session identifiers are never stored in browser
 * Web Storage.
 */

export type UserRole = "READER" | "ADMIN";
export type UserStatus = "active" | "suspended";

export interface AuthUser {
  readonly id: string;
  readonly username: string;
  readonly display_name: string;
  readonly role: UserRole;
  readonly status: UserStatus;
  readonly csrf_token: string;
}

export interface LogoutResult {
  readonly status: string;
  readonly logout_url: string | null;
}

interface ApiErrorPayload {
  readonly error?: {
    readonly code?: unknown;
    readonly message?: unknown;
  };
}

export class AuthApiError extends Error {
  readonly status: number | null;
  readonly code: string;

  constructor(message: string, options: { status: number | null; code: string }) {
    super(message);
    this.name = "AuthApiError";
    this.status = options.status;
    this.code = options.code;
  }
}

export interface AuthApiClient {
  getCurrentUser(options?: { readonly signal?: AbortSignal }): Promise<AuthUser | null>;
  logout(csrfToken: string): Promise<LogoutResult>;
}

/**
 * Build the backend login redirect URL, keeping `return_to` strictly limited
 * to safe relative in-app paths.
 */
export function buildLoginUrl(returnTo?: string): string {
  if (!returnTo) {
    return "/auth/login";
  }
  const trimmed = returnTo.trim();
  if (!trimmed.startsWith("/") || trimmed.startsWith("//") || trimmed.includes("\\")) {
    return "/auth/login";
  }
  return `/auth/login?return_to=${encodeURIComponent(trimmed)}`;
}

function isAbortError(error: unknown): boolean {
  return (
    (error instanceof DOMException && error.name === "AbortError") ||
    (error instanceof Error && error.name === "AbortError")
  );
}

async function parseErrorEnvelope(response: Response): Promise<AuthApiError> {
  let code = response.status === 401 ? "unauthenticated" : "http_error";
  let message = `Authentication request failed with status ${response.status}.`;

  try {
    const body = (await response.json()) as ApiErrorPayload;
    if (body && typeof body === "object" && body.error && typeof body.error === "object") {
      if (typeof body.error.code === "string" && body.error.code.length > 0) {
        code = body.error.code;
      }
      if (typeof body.error.message === "string" && body.error.message.length > 0) {
        message = body.error.message;
      }
    }
  } catch {
    // Non-JSON proxy responses fall back to the HTTP status message.
  }

  return new AuthApiError(message, { status: response.status, code });
}

export function createAuthApiClient(options?: {
  readonly fetchFn?: typeof fetch;
}): AuthApiClient {
  const fetchFn = options?.fetchFn ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  async function getCurrentUser(reqOptions?: {
    readonly signal?: AbortSignal;
  }): Promise<AuthUser | null> {
    let response: Response;
    try {
      response = await fetchFn("/auth/me", {
        method: "GET",
        credentials: "same-origin",
        headers: { Accept: "application/json" },
        signal: reqOptions?.signal,
      });
    } catch (error: unknown) {
      if (isAbortError(error)) {
        throw error;
      }
      throw new AuthApiError("Unable to reach the authentication service.", {
        status: null,
        code: "network_error",
      });
    }

    if (response.status === 401) {
      return null;
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }

    return (await response.json()) as AuthUser;
  }

  async function logout(csrfToken: string): Promise<LogoutResult> {
    let response: Response;
    try {
      response = await fetchFn("/auth/logout", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          Accept: "application/json",
          "X-CSRF-Token": csrfToken,
        },
      });
    } catch {
      throw new AuthApiError("Unable to reach the authentication service.", {
        status: null,
        code: "network_error",
      });
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }

    return (await response.json()) as LogoutResult;
  }

  return {
    getCurrentUser,
    logout,
  };
}

export const authApi: AuthApiClient = createAuthApiClient();
