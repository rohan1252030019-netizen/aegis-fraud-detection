import nextCoreWebVitals from "eslint-config-next/core-web-vitals";

/**
 * Flat ESLint config.
 *
 * eslint-config-next v16 already ships a flat config array, so it is spread in
 * directly (no FlatCompat shim needed).
 *
 * The override object is scoped to the same file globs as the Next.js config so
 * plugin-owned rules (react-hooks, @typescript-eslint) resolve correctly.
 *
 * Type-loose rules are relaxed because backend payloads are intentionally
 * `any`-shaped at the HTTP boundary and are narrowed at the component boundary.
 */
export default [
  ...nextCoreWebVitals,
  {
    ignores: [
      ".next/**",
      "node_modules/**",
      "out/**",
      "coverage/**",
      "playwright-report/**",
      "test-results/**",
      "electron/**",
    ],
  },
  {
    files: ["**/*.{js,jsx,mjs,ts,tsx,mts,cts}"],
    rules: {
      "@typescript-eslint/no-explicit-any": "off",
      "@typescript-eslint/no-unused-vars": "off",
      "@typescript-eslint/no-empty-object-type": "off",
      "react/no-unescaped-entities": "off",
      "react-hooks/exhaustive-deps": "warn",
      // Client components legitimately read localStorage / URL params on mount
      // and push the result into state. The rule cannot tell that apart from a
      // render-loop, so it stays a warning rather than a build blocker.
      "react-hooks/set-state-in-effect": "warn",
      "@next/next/no-img-element": "off",
      "@next/next/no-html-link-for-pages": "off",
      "import/no-anonymous-default-export": "off",
    },
  },
];
