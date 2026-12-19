import type { JSX } from "react";

import type { Paragraph } from "../../lib/api/books.ts";
import { classifyParagraph } from "./paragraphFormat.ts";

interface ParagraphBlockProps {
  readonly paragraph: Paragraph;
  readonly startOffset?: number;
  readonly endOffset?: number;
}

/**
 * Renders a canonical paragraph or UTF-16 slice in a single DOM node.
 *
 * The slice text is placed directly as the sole text child with its half-open
 * UTF-16 bounds exposed via data attributes so browser selections always map
 * 1:1 back to canonical paragraph offsets (`startOffset + localOffset`).
 */
export function ParagraphBlock({
  paragraph,
  startOffset = 0,
  endOffset = paragraph.text.length,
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

  return (
    <p
      className={className}
      data-paragraph-id={paragraph.id}
      data-paragraph-position={paragraph.position}
      data-start-offset={startOffset}
      data-end-offset={endOffset}
    >
      {textSlice}
    </p>
  );
}
