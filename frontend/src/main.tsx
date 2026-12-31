import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { isTelegram, isTelegramEntry } from "./telegram";
import "@fontsource/dm-sans/400.css";
import "@fontsource/dm-sans/500.css";
import "@fontsource/dm-sans/600.css";
import "@fontsource/manrope/500.css";
import "@fontsource/manrope/600.css";
import "@fontsource/manrope/700.css";
import "./styles.css";
ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);

if (
  import.meta.env.PROD &&
  !isTelegram() &&
  !isTelegramEntry() &&
  "serviceWorker" in navigator
) {
  void navigator.serviceWorker.register("/sw.js").catch(() => {});
}
