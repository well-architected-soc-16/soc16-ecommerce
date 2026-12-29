// Hitungan karakter textarea (#70): <textarea data-hitung="id-elemen-hitungan" maxlength="...">.
(function () {
  document.querySelectorAll("textarea[data-hitung]").forEach(function (box) {
    var out = document.getElementById(box.dataset.hitung);
    if (!out) return;
    var max = box.getAttribute("maxlength") || "1000";
    function update() { out.textContent = box.value.length + " / " + max + " karakter"; }
    box.addEventListener("input", update);
    update();
  });
})();
