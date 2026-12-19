import { test } from "node:test";
import assert from "node:assert/strict";

import { classifyParagraph } from "./paragraphFormat.ts";

test("classifyParagraph identifies epigraph, verse stanzas, footnote, and prose without mutating text", () => {
  const epigraph = {
    id: "p-1",
    position: 1,
    text: "Son coeur est un luth suspendu;\nSitot qu'on le touche il resonne.\nDE BERANGER.",
  };
  const prose = {
    id: "p-2",
    position: 2,
    text: "During the whole of a dull, dark, and soundless day in the autumn of the year...",
  };
  const stanza = {
    id: "p-20",
    position: 20,
    text: "I.\nIn the greenest of our valleys,\nBy good angels tenanted,",
  };
  const footnote = {
    id: "p-51",
    position: 51,
    text: "* Watson, Dr Percival, Spallanzani, and especially the Bishop of Landaff.",
  };

  assert.equal(classifyParagraph(epigraph), "epigraph");
  assert.equal(classifyParagraph(prose), "prose");
  assert.equal(classifyParagraph(stanza), "verse");
  assert.equal(classifyParagraph(footnote), "footnote");
});
