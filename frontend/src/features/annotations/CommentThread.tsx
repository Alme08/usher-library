import { useCallback, useEffect, useState } from "react";
import type { FormEvent, JSX } from "react";

import { AdminApiError, adminApi } from "../../lib/api/admin.ts";
import { buildLoginUrl } from "../../lib/api/auth.ts";
import { CommentsApiError, commentsApi } from "../../lib/api/comments.ts";
import type { CommentItem } from "../../lib/api/comments.ts";
import { DEFAULT_INK_STYLE_SLUG } from "../../lib/api/profile.ts";
import type { AuthState } from "../auth/useAuth.ts";

interface CommentThreadProps {
  readonly annotationId: string;
  readonly initialCommentCount: number;
  readonly defaultExpanded: boolean;
  readonly auth: AuthState;
  readonly returnTo: string;
  readonly onCommentCountChange: (annotationId: string, nextCount: number) => void;
}

const MAX_COMMENT_LENGTH = 2000;

/**
 * Single-level contextual discussion attached to an annotation.
 * Rendered in readable editorial serif with subtle author ink accents.
 */
export function CommentThread({
  annotationId,
  initialCommentCount,
  defaultExpanded,
  auth,
  returnTo,
  onCommentCountChange,
}: CommentThreadProps): JSX.Element {
  const [expanded, setExpanded] = useState(defaultExpanded);
  const [comments, setComments] = useState<readonly CommentItem[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [newCommentBody, setNewCommentBody] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editBody, setEditBody] = useState("");

  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const loadComments = useCallback(
    async (signal?: AbortSignal) => {
      setIsLoading(true);
      setLoadError(null);
      try {
        const items = await commentsApi.listComments(annotationId, { signal });
        if (signal?.aborted) return;
        setComments(items);
        onCommentCountChange(annotationId, items.length);
      } catch (error: unknown) {
        if (signal?.aborted) return;
        setLoadError(
          error instanceof CommentsApiError
            ? error.message
            : "Unable to load this conversation right now.",
        );
      } finally {
        if (!signal?.aborted) {
          setIsLoading(false);
        }
      }
    },
    [annotationId, onCommentCountChange],
  );

  useEffect(() => {
    if (!expanded) {
      return;
    }
    const controller = new AbortController();
    void loadComments(controller.signal);
    return () => controller.abort();
  }, [expanded, loadComments]);

  async function handleCreateComment(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (!auth.user || busyKey) return;
    const trimmed = newCommentBody.trim();
    if (!trimmed) return;

    setBusyKey("create-comment");
    setActionError(null);
    try {
      await commentsApi.createComment(annotationId, trimmed, auth.user.csrf_token);
      setNewCommentBody("");
      await loadComments();
    } catch (error: unknown) {
      setActionError(
        error instanceof CommentsApiError ? error.message : "Unable to post your comment.",
      );
    } finally {
      setBusyKey(null);
    }
  }

  async function handleSaveEdit(
    event: FormEvent<HTMLFormElement>,
    commentId: string,
  ): Promise<void> {
    event.preventDefault();
    if (!auth.user || busyKey) return;
    const trimmed = editBody.trim();
    if (!trimmed) return;

    setBusyKey(`edit-${commentId}`);
    setActionError(null);
    try {
      await commentsApi.updateComment(commentId, trimmed, auth.user.csrf_token);
      setEditingId(null);
      setEditBody("");
      await loadComments();
    } catch (error: unknown) {
      setActionError(
        error instanceof CommentsApiError ? error.message : "Unable to save your edit.",
      );
    } finally {
      setBusyKey(null);
    }
  }

  async function handleDelete(commentId: string): Promise<void> {
    if (!auth.user || busyKey) return;
    setBusyKey(`delete-${commentId}`);
    setActionError(null);
    try {
      await commentsApi.deleteComment(commentId, auth.user.csrf_token);
      if (editingId === commentId) {
        setEditingId(null);
      }
      await loadComments();
    } catch (error: unknown) {
      setActionError(
        error instanceof CommentsApiError ? error.message : "Unable to remove this comment.",
      );
    } finally {
      setBusyKey(null);
    }
  }

  async function handleHide(commentId: string): Promise<void> {
    if (!auth.user || auth.user.role !== "ADMIN" || busyKey) return;
    setBusyKey(`hide-${commentId}`);
    setActionError(null);
    try {
      await adminApi.setCommentModeration(commentId, "hidden", auth.user.csrf_token);
      if (editingId === commentId) {
        setEditingId(null);
      }
      await loadComments();
    } catch (error: unknown) {
      setActionError(
        error instanceof AdminApiError ? error.message : "Unable to hide this comment.",
      );
    } finally {
      setBusyKey(null);
    }
  }

  const displayedCount = expanded ? comments.length : initialCommentCount;

  return (
    <div className="comment-thread">
      <button
        type="button"
        className="comment-toggle-btn"
        aria-expanded={expanded}
        onClick={() => setExpanded((prev) => !prev)}
      >
        {displayedCount === 0
          ? expanded
            ? "Hide discussion"
            : "Discuss"
          : `${displayedCount} ${displayedCount === 1 ? "comment" : "comments"}`}
      </button>

      {expanded && (
        <div className="comment-thread-body">
          {isLoading && comments.length === 0 && (
            <p className="comment-status" role="status">
              Loading discussion…
            </p>
          )}

          {loadError && (
            <p className="profile-feedback profile-feedback--error" role="alert">
              {loadError}
            </p>
          )}

          {actionError && (
            <p className="profile-feedback profile-feedback--error" role="alert">
              {actionError}
            </p>
          )}

          {!isLoading && !loadError && comments.length === 0 && (
            <p className="comment-empty">No comments yet. Begin the conversation on this passage.</p>
          )}

          {comments.length > 0 && (
            <ul className="comment-list">
              {comments.map((comment) => {
                const isOwner = auth.user?.username === comment.author.username;
                const isAdmin = auth.user?.role === "ADMIN";
                const canDelete = isOwner || isAdmin;
                const isEditing = editingId === comment.id;
                const inkSlug = comment.author.ink_style?.slug ?? DEFAULT_INK_STYLE_SLUG;

                return (
                  <li key={comment.id} className="comment-item" data-ink-accent={inkSlug}>
                    {isEditing ? (
                      <form
                        onSubmit={(event) => void handleSaveEdit(event, comment.id)}
                        className="comment-form"
                      >
                        <label htmlFor={`edit-comment-${comment.id}`} className="visually-hidden">
                          Edit comment
                        </label>
                        <textarea
                          id={`edit-comment-${comment.id}`}
                          className="comment-textarea"
                          value={editBody}
                          onChange={(event) => setEditBody(event.target.value)}
                          maxLength={MAX_COMMENT_LENGTH}
                          rows={2}
                          autoFocus
                        />
                        <div className="annotation-entry-actions">
                          <button
                            type="submit"
                            className="editorial-button comment-submit-btn"
                            disabled={busyKey === `edit-${comment.id}` || editBody.trim().length === 0}
                          >
                            {busyKey === `edit-${comment.id}` ? "Saving…" : "Save"}
                          </button>
                          <button
                            type="button"
                            className="annotation-inline-btn"
                            onClick={() => setEditingId(null)}
                          >
                            Cancel
                          </button>
                        </div>
                      </form>
                    ) : (
                      <>
                        <p className="comment-body">{comment.body}</p>
                        <div className="comment-meta">
                          <span className="comment-author">
                            {comment.author.display_name}{" "}
                            <span className="annotation-entry-handle">
                              @{comment.author.username}
                            </span>
                          </span>
                          {(isOwner || canDelete) && (
                            <div className="annotation-entry-actions">
                              {isOwner && (
                                <button
                                  type="button"
                                  className="annotation-inline-btn"
                                  onClick={() => {
                                    setEditingId(comment.id);
                                    setEditBody(comment.body);
                                    setActionError(null);
                                  }}
                                >
                                  Edit
                                </button>
                              )}
                              {isAdmin && (
                                <button
                                  type="button"
                                  className="annotation-inline-btn"
                                  onClick={() => void handleHide(comment.id)}
                                  disabled={busyKey === `hide-${comment.id}`}
                                >
                                  {busyKey === `hide-${comment.id}` ? "Hiding…" : "Hide"}
                                </button>
                              )}
                              {canDelete && (
                                <button
                                  type="button"
                                  className="annotation-inline-btn annotation-inline-btn--danger"
                                  onClick={() => void handleDelete(comment.id)}
                                  disabled={busyKey === `delete-${comment.id}`}
                                >
                                  {busyKey === `delete-${comment.id}` ? "Removing…" : "Remove"}
                                </button>
                              )}
                            </div>
                          )}
                        </div>
                      </>
                    )}
                  </li>
                );
              })}
            </ul>
          )}

          {auth.status === "authenticated" ? (
            <form onSubmit={(event) => void handleCreateComment(event)} className="comment-form">
              <label htmlFor={`new-comment-${annotationId}`} className="visually-hidden">
                Add a comment
              </label>
              <textarea
                id={`new-comment-${annotationId}`}
                className="comment-textarea"
                value={newCommentBody}
                onChange={(event) => setNewCommentBody(event.target.value)}
                maxLength={MAX_COMMENT_LENGTH}
                rows={2}
                placeholder="Add a comment to this passage…"
              />
              <div className="comment-form-footer">
                <span className="annotation-char-count">
                  {newCommentBody.trim().length} / {MAX_COMMENT_LENGTH}
                </span>
                <button
                  type="submit"
                  className="editorial-button comment-submit-btn"
                  disabled={busyKey === "create-comment" || newCommentBody.trim().length === 0}
                >
                  {busyKey === "create-comment" ? "Posting…" : "Comment"}
                </button>
              </div>
            </form>
          ) : (
            <p className="comment-signin-cta">
              <a href={buildLoginUrl(returnTo)} className="comment-signin-link">
                Sign in
              </a>{" "}
              to join the conversation.
            </p>
          )}
        </div>
      )}
    </div>
  );
}
