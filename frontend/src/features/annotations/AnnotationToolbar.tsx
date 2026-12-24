import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent, JSX } from "react";

import { useDialogFocusTrap } from "../../hooks/useDialogFocusTrap.ts";
import { AnnotationsApiError } from "../../lib/api/annotations.ts";
import { buildLoginUrl } from "../../lib/api/auth.ts";
import { DEFAULT_HANDWRITING_SLUG, DEFAULT_INK_STYLE_SLUG } from "../../lib/api/profile.ts";
import type { AuthState } from "../auth/useAuth.ts";
import { inspectParagraphSelection } from "./selection.ts";
import type { ParagraphSelectionResult, SelectionRect } from "./selection.ts";

interface AnnotationToolbarProps {
  readonly auth: AuthState;
  readonly returnTo: string;
  readonly onCreateHighlight: (
    paragraphId: string,
    startOffset: number,
    endOffset: number,
    csrfToken: string,
  ) => Promise<unknown>;
  readonly onCreateNote: (
    paragraphId: string,
    startOffset: number,
    endOffset: number,
    body: string,
    csrfToken: string,
  ) => Promise<unknown>;
}

interface PendingPassage {
  readonly paragraphId: string;
  readonly startOffset: number;
  readonly endOffset: number;
  readonly selectedText: string;
  readonly rect: SelectionRect;
}

const MAX_NOTE_LENGTH = 2000;

function computeToolbarPosition(rect: SelectionRect): { top: number; left: number } {
  const viewportWidth = typeof window !== "undefined" ? window.innerWidth : 1024;
  const center = rect.left + rect.width / 2;
  const clampedLeft = Math.max(120, Math.min(center, viewportWidth - 120));
  const preferAbove = rect.top > 76;
  const top = preferAbove ? rect.top - 12 : rect.top + rect.height + 12;
  return { top, left: clampedLeft };
}

/**
 * Floating contextual toolbar displayed when a reader selects text inside a
 * canonical paragraph, with inline note composer and anonymous sign-in prompt.
 */
export function AnnotationToolbar({
  auth,
  returnTo,
  onCreateHighlight,
  onCreateNote,
}: AnnotationToolbarProps): JSX.Element | null {
  const [selectionState, setSelectionState] = useState<ParagraphSelectionResult>({
    kind: "none",
  });
  const [composing, setComposing] = useState<PendingPassage | null>(null);
  const [noteBody, setNoteBody] = useState("");
  const [anonPrompt, setAnonPrompt] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const toolbarRef = useRef<HTMLDivElement | null>(null);
  const composerRef = useRef<HTMLDivElement | null>(null);

  useDialogFocusTrap(composerRef, composing !== null);

  const clearSelectionUi = useCallback(() => {
    setSelectionState({ kind: "none" });
    setComposing(null);
    setNoteBody("");
    setAnonPrompt(false);
    setErrorMessage(null);
    window.getSelection()?.removeAllRanges();
  }, []);

  useEffect(() => {
    if (composing !== null) {
      return;
    }

    let rafId = 0;

    function refreshSelection(): void {
      cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        const result = inspectParagraphSelection(window.getSelection());
        setSelectionState(result);
        setAnonPrompt(false);
        setErrorMessage(null);
      });
    }

    function handlePointerUp(event: MouseEvent | TouchEvent): void {
      if (toolbarRef.current && event.target instanceof Node && toolbarRef.current.contains(event.target)) {
        return;
      }
      refreshSelection();
    }

    function handleKeyUp(): void {
      refreshSelection();
    }

    document.addEventListener("mouseup", handlePointerUp);
    document.addEventListener("touchend", handlePointerUp);
    document.addEventListener("keyup", handleKeyUp);
    return () => {
      cancelAnimationFrame(rafId);
      document.removeEventListener("mouseup", handlePointerUp);
      document.removeEventListener("touchend", handlePointerUp);
      document.removeEventListener("keyup", handleKeyUp);
    };
  }, [composing]);

  useEffect(() => {
    if (selectionState.kind === "none" && composing === null) {
      return;
    }
    function handleKeyDown(event: KeyboardEvent): void {
      if (event.key === "Escape") {
        clearSelectionUi();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [clearSelectionUi, composing, selectionState.kind]);

  async function handleHighlight(): Promise<void> {
    if (selectionState.kind !== "valid" || isSubmitting) {
      return;
    }
    if (auth.status !== "authenticated" || !auth.user) {
      setAnonPrompt(true);
      return;
    }
    setIsSubmitting(true);
    setErrorMessage(null);
    try {
      await onCreateHighlight(
        selectionState.paragraphId,
        selectionState.startOffset,
        selectionState.endOffset,
        auth.user.csrf_token,
      );
      clearSelectionUi();
    } catch (error: unknown) {
      setErrorMessage(
        error instanceof AnnotationsApiError
          ? error.message
          : "Unable to save highlight right now.",
      );
    } finally {
      setIsSubmitting(false);
    }
  }

  function handleOpenComposer(): void {
    if (selectionState.kind !== "valid") {
      return;
    }
    if (auth.status !== "authenticated" || !auth.user) {
      setAnonPrompt(true);
      return;
    }
    setComposing({
      paragraphId: selectionState.paragraphId,
      startOffset: selectionState.startOffset,
      endOffset: selectionState.endOffset,
      selectedText: selectionState.selectedText,
      rect: selectionState.rect,
    });
    setNoteBody("");
    setErrorMessage(null);
  }

  async function handleSubmitNote(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (!composing || !auth.user || isSubmitting) {
      return;
    }
    const trimmed = noteBody.trim();
    if (!trimmed) {
      setErrorMessage("Write a short note before saving.");
      return;
    }
    setIsSubmitting(true);
    setErrorMessage(null);
    try {
      await onCreateNote(
        composing.paragraphId,
        composing.startOffset,
        composing.endOffset,
        trimmed,
        auth.user.csrf_token,
      );
      clearSelectionUi();
    } catch (error: unknown) {
      setErrorMessage(
        error instanceof AnnotationsApiError ? error.message : "Unable to save note right now.",
      );
    } finally {
      setIsSubmitting(false);
    }
  }

  if (composing !== null) {
    const handwritingSlug = auth.profile?.handwriting_font?.slug ?? DEFAULT_HANDWRITING_SLUG;
    const inkSlug = auth.profile?.ink_style?.slug ?? DEFAULT_INK_STYLE_SLUG;

    return (
      <div
        className="annotation-modal-backdrop"
        role="presentation"
        onClick={(event) => {
          if (event.target === event.currentTarget) {
            clearSelectionUi();
          }
        }}
      >
        <div
          ref={composerRef}
          tabIndex={-1}
          className="annotation-composer"
          role="dialog"
          aria-modal="true"
          aria-labelledby="composer-heading"
          data-paper-texture={auth.paperTextureSlug}
        >
          <header className="annotation-composer-header">
            <h2 id="composer-heading" className="annotation-composer-title">
              Leave a margin note
            </h2>
            <button
              type="button"
              className="ghost-control ghost-control--paper"
              onClick={clearSelectionUi}
            >
              Cancel
            </button>
          </header>

          <blockquote className="annotation-quote">&ldquo;{composing.selectedText}&rdquo;</blockquote>

          <form onSubmit={(event) => void handleSubmitNote(event)} className="annotation-composer-form">
            <label htmlFor="annotation-note-input" className="visually-hidden">
              Your note
            </label>
            <textarea
              id="annotation-note-input"
              className="annotation-textarea"
              data-handwriting-font={handwritingSlug}
              data-ink-style={inkSlug}
              value={noteBody}
              onChange={(event) => setNoteBody(event.target.value)}
              maxLength={MAX_NOTE_LENGTH}
              rows={4}
              placeholder="Write your reflection on this passage…"
              autoFocus
            />

            <div className="annotation-composer-footer">
              <span className="annotation-char-count">
                {noteBody.trim().length} / {MAX_NOTE_LENGTH}
              </span>
              <button
                type="submit"
                className="editorial-button"
                disabled={isSubmitting || noteBody.trim().length === 0}
              >
                {isSubmitting ? "Saving…" : "Save note"}
              </button>
            </div>

            {errorMessage && (
              <p className="profile-feedback profile-feedback--error" role="alert">
                {errorMessage}
              </p>
            )}
          </form>
        </div>
      </div>
    );
  }

  if (selectionState.kind === "none") {
    return null;
  }

  const pos = computeToolbarPosition(selectionState.rect);
  const above = selectionState.rect.top > 76;

  return (
    <div
      ref={toolbarRef}
      className={`annotation-toolbar${above ? " annotation-toolbar--above" : " annotation-toolbar--below"}`}
      style={{ top: `${pos.top}px`, left: `${pos.left}px` }}
      role="toolbar"
      aria-label="Passage annotation actions"
    >
      {selectionState.kind === "multi_paragraph" ? (
        <span className="annotation-toolbar-notice">Select text within a single paragraph</span>
      ) : anonPrompt ? (
        <div className="annotation-toolbar-anon">
          <span className="annotation-toolbar-notice">Sign in to mark passages</span>
          <a href={buildLoginUrl(returnTo)} className="annotation-toolbar-cta">
            Sign in
          </a>
        </div>
      ) : (
        <div className="annotation-toolbar-actions">
          <button
            type="button"
            className="annotation-toolbar-btn"
            onClick={() => void handleHighlight()}
            disabled={isSubmitting}
          >
            Highlight
          </button>
          <span className="annotation-toolbar-sep" aria-hidden="true" />
          <button
            type="button"
            className="annotation-toolbar-btn"
            onClick={handleOpenComposer}
            disabled={isSubmitting}
          >
            Annotate
          </button>
        </div>
      )}

      {errorMessage && (
        <p className="annotation-toolbar-error" role="alert">
          {errorMessage}
        </p>
      )}
    </div>
  );
}
