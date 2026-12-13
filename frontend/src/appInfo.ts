/**
 * Copy constants for the provisional page.
 *
 * Keeping the copy as exported constants makes it testable with
 * `node --test` without a DOM and gives a single place to update it.
 * All visible UI text must be in English.
 */

export const appInfo = {
  name: "Usher Library",
  tagline: "A collaborative reading room for The Fall of the House of Usher.",
} as const;
