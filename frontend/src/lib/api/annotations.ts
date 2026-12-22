/**
 * Typed HTTP client for public chapter annotations and CSRF-protected
 * annotation CRUD (`/api/v1/annotations`).
 */

import type { StyleOption } from "./profile.ts";

export type AnnotationKind = "highlight" | "note";

export interface AnnotationAuthor {
  readonly username: string;
  readonly display_name: string;
  readonly handwriting_font: StyleOption | null;
  readonly ink_style: StyleOption | null;
}

export interface AnnotationItem {
  readonly id: string;
  readonly paragraph_id: string;
  readonly start_offset: number;
  readonly end_offset: number;
  readonly selected_text: string;
  readonly kind: AnnotationKind;
  readonly body: string | null;
  readonly created_at: string;
  readonly updated_at: string;
  readonly author: AnnotationAuthor;
  readonly comment_count?: number;
}

export interface CreateAnnotationInput {
  readonly paragraph_id: string;
  readonly start_offset: number;
  readonly end_offset: number;
  readonly kind: AnnotationKind;
  readonly body?: string | null;
}

interface ChapterAnnotationsPayload {
  readonly annotations: readonly AnnotationItem[];
}

interface ApiErrorPayload {
  readonly error?: {
    readonly code?: unknown;
    readonly message?: unknown;
  };
}

export class AnnotationsApiError extends Error {
  readonly status: number | null;
  readonly code: string;

  constructor(message: string, options: { status: number | null; code: string }) {
    super(message);
    this.name = "AnnotationsApiError";
    this.status = options.status;
    this.code = options.code;
  }
}

export interface AnnotationsApiClient {
  listChapterAnnotations(
    slug: string,
    chapterNumber: number,
    options?: { readonly paragraphId?: string; readonly limit?: number; readonly signal?: AbortSignal },
  ): Promise<readonly AnnotationItem[]>;
  createAnnotation(input: CreateAnnotationInput, csrfToken: string): Promise<AnnotationItem>;
  updateAnnotation(annotationId: string, body: string, csrfToken: string): Promise<AnnotationItem>;
  deleteAnnotation(annotationId: string, csrfToken: string): Promise<void>;
}

function isAbortError(error: unknown): boolean {
  return (
    (error instanceof DOMException && error.name === "AbortError") ||
    (error instanceof Error && error.name === "AbortError")
  );
}

async function parseErrorEnvelope(response: Response): Promise<AnnotationsApiError> {
  let code = "http_error";
  let message = `Annotation request failed with status ${response.status}.`;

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
    // Fall back to HTTP status defaults on non-JSON proxy errors.
  }

  return new AnnotationsApiError(message, { status: response.status, code });
}

export function createAnnotationsApiClient(options?: {
  readonly fetchFn?: typeof fetch;
}): AnnotationsApiClient {
  const fetchFn = options?.fetchFn ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  async function listChapterAnnotations(
    slug: string,
    chapterNumber: number,
    reqOptions?: {
      readonly paragraphId?: string;
      readonly limit?: number;
      readonly signal?: AbortSignal;
    },
  ): Promise<readonly AnnotationItem[]> {
    const params = new URLSearchParams();
    if (reqOptions?.paragraphId) {
      params.set("paragraph_id", reqOptions.paragraphId);
    }
    if (typeof reqOptions?.limit === "number") {
      params.set("limit", String(reqOptions.limit));
    }
    const query = params.toString();
    const url = `/api/v1/books/${encodeURIComponent(slug)}/chapters/${chapterNumber}/annotations${
      query ? `?${query}` : ""
    }`;

    let response: Response;
    try {
      response = await fetchFn(url, {
        method: "GET",
        headers: { Accept: "application/json" },
        signal: reqOptions?.signal,
      });
    } catch (error: unknown) {
      if (isAbortError(error)) {
        throw error;
      }
      throw new AnnotationsApiError("Unable to load chapter annotations.", {
        status: null,
        code: "network_error",
      });
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }

    const payload = (await response.json()) as ChapterAnnotationsPayload;
    return payload.annotations;
  }

  async function createAnnotation(
    input: CreateAnnotationInput,
    csrfToken: string,
  ): Promise<AnnotationItem> {
    let response: Response;
    try {
      response = await fetchFn("/api/v1/annotations", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify(input),
      });
    } catch {
      throw new AnnotationsApiError("Unable to save annotation.", {
        status: null,
        code: "network_error",
      });
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }

    return (await response.json()) as AnnotationItem;
  }

  async function updateAnnotation(
    annotationId: string,
    body: string,
    csrfToken: string,
  ): Promise<AnnotationItem> {
    let response: Response;
    try {
      response = await fetchFn(`/api/v1/annotations/${encodeURIComponent(annotationId)}`, {
        method: "PATCH",
        credentials: "same-origin",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify({ body }),
      });
    } catch {
      throw new AnnotationsApiError("Unable to update annotation.", {
        status: null,
        code: "network_error",
      });
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }

    return (await response.json()) as AnnotationItem;
  }

  async function deleteAnnotation(annotationId: string, csrfToken: string): Promise<void> {
    let response: Response;
    try {
      response = await fetchFn(`/api/v1/annotations/${encodeURIComponent(annotationId)}`, {
        method: "DELETE",
        credentials: "same-origin",
        headers: {
          Accept: "application/json",
          "X-CSRF-Token": csrfToken,
        },
      });
    } catch {
      throw new AnnotationsApiError("Unable to delete annotation.", {
        status: null,
        code: "network_error",
      });
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }
  }

  return {
    listChapterAnnotations,
    createAnnotation,
    updateAnnotation,
    deleteAnnotation,
  };
}

export const annotationsApi: AnnotationsApiClient = createAnnotationsApiClient();
