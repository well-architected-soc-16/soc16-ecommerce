// Upload bukti bayar (Figma 3.05): tampilkan nama & ukuran file yang dipilih/diseret.
// Hanya tampilan; jenis & ukuran file tetap dicek server (payments.py).
(function () {
  const input = document.querySelector("[data-file-input]");
  const label = document.querySelector("[data-file-name]");
  if (!input || !label) return;
  const original = label.textContent;
  const box = input.closest("label");

  input.addEventListener("change", function () {
    const file = input.files && input.files[0];
    if (!file) {
      label.textContent = original;
      return;
    }
    const kb = Math.round(file.size / 1024);
    const tooBig = file.size > 2 * 1024 * 1024;
    label.textContent = file.name + " · " + kb + " KB" + (tooBig ? " — terlalu besar (maks. 2 MB)" : "");
    label.classList.toggle("text-red-700", tooBig);
  });

  ["dragenter", "dragover"].forEach(function (type) {
    input.addEventListener(type, function () { if (box) box.classList.add("border-ink"); });
  });
  ["dragleave", "drop"].forEach(function (type) {
    input.addEventListener(type, function () { if (box) box.classList.remove("border-ink"); });
  });
})();
