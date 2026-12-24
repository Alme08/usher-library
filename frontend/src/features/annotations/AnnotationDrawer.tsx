import { useEffect, useRef, useState } from "react";
import type { FormEvent, JSX } from "react";

import { useDialogFocusTrap } from "../../hooks/useDialogFocusTrap.ts";
import { AnnotationsApiError } from "../../lib/api/annotations.ts";
import type { AnnotationItem } from "../../lib/api/annotations.ts";
import { DEFAULT_HANDWRITING_SLUG, DEFAULT_INK_STYLE_SLUG } from "../../lib/api/profile.ts";
import type { AuthState } from "../auth/useAuth.ts";
import { CommentThread } from "./CommentThread.tsx";
import { formatCollectiveSummary } from "./pageWear.ts";

interface AnnotationDrawerProps {
  readonly title: string;
  readonly annotations: readonly AnnotationItem[];
  readonly auth: AuthState;
  readonly returnTo: string;
  readonly onClose: () => void;
  readonly onUpdateNote: (
    annotationId: string,
    body: string,
    csrfToken: string,
  ) => Promise<AnnotationItem>;
  readonly onDeleteAnnotation: (annotationId: string, csrfToken: string) => Promise<void>;
  readonly onCommentCountChange: (annotationId: string, nextCount: number) => void;
}

const MAX_NOTE_LENGTH = 2000;

/**
 * Contextual annotations panel rendered as a quiet side drawer on desktop and
 * a Bottom Sheet on mobile, supporting owner edit/promotion and soft-delete.
 */
export function AnnotationDrawer({
  title,
  annotations,
  auth,
  returnTo,
  onClose,
  onUpdateNote,
  onDeleteAnnotation,
  onCommentCountChange,
}: AnnotationDrawerProps): JSX.Element {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftBody, setDraftBody] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const drawerRef = useRef<HTMLElement | null>(null);

  useDialogFocusTrap(drawerRef, true);

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent): void {
      if (event.key === "Escape") {
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  function startEditing(item: AnnotationItem): void {
    setEditingId(item.id);
    setDraftBody(item.body ?? "");
    setErrorMsg(null);
  }

  async function handleSaveEdit(event: FormEvent<HTMLFormElement>, itemId: string): Promise<void> {
    event.preventDefault();
    if (!auth.user || busyId) {
      return;
    }
    const trimmed = draftBody.trim();
    if (!trimmed) {
      setErrorMsg("Note text cannot be empty.");
      return;
    }
    setBusyId(itemId);
    setErrorMsg(null);
    try {
      await onUpdateNote(itemId, trimmed, auth.user.csrf_token);
      setEditingId(null);
      setDraftBody("");
    } catch (error: unknown) {
      setErrorMsg(
        error instanceof AnnotationsApiError ? error.message : "Unable to update note right now.",
      );
    } finally {
      setBusyId(null);
    }
  }

  async function handleDelete(itemId: string): Promise<void> {
    if (!auth.user || busyId) {
      return;
    }
    setBusyId(itemId);
    setErrorMsg(null);
    try {
      await onDeleteAnnotation(itemId, auth.user.csrf_token);
      if (editingId === itemId) {
        setEditingId(null);
      }
      if (annotations.length <= 1) {
        onClose();
      }
    } catch (error: unknown) {
      setErrorMsg(
        error instanceof AnnotationsApiError ? error.message : "Unable to delete annotation.",
      );
    } finally {
      setBusyId(null);
    }
  }

  const collectiveSummary = formatCollectiveSummary(annotations);

  return (
    <div
      className="annotation-drawer-backdrop"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget) {
          onClose();
        }
      }}
    >
      <section
        ref={drawerRef}
        tabIndex={-1}
        className="annotation-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="annotation-drawer-title"
        data-paper-texture={auth.paperTextureSlug}
      >
        <div className="annotation-drawer-handle" aria-hidden="true" />
        <header className="annotation-drawer-header">
          <div className="annotation-drawer-heading">
            <h2 id="annotation-drawer-title" className="annotation-drawer-title">
              {title}
            </h2>
            {collectiveSummary && (
              <p className="annotation-drawer-summary">{collectiveSummary}</p>
            )}
          </div>
          <button
            type="button"
            className="ghost-control ghost-control--paper"
            onClick={onClose}
          >
            Close
          </button>
        </header>

        {errorMsg && (
          <p className="profile-feedback profile-feedback--error" role="alert">
            {errorMsg}
          </p>
        )}

        <div className="annotation-drawer-list">
          {annotations.length === 0 ? (
            <p className="annotation-drawer-empty">No annotations remain on this passage.</p>
          ) : (
            annotations.map((item) => {
              const isOwner = auth.user?.username === item.author.username;
              const canDelete = isOwner || auth.user?.role === "ADMIN";
              const isEditing = editingId === item.id;
              const handwritingSlug =
                item.author.handwriting_font?.slug ?? DEFAULT_HANDWRITING_SLUG;
              const inkSlug = item.author.ink_style?.slug ?? DEFAULT_INK_STYLE_SLUG;

              return (
                <article key={item.id} className="annotation-entry">
                  <blockquote className="annotation-quote">&ldquo;{item.selected_text}&rdquo;</blockquote>

                  {isEditing ? (
                    <form
                      onSubmit={(event) => void handleSaveEdit(event, item.id)}
                      className="annotation-edit-form"
                    >
                      <label htmlFor={`edit-note-${item.id}`} className="visually-hidden">
                        Edit margin note
                      </label>
                      <textarea
                        id={`edit-note-${item.id}`}
                        className="annotation-textarea"
                        data-handwriting-font={handwritingSlug}
                        data-ink-style={inkSlug}
                        value={draftBody}
                        onChange={(event) => setDraftBody(event.target.value)}
                        maxLength={MAX_NOTE_LENGTH}
                        rows={3}
                        autoFocus
                      />
                      <div className="annotation-entry-actions">
                        <button
                          type="submit"
                          className="editorial-button"
                          disabled={busyId === item.id || draftBody.trim().length === 0}
                        >
                          {busyId === item.id ? "Saving…" : "Save"}
                        </button>
                        <button
                          type="button"
                          className="ghost-control ghost-control--paper"
                          onClick={() => setEditingId(null)}
                        >
                          Cancel
                        </button>
                      </div>
                    </form>
                  ) : item.kind === "note" && item.body ? (
                    <p
                      className="annotation-entry-body"
                      data-handwriting-font={handwritingSlug}
                      data-ink-style={inkSlug}
                    >
                      {item.body}
                    </p>
                  ) : (
                    <p className="annotation-entry-highlight-label">Highlighted passage</p>
                  )}

                  <footer className="annotation-entry-footer">
                    <span className="annotation-entry-author">
                      {item.author.display_name}{" "}
                      <span className="annotation-entry-handle">@{item.author.username}</span>
                    </span>

                    {(isOwner || canDelete) && !isEditing && (
                      <div className="annotation-entry-actions">
                        {isOwner && (
                          <button
                            type="button"
                            className="annotation-inline-btn"
                            onClick={() => startEditing(item)}
                            disabled={busyId === item.id}
                          >
                            {item.kind === "highlight" ? "Add note" : "Edit"}
                          </button>
                        )}
                        {canDelete && (
                          <button
                            type="button"
                            className="annotation-inline-btn annotation-inline-btn--danger"
                            onClick={() => void handleDelete(item.id)}
                            disabled={busyId === item.id}
                          >
                            {busyId === item.id ? "Removing…" : "Remove"}
                          </button>
                        )}
                      </div>
                    )}
                  </footer>

                  <CommentThread
                    annotationId={item.id}
                    initialCommentCount={item.comment_count ?? 0}
                    defaultExpanded={annotations.length === 1}
                    auth={auth}
                    returnTo={returnTo}
                    onCommentCountChange={onCommentCountChange}
                  />
                </article>
              );
            })
          )}
        </div>
      </section>
    </div>
  );
}
