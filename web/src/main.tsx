import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/archivo/wdth.css";
import "@fontsource/jetbrains-mono/500.css";
import "@fontsource/jetbrains-mono/700.css";
import "./styles.css";
import App from "./App";

try {
  const t = localStorage.getItem("tr-theme");
  document.documentElement.dataset.theme = t ?? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
} catch { /* storage unavailable */ }

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
