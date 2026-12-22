/**
 * Typed HTTP client for reference styles (`/api/v1/styles`) and authenticated
 * reader profile management (`/api/v1/users/me`).
 */

import type { UserRole, UserStatus } from "./auth.ts";

export const DEFAULT_HANDWRITING_SLUG = "editorial-italic";
export const DEFAULT_INK_STYLE_SLUG = "iron-gall";
export const DEFAULT_PAPER_TEXTURE_SLUG = "warm-rag";

export interface StyleOption {
  readonly id: string;
  readonly slug: string;
  readonly display_name: string;
  readonly asset_path: string;
}

export interface StyleCatalog {
  readonly handwriting_fonts: readonly StyleOption[];
  readonly ink_styles: readonly StyleOption[];
  readonly paper_textures: readonly StyleOption[];
}

export interface ReaderProfile {
  readonly id: string;
  readonly username: string;
  readonly display_name: string;
  readonly role: UserRole;
  readonly status: UserStatus;
  readonly handwriting_font: StyleOption | null;
  readonly ink_style: StyleOption | null;
  readonly paper_texture: StyleOption | null;
  readonly created_at: string;
  readonly updated_at: string;
}

export interface UpdateProfileInput {
  readonly username?: string;
  readonly display_name?: string;
  readonly handwriting_font_id?: string | null;
  readonly ink_style_id?: string | null;
  readonly paper_texture_id?: string | null;
}

interface ApiErrorPayload {
  readonly error?: {
    readonly code?: unknown;
    readonly message?: unknown;
  };
}

export class ProfileApiError extends Error {
  readonly status: number | null;
  readonly code: string;

  constructor(message: string, options: { status: number | null; code: string }) {
    super(message);
    this.name = "ProfileApiError";
    this.status = options.status;
    this.code = options.code;
  }
}

export interface ProfileApiClient {
  getStyles(options?: {
    readonly bypassCache?: boolean;
    readonly signal?: AbortSignal;
  }): Promise<StyleCatalog>;
  getMyProfile(options?: { readonly signal?: AbortSignal }): Promise<ReaderProfile>;
  updateMyProfile(input: UpdateProfileInput, csrfToken: string): Promise<ReaderProfile>;
  clearCache(): void;
}

function isAbortError(error: unknown): boolean {
  return (
    (error instanceof DOMException && error.name === "AbortError") ||
    (error instanceof Error && error.name === "AbortError")
  );
}

async function parseErrorEnvelope(response: Response): Promise<ProfileApiError> {
  let code = "http_error";
  let message = `Request failed with status ${response.status}.`;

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
    // Non-JSON responses fall back to the HTTP status message.
  }

  return new ProfileApiError(message, { status: response.status, code });
}

export function createProfileApiClient(options?: {
  readonly fetchFn?: typeof fetch;
}): ProfileApiClient {
  const fetchFn = options?.fetchFn ?? ((...args: Parameters<typeof fetch>) => fetch(...args));
  let cachedStyles: StyleCatalog | null = null;

  async function getStyles(reqOptions?: {
    readonly bypassCache?: boolean;
    readonly signal?: AbortSignal;
  }): Promise<StyleCatalog> {
    if (!reqOptions?.bypassCache && cachedStyles !== null) {
      return cachedStyles;
    }

    let response: Response;
    try {
      response = await fetchFn("/api/v1/styles", {
        method: "GET",
        headers: { Accept: "application/json" },
        signal: reqOptions?.signal,
      });
    } catch (error: unknown) {
      if (isAbortError(error)) {
        throw error;
      }
      throw new ProfileApiError("Unable to load available reader styles.", {
        status: null,
        code: "network_error",
      });
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }

    const catalog = (await response.json()) as StyleCatalog;
    cachedStyles = catalog;
    return catalog;
  }

  async function getMyProfile(reqOptions?: {
    readonly signal?: AbortSignal;
  }): Promise<ReaderProfile> {
    let response: Response;
    try {
      response = await fetchFn("/api/v1/users/me", {
        method: "GET",
        credentials: "same-origin",
        headers: { Accept: "application/json" },
        signal: reqOptions?.signal,
      });
    } catch (error: unknown) {
      if (isAbortError(error)) {
        throw error;
      }
      throw new ProfileApiError("Unable to load your reader profile.", {
        status: null,
        code: "network_error",
      });
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }

    return (await response.json()) as ReaderProfile;
  }

  async function updateMyProfile(
    input: UpdateProfileInput,
    csrfToken: string,
  ): Promise<ReaderProfile> {
    let response: Response;
    try {
      response = await fetchFn("/api/v1/users/me", {
        method: "PATCH",
        credentials: "same-origin",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify(input),
      });
    } catch {
      throw new ProfileApiError("Unable to save your reader profile.", {
        status: null,
        code: "network_error",
      });
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }

    return (await response.json()) as ReaderProfile;
  }

  function clearCache(): void {
    cachedStyles = null;
  }

  return {
    getStyles,
    getMyProfile,
    updateMyProfile,
    clearCache,
  };
}

export const profileApi: ProfileApiClient = createProfileApiClient();
