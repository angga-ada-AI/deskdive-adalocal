# Kendali Desktop — adaLOCAL

AI adaCODE bisa **melihat layar dan mengoperasikan app desktop apa pun** di komputermu (klik, ketik, seret),
diperintah dari chat **adaGENTIC** di web atau HP. Mesinnya [DeskDive](https://github.com/lymvista/DeskDive)
(MIT / Apache-2.0), dipasang otomatis oleh adaCODE App dari katalog adaLOCAL.

## Yang bisa dilakukan
- **Operasikan app desktop**: editor video, office, app kasir, game papan, dan lainnya. Untuk situs web, pakai adaBROWSER.
- **Ajarkan sekali, putar ulang tanpa AI.** Setelah sebuah pekerjaan berhasil, adaGENTIC menyimpannya sebagai *prosedur*.
  Prosedur diputar ulang di latar **tanpa memanggil AI** (0 token). Sebelum tiap langkah, pembungkus mengecek judul jendela
  yang aktif, lalu memastikan hasilnya ada di disk.
- **Pantau dari HP.** Status pekerjaan (berjalan / selesai / gagal + penyebabnya) bisa dibaca dari chat.

## Keamanan
- **Rem darurat DeskDive**: menggerakkan mouse atau menekan **Esc/F8** langsung menghentikan AI.
- **Berhenti karena PC dipakai** → otomatis lanjut setelah PC diam 8 detik. **Pause/Stop yang kamu tekan sendiri tidak pernah
  dilanjutkan otomatis**, dan alat resume tidak diberikan ke AI.
- **Izin dari chat**: aksi bebas AI (`desktop_act`) dan penyimpanan prosedur meminta persetujuanmu per langkah
  (gerbang kelas risiko adaCODE App). Prosedur yang sudah kamu setujui boleh diputar ulang.
- **Satu folder**: setelan DeskDive disimpan di `data/` folder app, sedangkan prosedur dan pekerjaan di `~/adaLOCAL/deskdive/`.

## Isi repo
| Berkas | Isi |
|---|---|
| `adacode.json` | manifes katalog (unduh DeskDive v0.4.2 + cek SHA-256, venv, pembungkus MCP) |
| `adalocal_mcp.py` | pembungkus MCP (Python, hanya pustaka standar) |
| `kendali-desktop.png`, `gambar.jpg` | ikon & gambar kartu |

## Alat MCP
`desktop_observe`, `desktop_act`, `overlay_annotate`, `session_status`, `session_stop` (dari DeskDive) ·
`fokus_app`, `prosedur_simpan`, `prosedur_daftar`, `prosedur_putar`, `prosedur_status`, `prosedur_hentikan` (pembungkus).

Butuh Windows dan adaCODE App ≥ 0.3.59.
