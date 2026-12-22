/**
 * Typed HTTP client for administrator-only moderation endpoints (`/api/v1/admin/*`).
 */

import type { AnnotationKind } from "./annotations.ts";
import type { UserRole, UserStatus } from "./auth.ts";

export type ModerationStatus = "visible" | "hidden";
export type CommentStatusFilter = "all" | ModerationStatus;
export type UserStatusFilter = "all" | UserStatus;
export type UserRoleFilter = "all" | UserRole;

export interface PaginatedResponse<T> {
  readonly items: readonly T[];
  readonly total: number;
  readonly limit: number;
  readonly offset: number;
}

export interface AdminCommentItem {
  readonly id: string;
  readonly annotation_id: string;
  readonly body: string;
  readonly moderation_status: ModerationStatus;
  readonly selected_text: string;
  readonly author_id: string;
  readonly author_username: string;
  readonly author_display_name: string;
  readonly author_status: UserStatus;
  readonly created_at: string;
  readonly updated_at: string;
}

export interface AdminAnnotationItem {
  readonly id: string;
  readonly paragraph_id: string;
  readonly kind: AnnotationKind;
  readonly selected_text: string;
  readonly body: string | null;
  readonly author_id: string;
  readonly author_username: string;
  readonly author_display_name: string;
  readonly author_status: UserStatus;
  readonly comment_count: number;
  readonly created_at: string;
  readonly updated_at: string;
}

export interface AdminUserItem {
  readonly id: string;
  readonly username: string;
  readonly display_name: string;
  readonly role: UserRole;
  readonly status: UserStatus;
  readonly created_at: string;
  readonly updated_at: string;
}

export interface AuditEventItem {
  readonly id: string;
  readonly actor_user_id: string | null;
  readonly actor_username: string | null;
  readonly action: string;
  readonly target_type: string;
  readonly target_id: string | null;
  readonly metadata: Readonly<Record<string, unknown>> | null;
  readonly created_at: string;
}

interface ApiErrorPayload {
  readonly error?: {
    readonly code?: unknown;
    readonly message?: unknown;
  };
}

export class AdminApiError extends Error {
  readonly status: number | null;
  readonly code: string;

  constructor(message: string, options: { status: number | null; code: string }) {
    super(message);
    this.name = "AdminApiError";
    this.status = options.status;
    this.code = options.code;
  }
}

export interface AdminApiClient {
  listComments(options?: {
    readonly status?: CommentStatusFilter;
    readonly limit?: number;
    readonly offset?: number;
    readonly signal?: AbortSignal;
  }): Promise<PaginatedResponse<AdminCommentItem>>;
  setCommentModeration(
    commentId: string,
    moderationStatus: ModerationStatus,
    csrfToken: string,
    reason?: string,
  ): Promise<AdminCommentItem>;
  listAnnotations(options?: {
    readonly limit?: number;
    readonly offset?: number;
    readonly signal?: AbortSignal;
  }): Promise<PaginatedResponse<AdminAnnotationItem>>;
  deleteAnnotation(annotationId: string, csrfToken: string, reason?: string): Promise<void>;
  listUsers(options?: {
    readonly q?: string;
    readonly status?: UserStatusFilter;
    readonly role?: UserRoleFilter;
    readonly limit?: number;
    readonly offset?: number;
    readonly signal?: AbortSignal;
  }): Promise<PaginatedResponse<AdminUserItem>>;
  setUserStatus(
    userId: string,
    status: UserStatus,
    csrfToken: string,
    reason?: string,
  ): Promise<AdminUserItem>;
  setUserRole(
    userId: string,
    role: UserRole,
    csrfToken: string,
    reason?: string,
  ): Promise<AdminUserItem>;
  listAuditEvents(options?: {
    readonly action?: string;
    readonly limit?: number;
    readonly offset?: number;
    readonly signal?: AbortSignal;
  }): Promise<PaginatedResponse<AuditEventItem>>;
}

function isAbortError(error: unknown): boolean {
  return (
    (error instanceof DOMException && error.name === "AbortError") ||
    (error instanceof Error && error.name === "AbortError")
  );
}

async function parseErrorEnvelope(response: Response): Promise<AdminApiError> {
  let code = "http_error";
  let message = `Moderation request failed with status ${response.status}.`;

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

  return new AdminApiError(message, { status: response.status, code });
}

export function createAdminApiClient(options?: {
  readonly fetchFn?: typeof fetch;
}): AdminApiClient {
  const fetchFn = options?.fetchFn ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  async function requestJson<T>(
    url: string,
    init: RequestInit,
    networkMessage: string,
  ): Promise<T> {
    let response: Response;
    try {
      response = await fetchFn(url, {
        credentials: "same-origin",
        ...init,
      });
    } catch (error: unknown) {
      if (isAbortError(error)) {
        throw error;
      }
      throw new AdminApiError(networkMessage, { status: null, code: "network_error" });
    }

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }

    return (await response.json()) as T;
  }

  async function listComments(opts?: {
    readonly status?: CommentStatusFilter;
    readonly limit?: number;
    readonly offset?: number;
    readonly signal?: AbortSignal;
  }): Promise<PaginatedResponse<AdminCommentItem>> {
    const params = new URLSearchParams();
    if (opts?.status) params.set("status", opts.status);
    if (opts?.limit !== undefined) params.set("limit", String(opts.limit));
    if (opts?.offset !== undefined) params.set("offset", String(opts.offset));
    const qs = params.toString();
    return requestJson<PaginatedResponse<AdminCommentItem>>(
      `/api/v1/admin/comments${qs ? `?${qs}` : ""}`,
      { method: "GET", headers: { Accept: "application/json" }, signal: opts?.signal },
      "Unable to load comments for moderation.",
    );
  }

  async function setCommentModeration(
    commentId: string,
    moderationStatus: ModerationStatus,
    csrfToken: string,
    reason?: string,
  ): Promise<AdminCommentItem> {
    const payload: Record<string, string> = { moderation_status: moderationStatus };
    if (reason && reason.trim()) {
      payload.reason = reason.trim();
    }
    return requestJson<AdminCommentItem>(
      `/api/v1/admin/comments/${encodeURIComponent(commentId)}/moderation`,
      {
        method: "PATCH",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify(payload),
      },
      "Unable to update comment moderation status.",
    );
  }

  async function listAnnotations(opts?: {
    readonly limit?: number;
    readonly offset?: number;
    readonly signal?: AbortSignal;
  }): Promise<PaginatedResponse<AdminAnnotationItem>> {
    const params = new URLSearchParams();
    if (opts?.limit !== undefined) params.set("limit", String(opts.limit));
    if (opts?.offset !== undefined) params.set("offset", String(opts.offset));
    const qs = params.toString();
    return requestJson<PaginatedResponse<AdminAnnotationItem>>(
      `/api/v1/admin/annotations${qs ? `?${qs}` : ""}`,
      { method: "GET", headers: { Accept: "application/json" }, signal: opts?.signal },
      "Unable to load annotations for review.",
    );
  }

  async function deleteAnnotation(
    annotationId: string,
    csrfToken: string,
    reason?: string,
  ): Promise<void> {
    const payload = reason && reason.trim() ? { reason: reason.trim() } : {};
    await requestJson<{ readonly status: string }>(
      `/api/v1/admin/annotations/${encodeURIComponent(annotationId)}`,
      {
        method: "DELETE",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify(payload),
      },
      "Unable to remove annotation.",
    );
  }

  async function listUsers(opts?: {
    readonly q?: string;
    readonly status?: UserStatusFilter;
    readonly role?: UserRoleFilter;
    readonly limit?: number;
    readonly offset?: number;
    readonly signal?: AbortSignal;
  }): Promise<PaginatedResponse<AdminUserItem>> {
    const params = new URLSearchParams();
    if (opts?.q && opts.q.trim()) params.set("q", opts.q.trim());
    if (opts?.status) params.set("status", opts.status);
    if (opts?.role) params.set("role", opts.role);
    if (opts?.limit !== undefined) params.set("limit", String(opts.limit));
    if (opts?.offset !== undefined) params.set("offset", String(opts.offset));
    const qs = params.toString();
    return requestJson<PaginatedResponse<AdminUserItem>>(
      `/api/v1/admin/users${qs ? `?${qs}` : ""}`,
      { method: "GET", headers: { Accept: "application/json" }, signal: opts?.signal },
      "Unable to load users.",
    );
  }

  async function setUserStatus(
    userId: string,
    status: UserStatus,
    csrfToken: string,
    reason?: string,
  ): Promise<AdminUserItem> {
    const payload: Record<string, string> = { status };
    if (reason && reason.trim()) {
      payload.reason = reason.trim();
    }
    return requestJson<AdminUserItem>(
      `/api/v1/admin/users/${encodeURIComponent(userId)}/status`,
      {
        method: "PATCH",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify(payload),
      },
      "Unable to update user account status.",
    );
  }

  async function setUserRole(
    userId: string,
    role: UserRole,
    csrfToken: string,
    reason?: string,
  ): Promise<AdminUserItem> {
    const payload: Record<string, string> = { role };
    if (reason && reason.trim()) {
      payload.reason = reason.trim();
    }
    return requestJson<AdminUserItem>(
      `/api/v1/admin/users/${encodeURIComponent(userId)}/role`,
      {
        method: "PATCH",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify(payload),
      },
      "Unable to update user role.",
    );
  }

  async function listAuditEvents(opts?: {
    readonly action?: string;
    readonly limit?: number;
    readonly offset?: number;
    readonly signal?: AbortSignal;
  }): Promise<PaginatedResponse<AuditEventItem>> {
    const params = new URLSearchParams();
    if (opts?.action && opts.action.trim()) params.set("action", opts.action.trim());
    if (opts?.limit !== undefined) params.set("limit", String(opts.limit));
    if (opts?.offset !== undefined) params.set("offset", String(opts.offset));
    const qs = params.toString();
    return requestJson<PaginatedResponse<AuditEventItem>>(
      `/api/v1/admin/audit-events${qs ? `?${qs}` : ""}`,
      { method: "GET", headers: { Accept: "application/json" }, signal: opts?.signal },
      "Unable to load audit log.",
    );
  }

  return {
    listComments,
    setCommentModeration,
    listAnnotations,
    deleteAnnotation,
    listUsers,
    setUserStatus,
    setUserRole,
    listAuditEvents,
  };
}

export const adminApi: AdminApiClient = createAdminApiClient();
