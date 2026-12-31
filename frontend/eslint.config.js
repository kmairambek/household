import localization from "./scripts/eslint-localization.js";
import js from "@eslint/js";
import ts from "typescript-eslint";
import hooks from "eslint-plugin-react-hooks";
import react from "eslint-plugin-react";
export default ts.config(
  { ignores: ["dist"] },
  js.configs.recommended,
  ...ts.configs.recommended,
  {
    files: ["src/**/*.{ts,tsx}"],
    languageOptions: {
      globals: {
        window: "readonly",
        document: "readonly",
        navigator: "readonly",
        fetch: "readonly",
        console: "readonly",
        setTimeout: "readonly",
        clearTimeout: "readonly",
        setInterval: "readonly",
        clearInterval: "readonly",
        URL: "readonly",
        Blob: "readonly",
        File: "readonly",
        FormData: "readonly",
        AbortController: "readonly",
        HTMLElement: "readonly",
        MediaRecorder: "readonly",
        DOMException: "readonly",
        crypto: "readonly",
        Response: "readonly",
        TextDecoder: "readonly",
        TextEncoder: "readonly",
        Request: "readonly",
        Headers: "readonly",
        btoa: "readonly",
        atob: "readonly",
        caches: "readonly",
        indexedDB: "readonly",
      },
    },
    plugins: { "react-hooks": hooks, react, localization },
    settings: { react: { version: "detect" } },
    rules: {
      "localization/translated-props": "error",
      "react-hooks/rules-of-hooks": "error",
      "react-hooks/exhaustive-deps": "error",
      "react/jsx-no-literals": [
        "error",
        {
          noStrings: true,
          ignoreProps: true,
          allowedStrings: [
            "*",
            "· @",
            ")",
            "·",
            "—",
            ".",
            "@",
            "/api",
            "household.",
            "household",
            "Authorization: Bearer …",
            "v",
          ],
        },
      ],
    },
  },
  {
    files: ["src/**/*.test.{ts,tsx}", "src/test/**"],
    rules: {
      "react/jsx-no-literals": "off",
      "localization/translated-props": "off",
    },
  },
);
