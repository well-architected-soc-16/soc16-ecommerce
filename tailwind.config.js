/** Tailwind CSS v3.4 — dibangun dengan standalone CLI (tanpa Node), lihat CLAUDE.md bagian "CSS".
 *  Setelah mengubah template/JS yang menambah kelas baru, build ulang static/css/app.css. */
module.exports = {
  content: [
    "./templates/**/*.html",
    "./static/js/**/*.js",
    "./forms/**/*.py",
    "./routes/**/*.py",
  ],
  theme: {
    extend: {
      colors: {
        ink: { DEFAULT: "#1D2128", muda: "#353B46" },
      },
      fontFamily: {
        display: ['"Barlow Condensed"', "Arial Narrow", "sans-serif"],
        sans: ["Barlow", "Arial", "sans-serif"],
      },
    },
  },
  plugins: [],
};
