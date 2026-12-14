// Katalog /produk (Figma 1.04, 6.02, 6.03).
// 1. HP: form filter tampil sebagai lembar bawah. Tombol [data-filter-open] membuka, tombol tutup,
//    klik latar, dan Esc menutup; fokus kembali ke tombol Filter. Di desktop (md+) form selalu tampil
//    sebagai sidebar dan skrip ini tidak mengubah apa pun.
// 2. Tab ukuran EU/US/UK: hanya mengganti teks label; nilai yang dikirim tetap EU.
(function () {
  const panel = document.querySelector("[data-filter-panel]");
  const backdrop = document.querySelector("[data-filter-backdrop]");
  const opener = document.querySelector("[data-filter-open]");

  if (panel && backdrop && opener) {
    const closeBtn = panel.querySelector("[data-filter-close]");

    function open() {
      panel.classList.remove("hidden");
      backdrop.classList.remove("hidden");
      panel.setAttribute("aria-modal", "true");
      opener.setAttribute("aria-expanded", "true");
      document.body.classList.add("overflow-hidden");
      if (closeBtn) closeBtn.focus();
    }

    function close() {
      panel.classList.add("hidden");
      backdrop.classList.add("hidden");
      panel.setAttribute("aria-modal", "false");
      opener.setAttribute("aria-expanded", "false");
      document.body.classList.remove("overflow-hidden");
      opener.focus();
    }

    opener.addEventListener("click", open);
    if (closeBtn) closeBtn.addEventListener("click", close);
    backdrop.addEventListener("click", close);
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && opener.getAttribute("aria-expanded") === "true") close();
    });
    // Layar diperlebar ke desktop saat lembar terbuka: kembalikan keadaan normal
    window.matchMedia("(min-width: 768px)").addEventListener("change", function (mq) {
      if (mq.matches && opener.getAttribute("aria-expanded") === "true") close();
    });
  }

  const unitButtons = Array.from(document.querySelectorAll("[data-size-unit]"));
  const labels = Array.from(document.querySelectorAll("[data-size-label]"));
  unitButtons.forEach(function (btn) {
    btn.addEventListener("click", function () {
      const unit = btn.dataset.sizeUnit;
      unitButtons.forEach(function (b) {
        b.setAttribute("aria-pressed", b === btn ? "true" : "false");
      });
      labels.forEach(function (label) {
        label.textContent = label.dataset[unit] || label.dataset.eu;
      });
    });
  });
})();
