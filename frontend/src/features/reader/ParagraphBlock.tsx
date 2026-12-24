import { Fragment } from "react";
import type { JSX, KeyboardEvent, MouseEvent } from "react";

import type { AnnotationItem } from "../../lib/api/annotations.ts";
import type { Paragraph } from "../../lib/api/books.ts";
import { buildTextSegments, computeDensityLevel } from "../annotations/segments.ts";
import { classifyParagraph } from "./paragraphFormat.ts";

interface ParagraphBlockProps {
  readonly paragraph: Paragraph;
  readonly startOffset?: number;
  readonly endOffset?: number;
  readonly annotations?: readonly AnnotationItem[];
  readonly showMarks?: boolean;
  readonly onSelectAnnotationIds?: (annotationIds: readonly string[], title: string) => void;
}

/**
 * Renders a canonical paragraph or UTF-16 slice in a single DOM paragraph node.
 *
 * When marks are visible, text is partitioned via a non-overlapping sweep-line
 * so DOM ``textContent`` remains strictly 1:1 with canonical UTF-16 offsets
 * (`startOffset + localOffset`) even across overlapping highlights and notes.
 */
export function ParagraphBlock({
  paragraph,
  startOffset = 0,
  endOffset = paragraph.text.length,
  annotations = [],
  showMarks = true,
  onSelectAnnotationIds,
}: ParagraphBlockProps): JSX.Element {
  const role = classifyParagraph(paragraph);
  const isContinued = startOffset > 0;
  const textSlice =
    startOffset === 0 && endOffset === paragraph.text.length
      ? paragraph.text
      : paragraph.text.slice(startOffset, endOffset);

  const className = isContinued
    ? `reader-paragraph reader-paragraph--${role} reader-paragraph--continued`
    : `reader-paragraph reader-paragraph--${role}`;

  const segments =
    showMarks && annotations.length > 0
      ? buildTextSegments(textSlice, startOffset, annotations)
      : null;

  const collectiveDensity = segments
    ? computeDensityLevel(
        new Set(
          annotations
            .filter((ann) => ann.start_offset < endOffset && ann.end_offset > startOffset)
            .map((ann) => ann.author.username),
        ).size,
      )
    : 0;

  function handleMarkClick(
    event: MouseEvent<HTMLElement>,
    annotationIds: readonly string[],
    hasNote: boolean,
  ): void {
    // Ignore clicks that finish dragging a new text selection.
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed) {
      return;
    }
    event.stopPropagation();
    const label = hasNote ? "Passage notes" : "Highlighted passage";
    onSelectAnnotationIds?.(annotationIds, label);
  }

  function handleMarkKeyDown(
    event: KeyboardEvent<HTMLElement>,
    annotationIds: readonly string[],
    hasNote: boolean,
  ): void {
    if (event.key !== "Enter" && event.key !== " ") {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    const label = hasNote ? "Passage notes" : "Highlighted passage";
    onSelectAnnotationIds?.(annotationIds, label);
  }

  return (
    <p
      className={className}
      data-paragraph-id={paragraph.id}
      data-paragraph-position={paragraph.position}
      data-start-offset={startOffset}
      data-end-offset={endOffset}
      data-collective-density={collectiveDensity >= 2 ? collectiveDensity : undefined}
    >
      {segments
        ? segments.map((segment) => {
            if (segment.densityLevel === 0) {
              return <Fragment key={segment.startOffset}>{segment.text}</Fragment>;
            }
            return (
              <mark
                key={segment.startOffset}
                className="passage-mark"
                role="button"
                tabIndex={0}
                aria-haspopup="dialog"
                data-annotation-ids={segment.annotationIds.join(",")}
                data-density={segment.densityLevel}
                data-has-note={segment.hasNote ? "true" : undefined}
                data-ink-mark={segment.primaryInkSlug ?? undefined}
                onClick={(event) =>
                  handleMarkClick(event, segment.annotationIds, segment.hasNote)
                }
                onKeyDown={(event) =>
                  handleMarkKeyDown(event, segment.annotationIds, segment.hasNote)
                }
              >
                {segment.text}
              </mark>
            );
          })
        : textSlice}
    </p>
  );
}
