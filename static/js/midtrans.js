// Midtrans Snap Sandbox (#54): minta Snap token ke server (POST + CSRF), buka popup Snap,
// lalu setelah popup selesai/ditutup kirim form "Cek status" supaya SERVER yang menanyakan status ke Midtrans.
// Hasil callback popup tidak dipakai untuk mengubah status (bisa dipalsukan dari browser).
(function () {
  const button = document.querySelector("[data-snap-pay]");
  const checkForm = document.querySelector("[data-snap-check]");
  const errorBox = document.querySelector("[data-snap-error]");
  if (!button || !checkForm) return;

  function showError(text) {
    if (!errorBox) return;
    errorBox.textContent = text;
    errorBox.hidden = false;
  }

  function checkStatus() {
    checkForm.submit();
  }

  button.addEventListener("click", async function () {
    if (!window.snap) {
      showError("Jendela Midtrans gagal dimuat. Periksa koneksi internet lalu muat ulang halaman.");
      return;
    }
    button.disabled = true;
    if (errorBox) errorBox.hidden = true;
    try {
      const response = await fetch(button.dataset.tokenUrl, {
        method: "POST",
        headers: { "X-CSRFToken": button.dataset.csrf, "Accept": "application/json" },
        credentials: "same-origin",
      });
      const data = await response.json().catch(function () { return {}; });
      if (!response.ok || !data.token) {
        throw new Error(data.error || "Gagal memulai pembayaran.");
      }
      window.snap.pay(data.token, {
        onSuccess: checkStatus,
        onPending: checkStatus,
        onError: checkStatus,
        onClose: function () { button.disabled = false; },
      });
    } catch (err) {
      showError(err.message);
      button.disabled = false;
    }
  });
})();
