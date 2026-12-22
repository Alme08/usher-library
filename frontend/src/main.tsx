import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import "@fontsource/eb-garamond/latin-400.css";
import "@fontsource/eb-garamond/latin-400-italic.css";
import "@fontsource/eb-garamond/latin-500.css";
import "@fontsource/eb-garamond/latin-600.css";
import "@fontsource/eb-garamond/latin-ext-400.css";
import "@fontsource/eb-garamond/latin-ext-400-italic.css";
import "@fontsource/caveat/latin-400.css";
import "@fontsource/kalam/latin-400.css";
import "@fontsource/cormorant-garamond/latin-400-italic.css";
import "./styles/tokens.css";
import "./styles/reader.css";

import App from "./App.tsx";

const rootElement = document.getElementById("root");
if (!rootElement) {
  throw new Error("Root element #root not found in index.html");
}

createRoot(rootElement).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
