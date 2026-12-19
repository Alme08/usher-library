/**
 * Pure visual classification for canonical paragraphs.
 *
 * Classifies paragraphs solely for typographic presentation (epigraph, verse
 * stanza, author footnote, prose) without altering a single character of
 * `paragraph.text` so rendered DOM text stays 1:1 with canonical UTF-16 offsets.
 */

import type { Paragraph } from "../../lib/api/books.ts";

export type ParagraphVisualRole = "epigraph" | "verse" | "footnote" | "prose";

export function classifyParagraph(paragraph: Paragraph): ParagraphVisualRole {
  if (paragraph.position === 1 && paragraph.text.includes("\n")) {
    return "epigraph";
  }
  if (paragraph.text.includes("\n")) {
    return "verse";
  }
  if (paragraph.text.startsWith("* ")) {
    return "footnote";
  }
  return "prose";
}
