import type { Config } from "tailwindcss";

/**
 * Design system « Retail Intelligence » (thème sombre). Une couleur = un rôle :
 * surfaces (bg, side, panel, sunk), traits (line, edge), textes (fg, fg2, mute),
 * action (brand), IA (ai), états (ok, warn, bad) et séries de graphiques (s1..s4, palette validée
 * pour le daltonisme sur la surface panel).
 */
const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./context/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: "#070B14",
        side: "#090E19",
        panel: "#0C1322",
        sunk: "#0A101C",
        code: "#080D17",
        hover: "#111A2B",
        active: "#131D31",
        line: { DEFAULT: "#172033", soft: "#131B2B", strong: "#243049", hover: "#34446A" },
        fg: { DEFAULT: "#E8ECF4", 2: "#C3CBDA", 3: "#A3AEC2" },
        mute: "#7C88A0",
        brand: { DEFAULT: "#3D7BFF", hover: "#5A8FFF", fg: "#7AA7FF", soft: "#0F1E3D", ring: "#2B4A85" },
        ai: { DEFAULT: "#B8A6FF", fg: "#D6CCFF", bg: "#17122E", line: "#3A2F6B", hover: "#1E1840" },
        ok: { DEFAULT: "#34D399", fg: "#6EE7B7", bg: "#0D2420", line: "#1B3F37" },
        warn: { DEFAULT: "#E0A63E", fg: "#F5C97A", bg: "#221A08", line: "#4A3914" },
        bad: { DEFAULT: "#F87171", fg: "#FCA5A5", bg: "#2A1215", line: "#5A2A30" },
        cyan: { fg: "#7FE3F0", bg: "#0A2229" },
        s1: "#4C8DFF",
        s2: "#C0841F",
        s3: "#139FB1",
        s4: "#8B74F0",
      },
      fontFamily: {
        sans: ['"Inter Variable"', "Inter", "system-ui", "sans-serif"],
        mono: ['"JetBrains Mono"', "ui-monospace", "monospace"],
      },
      fontSize: {
        "2xs": ["11px", "16px"],
        xs: ["12px", "17px"],
        sm: ["13px", "19px"],
      },
      borderRadius: { panel: "10px", ctl: "6px", chip: "4px" },
      boxShadow: { pop: "0 12px 32px rgba(0,0,0,.45)" },
      keyframes: {
        "slide-in": { from: { transform: "translateX(100%)" }, to: { transform: "translateX(0)" } },
        rise: { from: { opacity: "0", transform: "translateY(6px)" } },
        shimmer: { from: { backgroundPosition: "100% 0" }, to: { backgroundPosition: "-100% 0" } },
        dot: { "40%": { transform: "translateY(-3px)", opacity: "0.4" } },
        flow: { to: { backgroundPosition: "16px 0" } },
      },
      animation: {
        "slide-in": "slide-in 220ms ease-out",
        rise: "rise 450ms cubic-bezier(.2,.7,.2,1) both",
        shimmer: "shimmer 1.4s linear infinite",
        dot: "dot 1.2s ease-in-out infinite",
        flow: "flow 1.2s linear infinite",
      },
    },
  },
  plugins: [],
};

export default config;
