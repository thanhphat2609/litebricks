import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { applyTheme } from "./theme";
import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/layout.css";
import "./styles/tree.css";
import "./styles/controls.css";
import "./styles/tables.css";
import "./styles/blocks.css";
import "./styles/dialogs.css";
import "./styles/editor.css";
import "./styles/jobs.css";
import "./styles/login.css";
import "./styles/notebook.css";
import "./styles/home.css";
import "./styles/routing.css";
import "./styles/small-screens.css";

applyTheme(); // before first paint: no light flash for dark users

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
