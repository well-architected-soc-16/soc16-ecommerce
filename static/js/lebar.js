// Lebar persen dari data-width (bintang rating, bar sebaran ulasan).
// Pengganti atribut style inline supaya CSP style-src 'self' tetap ketat:
// mengubah element.style lewat JavaScript tidak diblokir CSP, atribut style="" di HTML diblokir.
(function () {
  document.querySelectorAll("[data-width]").forEach(function (el) {
    var value = parseFloat(el.dataset.width);
    if (isNaN(value)) return;
    el.style.width = Math.max(0, Math.min(100, value)) + "%";
  });
})();
