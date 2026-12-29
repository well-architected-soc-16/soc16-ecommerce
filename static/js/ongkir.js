// Checkout (#62): ringkasan ongkir & total ikut kurir yang dipilih. Hanya tampilan;
// server menghitung ulang ongkir dari SHIPPING_METHODS saat pesanan dibuat.
(function () {
  var box = document.getElementById("ringkasan-bayar");
  if (!box) return;
  var subtotal = parseInt(box.dataset.subtotal, 10) || 0;
  var ongkir = box.querySelector("[data-ongkir]");
  var total = box.querySelector("[data-total]");
  var rupiah = function (n) { return "Rp " + n.toLocaleString("id-ID"); };

  function update() {
    var picked = document.querySelector('input[name="courier"]:checked');
    if (!picked) return;
    var cost = parseInt(picked.dataset.cost, 10) || 0;
    ongkir.textContent = cost ? rupiah(cost) : "Gratis";
    total.textContent = rupiah(subtotal + cost);
  }
  document.querySelectorAll('input[name="courier"]').forEach(function (r) { r.addEventListener("change", update); });
  update();
})();
