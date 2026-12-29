// Halaman ini hasil POST yang gagal validasi (form ditampilkan lagi dengan pesan error).
// Ganti entri riwayatnya menjadi GET ke URL yang sama, supaya tombol Back/Refresh tidak
// memunculkan "Confirm Form Resubmission" atau mengirim ulang form (mis. pesanan dobel).
if (window.history && window.history.replaceState) {
  window.history.replaceState(null, "", window.location.href);
}
