/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./app/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: "#191816", // page background
        paper: "#EDE4D2", // ticket stub surface
        "paper-deep": "#221F1B", // recessed rows on dark bg
        stamp: "#2F6B6E", // primary ink — teal, like a postmark
        "stamp-bright": "#3D8A8D",
        ember: "#B5503D", // destructive / expiry accent
        "text-bright": "#EDE6D6",
        "text-muted": "#8C8478",
        "text-ink": "#2A2420",
        line: "#33312C",
      },
      fontFamily: {
        mono: ["IBM Plex Mono", "ui-monospace", "SFMono-Regular", "monospace"],
        sans: ["Inter", "ui-sans-serif", "system-ui", "sans-serif"],
      },
    },
  },
  plugins: [],
};
