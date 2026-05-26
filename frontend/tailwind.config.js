/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,jsx,ts,tsx}"],
  theme: {
    extend: {
      colors: {
        promazo: {
          navy: "#1B4F72",
          "navy-dark": "#154360",
          "navy-light": "#2471A3",
          gold: "#F39C12",
          "gold-light": "#F8C471",
        },
      },
      fontFamily: {
        sans: ["Inter", "system-ui", "sans-serif"],
      },
    },
  },
  plugins: [],
};
