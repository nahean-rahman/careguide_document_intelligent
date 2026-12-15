import type { Config } from "tailwindcss";

export default {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: { sans: ["ui-sans-serif", "system-ui", "-apple-system", "Segoe UI", "Roboto", "sans-serif"] },
      colors: { brand: { 50: "#eef6f6", 100: "#d5eaea", 500: "#1f7a7a", 600: "#17676a", 700: "#115256" } },
    },
  },
  plugins: [],
} satisfies Config;
