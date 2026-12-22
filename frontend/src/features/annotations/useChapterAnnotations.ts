import { useCallback, useEffect, useMemo, useState } from "react";

import { annotationsApi } from "../../lib/api/annotations.ts";
import type { AnnotationItem } from "../../lib/api/annotations.ts";

export interface ChapterAnnotationsState {
  readonly annotations: readonly AnnotationItem[];
  readonly annotationsByParagraph: ReadonlyMap<string, readonly AnnotationItem[]>;
  readonly showMarks: boolean;
  readonly toggleShowMarks: () => void;
  readonly createHighlight: (
    paragraphId: string,
    startOffset: number,
    endOffset: number,
    csrfToken: string,
  ) => Promise<AnnotationItem>;
  readonly createNote: (
    paragraphId: string,
    startOffset: number,
    endOffset: number,
    body: string,
    csrfToken: string,
  ) => Promise<AnnotationItem>;
  readonly updateNote: (
    annotationId: string,
    body: string,
    csrfToken: string,
  ) => Promise<AnnotationItem>;
  readonly deleteAnnotation: (annotationId: string, csrfToken: string) => Promise<void>;
  readonly setAnnotationCommentCount: (annotationId: string, nextCount: number) => void;
}

/**
 * Loads public annotations for the active chapter and coordinates in-memory
 * updates for highlight/note creation, editing, and soft-deletion. Failures
 * degrade quietly so public book reading is never blocked.
 */
export function useChapterAnnotations(
  slug: string | null,
  chapterNumber: number | null,
): ChapterAnnotationsState {
  const [annotations, setAnnotations] = useState<readonly AnnotationItem[]>([]);
  const [showMarks, setShowMarks] = useState(true);

  useEffect(() => {
    if (!slug || chapterNumber === null) {
      return;
    }
    const controller = new AbortController();

    async function load(): Promise<void> {
      try {
        const items = await annotationsApi.listChapterAnnotations(slug!, chapterNumber!, {
          signal: controller.signal,
        });
        if (!controller.signal.aborted) {
          setAnnotations(items);
        }
      } catch {
        if (!controller.signal.aborted) {
          setAnnotations([]);
        }
      }
    }

    void load();
    return () => controller.abort();
  }, [chapterNumber, slug]);

  const annotationsByParagraph = useMemo(() => {
    const map = new Map<string, AnnotationItem[]>();
    for (const item of annotations) {
      const existing = map.get(item.paragraph_id);
      if (existing) {
        existing.push(item);
      } else {
        map.set(item.paragraph_id, [item]);
      }
    }
    return map;
  }, [annotations]);

  const toggleShowMarks = useCallback(() => {
    setShowMarks((prev) => !prev);
  }, []);

  const createHighlight = useCallback(
    async (
      paragraphId: string,
      startOffset: number,
      endOffset: number,
      csrfToken: string,
    ): Promise<AnnotationItem> => {
      const created = await annotationsApi.createAnnotation(
        {
          paragraph_id: paragraphId,
          start_offset: startOffset,
          end_offset: endOffset,
          kind: "highlight",
        },
        csrfToken,
      );
      setAnnotations((prev) => [...prev, created]);
      setShowMarks(true);
      return created;
    },
    [],
  );

  const createNote = useCallback(
    async (
      paragraphId: string,
      startOffset: number,
      endOffset: number,
      body: string,
      csrfToken: string,
    ): Promise<AnnotationItem> => {
      const created = await annotationsApi.createAnnotation(
        {
          paragraph_id: paragraphId,
          start_offset: startOffset,
          end_offset: endOffset,
          kind: "note",
          body,
        },
        csrfToken,
      );
      setAnnotations((prev) => [...prev, created]);
      setShowMarks(true);
      return created;
    },
    [],
  );

  const updateNote = useCallback(
    async (annotationId: string, body: string, csrfToken: string): Promise<AnnotationItem> => {
      const updated = await annotationsApi.updateAnnotation(annotationId, body, csrfToken);
      setAnnotations((prev) =>
        prev.map((item) => (item.id === updated.id ? updated : item)),
      );
      return updated;
    },
    [],
  );

  const deleteAnnotation = useCallback(
    async (annotationId: string, csrfToken: string): Promise<void> => {
      await annotationsApi.deleteAnnotation(annotationId, csrfToken);
      setAnnotations((prev) => prev.filter((item) => item.id !== annotationId));
    },
    [],
  );

  const setAnnotationCommentCount = useCallback((annotationId: string, nextCount: number) => {
    setAnnotations((prev) =>
      prev.map((item) =>
        item.id === annotationId && item.comment_count !== nextCount
          ? { ...item, comment_count: nextCount }
          : item,
      ),
    );
  }, []);

  return {
    annotations,
    annotationsByParagraph,
    showMarks,
    toggleShowMarks,
    createHighlight,
    createNote,
    updateNote,
    deleteAnnotation,
    setAnnotationCommentCount,
  };
}
