// Checkout (#64): isian alamat baru hanya tampil kalau "Alamat baru" dipilih.
// Tanpa JS semua isian tetap tampil; server mengabaikan isian manual bila alamat tersimpan dipilih.
(function () {
  var box = document.querySelector("[data-alamat-baru]");
  var radios = document.querySelectorAll('input[type="radio"][name="address_id"]');
  if (!box || !radios.length) return;
  function update() {
    var picked = document.querySelector('input[type="radio"][name="address_id"]:checked');
    box.hidden = !!picked && picked.value !== "new";
  }
  radios.forEach(function (r) { r.addEventListener("change", update); });
  update();
})();
