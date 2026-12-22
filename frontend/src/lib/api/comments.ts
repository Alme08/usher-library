/**
 * Typed HTTP client for flat comments attached to annotations.
 */

import type { StyleOption } from "./profile.ts";

export interface CommentAuthor {
  readonly username: string;
  readonly display_name: string;
  readonly ink_style: StyleOption | null;
}

export interface CommentItem {
  readonly id: string;
  readonly annotation_id: string;
  readonly body: string;
  readonly created_at: string;
  readonly updated_at: string;
  readonly author: CommentAuthor;
}

interface CommentListPayload {
  readonly comments: readonly CommentItem[];
}

interface ApiErrorPayload {
  readonly error?: {
    readonly code?: unknown;
    readonly message?: unknown;
  };
}

export class CommentsApiError extends Error {
  readonly status: number | null;
  readonly code: string;

  constructor(message: string, options: { status: number | null; code: string }) {
    super(message);
    this.name = "CommentsApiError";
    this.status = options.status;
    this.code = options.code;
  }
}

export interface CommentsApiClient {
  listComments(
    annotationId: string,
    options?: { readonly signal?: AbortSignal },
  ): Promise<readonly CommentItem[]>;
  createComment(annotationId: string, body: string, csrfToken: string): Promise<CommentItem>;
  updateComment(commentId: string, body: string, csrfToken: string): Promise<CommentItem>;
  deleteComment(commentId: string, csrfToken: string): Promise<void>;
}

function isAbortError(error: unknown): boolean {
  return (
    (error instanceof DOMException && error.name === "AbortError") ||
    (error instanceof Error && error.name === "AbortError")
  );
}

async function parseErrorEnvelope(response: Response): Promise<CommentsApiError> {
  let code = "http_error";
  let message = `Comment request failed with status ${response.status}.`;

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

  return new CommentsApiError(message, { status: response.status, code });
}

export function createCommentsApiClient(options?: {
  readonly fetchFn?: typeof fetch;
}): CommentsApiClient {
  const fetchFn = options?.fetchFn ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  async function listComments(
    annotationId: string,
    reqOptions?: { readonly signal?: AbortSignal },
  ): Promise<readonly CommentItem[]> {
    let response: Response;
    try {
      response = await fetchFn(
        `/api/v1/annotations/${encodeURIComponent(annotationId)}/comments`,
        {
          method: "GET",
          headers: { Accept: "application/json" },
          signal: reqOptions?.signal,
        },
      );
    } catch (error: unknown) {
      if (isAbortError(error)) {
        throw error;
      }
      throw new CommentsApiError("Unable to load comments right now.", {
        status: null,
        code: "network_error",
      });
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }

    const payload = (await response.json()) as CommentListPayload;
    return payload.comments;
  }

  async function createComment(
    annotationId: string,
    body: string,
    csrfToken: string,
  ): Promise<CommentItem> {
    let response: Response;
    try {
      response = await fetchFn(
        `/api/v1/annotations/${encodeURIComponent(annotationId)}/comments`,
        {
          method: "POST",
          credentials: "same-origin",
          headers: {
            Accept: "application/json",
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          body: JSON.stringify({ body }),
        },
      );
    } catch {
      throw new CommentsApiError("Unable to post your comment.", {
        status: null,
        code: "network_error",
      });
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }

    return (await response.json()) as CommentItem;
  }

  async function updateComment(
    commentId: string,
    body: string,
    csrfToken: string,
  ): Promise<CommentItem> {
    let response: Response;
    try {
      response = await fetchFn(`/api/v1/comments/${encodeURIComponent(commentId)}`, {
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
      throw new CommentsApiError("Unable to update comment.", {
        status: null,
        code: "network_error",
      });
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }

    return (await response.json()) as CommentItem;
  }

  async function deleteComment(commentId: string, csrfToken: string): Promise<void> {
    let response: Response;
    try {
      response = await fetchFn(`/api/v1/comments/${encodeURIComponent(commentId)}`, {
        method: "DELETE",
        credentials: "same-origin",
        headers: {
          Accept: "application/json",
          "X-CSRF-Token": csrfToken,
        },
      });
    } catch {
      throw new CommentsApiError("Unable to delete comment.", {
        status: null,
        code: "network_error",
      });
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }
  }

  return {
    listComments,
    createComment,
    updateComment,
    deleteComment,
  };
}

export const commentsApi: CommentsApiClient = createCommentsApiClient();
