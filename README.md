# BIMA Review AI — Asisten Review Proposal Hibah
Alat reviewer independen, bukan situs resmi BIMA. PF dan PKM saja. Tidak ada database, RAG, embedding, penyimpanan proposal permanen, atau histori server. Dokumen diproses di memori / file sementara multipart; hasil berada di browser. Sumber resmi lokal disertakan (PDF asli dan dua template).

## Jalankan
1. Instal Docker Engine + Compose plugin (atau Docker Desktop pada Windows).
2. Ekstrak ZIP, buka terminal dalam folder `bima-review-ai`.
3. Linux/macOS: `cp .env.example .env` ; PowerShell: `Copy-Item .env.example .env`.
4. Isi OPENROUTER_API_KEY. Model dipilih di browser (lihat "Memilih model AI di browser"); OPENROUTER_MODEL hanya pilihan awal. OPENROUTER_JSON_MODE=1 (default) meminta mode JSON ke OpenRouter; isi 0 bila model/penyedia menolak parameter tersebut. Jangan unggah .env ke Git. APP_PASSWORD harus kuat bila situs dipublikasikan.
5. `docker compose up -d --build`
6. Buka http://localhost:8080 ; `docker compose logs -f app` untuk diagnosis. `docker compose down` untuk berhenti.

## Memilih model AI di browser
- Bagian **1 · Model AI** menampilkan katalog model OpenRouter. Klik **⟳ Sinkronkan model** untuk mengambil daftar terbaru (endpoint publik OpenRouter, gratis; disimpan di memori server 6 jam). Hanya model yang cocok untuk sistem ini yang ditampilkan: input dan output teks, konteks minimal 100 ribu token, bukan varian `:batch`, dan harga tetap. Model rekomendasi (Claude Haiku/Sonnet/Opus 5.5) tampil paling atas; kolom pencarian menyaring nama atau ID.
- Setiap model menampilkan tarif per juta token dan **perkiraan biaya per review** (±36 ribu token masuk dan ±24 ribu token keluar, dari uji nyata proposal PF). Biaya sebenarnya ada di metrik "Biaya review" pada hasil dan di halaman Activity OpenRouter.
- **Proses Verifikasi** mengecek API key (`/api/v1/key`) dan ketersediaan model tanpa memanggil model, jadi tanpa biaya token. Setelah berhasil, status berubah hijau dan tombol "Jalankan review" aktif. Mengganti model mengharuskan verifikasi ulang. Pilihan terakhir diingat di browser.
- Parameter yang tidak didukung model (mode JSON, temperature, reasoning) dibuang otomatis sesuai katalog agar tidak ditolak. Model tanpa mode JSON bawaan bisa lebih sering menghasilkan JSON tidak valid.
- `OPENROUTER_MODEL` di `.env` hanya pilihan awal. `OPENROUTER_MODELS` (dipisah koma) membatasi model yang boleh dipilih; isi bila situs dipublikasikan. Server menolak model di luar katalog atau daftar tersebut.

## Panduan per tahun (menambah juknis baru)
Setiap tahun panduan berada di foldernya sendiri:
```
guidelines/
  2026/
    meta.json        label, nama file PDF, page_offset
    rules.json       skema: halaman yang dimuat, template, batas kata, judul bagian, rubrik
    Panduan ... 2026 -rev.pdf
    Template_Hibah Fundamental.docx
    Template Isian Substansi Proposal PKM.docx
  2027/              (tambahkan saat juknis baru terbit)
```
Server memuat semua folder bernama 4 digit tahun. Dropdown "Tahun panduan" di halaman terisi otomatis, dengan tahun terbesar sebagai default. Tahun lama tetap bisa dipilih.

Langkah menambah juknis baru, misalnya 2027:
1. Buat `guidelines/2027/`, salin `meta.json` dan `rules.json` dari 2026 sebagai titik awal, lalu masukkan PDF panduan dan template baru.
2. `meta.json`: ubah `label` dan `pdf` (nama file persis). `page_offset` = nomor halaman PDF fisik dikurangi nomor halaman cetak; periksa di PDF baru karena bisa berbeda.
3. `rules.json`, per skema:
   - `pages`: nomor halaman PDF **fisik** yang dimuat (ketentuan skema, luaran, pendanaan, rubrik). Ini yang paling mungkin berubah antar tahun.
   - `template`: nama file template.
   - `sections` dan `limits`: huruf dan judul bagian template, serta batas kata. Judul harus sama dengan awal heading di template.
   - `rubric`: `[id, indikator, bobot, skor yang diizinkan]`. Jumlah bobot harus 100.
4. Restart server (`docker compose restart app` atau jalankan ulang uvicorn). Folder yang belum lengkap tidak dimuat dan alasannya tertulis di log, misalnya `Panduan 2027 dilewati: PDF panduan tidak ditemukan; skema PF: nomor halaman di luar 1–310`. Situs tetap berjalan dengan tahun yang valid.
5. Uji: unggah satu proposal yang sudah dikenal dan periksa apakah halaman yang dimuat, batas kata, dan rubrik sesuai juknis baru. Bila prompt `prompts/review.md` menyebut aturan khusus suatu tahun (mis. anomali PMP/PKM), sesuaikan juga.

Pemetaan halaman tidak dapat diotomatisasi dengan aman, karena halaman yang salah membuat AI menilai dengan aturan yang keliru tanpa terlihat error. Lakukan pemetaan sekali per juknis dan periksa manual.

## Metode penilaian
Sistem memuat halaman panduan yang telah ditentukan untuk skema terpilih (bukan pencarian semantik/RAG). AI menilai proposal dalam satu panggilan; Python kemudian memeriksa keberadaan kutipan bukti dan kutipan aturan, menghitung batas kata indikatif, dan menghitung simulasi skor PF. Temuan yang kutipannya tidak ditemukan diturunkan menjadi "belum terverifikasi". Hasil bukan keputusan resmi BIMA. Gambar, diagram, dan validitas data eksternal perlu pemeriksaan manusia.

## VPS dengan Nginx yang sudah ada
Default bind ke 127.0.0.1:8080 agar tidak langsung terbuka di internet. Ganti HOST_PORT jika bentrok. Gunakan HTTPS, password, rate limit dan batas request pada proxy. Contoh blok location di server HTTPS yang sudah dikelola:
```
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    client_max_body_size 61m;
    proxy_read_timeout 660s;   # > AI_TIMEOUT (600) agar review panjang tidak diputus proxy
    proxy_send_timeout 660s;
}
```
Jangan membuka port publik tanpa autentikasi. APP_PASSWORD kosong hanya untuk pemakaian lokal. Gunakan HTTPS untuk HTTP Basic. Sesuaikan batas proxy jika MAX_UPLOAD_MB diubah. Aplikasi satu worker, satu review serentak; bukan layanan multi-tenant. Jangan gunakan pada dokumen rahasia tanpa memeriksa kebijakan OpenRouter dan penyedia model terkait retensi, pelatihan, dan yurisdiksi data. Dokumen dikirim sebagai teks, bukan gambar.

## Sumber dan batasan
- Panduan 2026: `guidelines/2026/rules.json` memetakan halaman PDF fisik (nomor cetak + 15), template, batas kata, dan 12 butir berbobot PF (halaman cetak 242–245; jumlah bobot 100). Untuk PF juga dimuat ketentuan umum tim dan pengusulan (cetak 32–34), deskripsi PF (cetak 40–41), bidang fokus dan definisi luaran (cetak 51–52), serta pendanaan (cetak 53–54). Teks panduan dan template dibaca sekali per skema lalu disimpan di memori; setelah mengganti isi `guidelines/` jalankan `docker compose restart app`. Skor 1–4 dengan beberapa skor 3 tidak tersedia. Simulasi `sum(bobot*skor/4)` hanya ditampilkan jika semua bobot terverifikasi secara tekstual. Tidak ada passing grade. Kolaborator, reputasi jurnal, SINTA, kelayakan, dan bukti eksternal perlu verifikasi manusia.
- PKM memakai halaman cetak 70–76 dan 132–141; panduan memuat tautan eksternal rubrik seleksi. Rubrik PKM eksternal belum dimasukkan, sehingga tidak diberikan skor resmi numerik. Anomali PMP dalam bagian Luaran PKM serta catatan jadwal template ditandai dalam prompt. Tidak menganggap batas PMP sebagai PKM.
- Pemeriksaan kata otomatis hanya untuk heading yang dikenali; baris petunjuk template resmi (minimal 4 kata) dikeluarkan dari hitungan dan jumlahnya ditampilkan terpisah, sedangkan isi tabel tetap dapat memengaruhi hitungan. Jumlah kata dihitung seperti pengolah kata (token dipisah spasi; "[14,18,20]" = 1 kata). Kutipan bukti dan kutipan aturan dianggap terverifikasi bila ditemukan persis setelah normalisasi (spasi, huruf besar-kecil, tanda kutip/pisah, ligatur PDF, kata terpenggal di akhir baris) dan minimal 6 kata, atau frasa unik minimal 3 kata yang muncul tepat sekali; "..." memisahkan potongan kutipan yang masing-masing minimal 3 kata. Temuan yang diturunkan menyimpan `original_severity` dan `verification_note`; "Perlu data tambahan" berarti informasinya tidak ada di berkas yang diunggah, sehingga melampirkan RAB/CV/surat mitra akan mengurangi jumlahnya. Subbagian B PKM dinilai AI. Pemeriksaan RAB dilakukan AI dari dokumen, bukan kalkulator RAB terstruktur. Kutipan ditemukan tidak berarti interpretasi aturan benar. Persamaan Word (OMML) dan isi kotak teks pada DOCX ikut diekstrak; persamaan dikirim sebagai teks linear seperti "(a)/(b)", "x^(2)", "∑_(i=1)^(n)". Persamaan pada PDF bergantung pada teks yang dapat diekstrak. Tidak ada OCR, pengecekan gambar, font, layout, DOI eksternal, ataupun verifikasi AI kedua. File XLSX memakai cached values. Sumber yang dimuat adalah subset halaman relevan; belum audit keseluruhan panduan dan aturan umum seluruh skema. Jangan anggap hasil sebagai keputusan administratif.
- Model dapat gagal jika konteks terlalu panjang atau respons JSON terpotong. Tidak ada truncation diam-diam. Review menggunakan satu panggilan AI. Batas output diatur `AI_MAX_TOKENS` (default 64000, maks. 128000); pada model yang "berpikir", token berpikir ikut menghabiskan batas ini. Jika muncul "Respons AI terpotong", naikkan `AI_MAX_TOKENS` atau turunkan `AI_REASONING_EFFORT` (minimal/low/medium/high/xhigh; kosong = bawaan model). `AI_TEMPERATURE` dapat diisi `none` agar tidak dikirim. Batas ini adalah plafon, bukan jumlah yang ditagih; biaya sesuai token yang benar-benar dipakai. Output panjang butuh waktu lebih lama, sesuaikan `AI_TIMEOUT` bila perlu. Batas konteks karakter hanya pengaman kasar, bukan hitungan token.
- Ekspor JSON (di browser) dan PDF (dibuat server dari hasil yang dikirim browser via `/api/report.pdf`, tanpa disimpan), bukan DOCX otomatis. Tidak ada riwayat server atau pembandingan revisi otomatis.

## Uji
`python -m unittest discover -s tests` dari root setelah instal requirements. Uji memakai respons AI simulasi; tidak perlu API key. Untuk uji end-to-end, gunakan API key dan model riil, unggah proposal sendiri dan periksa hasil secara manual.
