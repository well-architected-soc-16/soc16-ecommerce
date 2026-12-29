// Tombol "Cetak" di nota pesanan (#75). File statis supaya lolos CSP (tanpa inline script/onclick).
document.querySelectorAll("[data-cetak]").forEach(function (button) {
  button.addEventListener("click", function () {
    window.print();
  });
});
