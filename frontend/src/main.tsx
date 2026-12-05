import React from "react";
import { createRoot } from "react-dom/client";
import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/layout.css";
import "./styles/conversation.css";
import "./styles/composer.css";
import "./styles/rail.css";
import "./styles/sheets.css";
import App from "./App";
import AppErrorBoundary from "./components/AppErrorBoundary";
import "./styles/motion.css";
import "katex/dist/katex.min.css";

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <AppErrorBoundary>
      <App />
    </AppErrorBoundary>
  </React.StrictMode>,
);
