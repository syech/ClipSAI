import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./app/**/*.{ts,tsx}",
    "./components/**/*.{ts,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        // Palet dark premium sesuai mockup
        ink: {
          900: "#0a0a0a",
          800: "#111114",
          700: "#1a1a1f",
          600: "#22222a",
        },
        line: "#26262e",
        brand: {
          from: "#6d5efc", // blue-violet
          to: "#8b5cf6",   // deep purple
        },
      },
      fontFamily: {
        sans: ["Inter", "ui-sans-serif", "system-ui", "sans-serif"],
      },
      backgroundImage: {
        "brand-gradient": "linear-gradient(135deg, #6d5efc 0%, #8b5cf6 100%)",
      },
      boxShadow: {
        glow: "0 0 40px -8px rgba(139,92,246,0.45)",
      },
    },
  },
  plugins: [],
};

export default config;
