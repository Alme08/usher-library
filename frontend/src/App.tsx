import type { JSX } from "react";

import { appInfo } from "./appInfo.ts";

/**
 * Provisional page shown while the reading surface is built.
 *
 * All copy comes from `appInfo` so it stays testable without a DOM
 * and keeps visible text in a single source of truth.
 */
export default function App(): JSX.Element {
  return (
    <main>
      <h1>{appInfo.name}</h1>
      <p>{appInfo.tagline}</p>
    </main>
  );
}
