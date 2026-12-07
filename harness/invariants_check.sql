-- ============================================================
-- Verifikasi Invariant Sinkronisasi P5M (sisi server, MySQL)
-- Setiap query dirancang mengembalikan BARIS PELANGGARAN.
-- Hasil KOSONG berarti invariant LULUS. Ada baris berarti GAGAL.
-- Jalankan setelah setiap sinkronisasi selesai, pada database server.
-- Invariant lintas sisi (I1, I9, I10, I11) butuh perbandingan
-- dengan SQLite lokal, lihat catatan di bawah dan README.
-- ============================================================

-- ---------- I2: satu FFW per (user_id, declaration_date) ----------
SELECT user_id, declaration_date, COUNT(*) AS jumlah
FROM ffw_declarations
WHERE deleted_at IS NULL
GROUP BY user_id, declaration_date
HAVING COUNT(*) > 1;

-- ---------- I3: satu attendance per (meeting_id, user_id) ----------
SELECT meeting_id, user_id, COUNT(*) AS jumlah
FROM attendances
WHERE deleted_at IS NULL
GROUP BY meeting_id, user_id
HAVING COUNT(*) > 1;

-- ---------- I4: meeting_code unik ----------
SELECT meeting_code, COUNT(*) AS jumlah
FROM meetings
WHERE deleted_at IS NULL
GROUP BY meeting_code
HAVING COUNT(*) > 1;

-- ---------- I5: tidak ada meeting yang berbalik closed -> active ----------
-- Anchored ke skenario S5. Ganti :uuid dengan uuid meeting target S5.
-- Pelanggaran bila meeting target justru berstatus active.
SELECT uuid, status
FROM meetings
WHERE uuid = :uuid_target_s5
  AND status <> 'closed';

-- ---------- I6: hanya owner yang memiliki meeting ----------
-- Anchored ke skenario S4. Ganti :uuid dan :owner_id dengan nilai awal.
-- Pelanggaran bila operator_id meeting berubah dari owner semula.
SELECT uuid, operator_id
FROM meetings
WHERE uuid = :uuid_target_s4
  AND operator_id <> :operator_id_owner_awal;

-- ---------- I7: snapshot attendance selaras dengan FFW otoritatif ----------
-- Snapshot pada attendance harus sama dengan FFW pemenang untuk
-- (user_id, meeting_date), yang ditunjuk oleh ffw_declaration_id.
SELECT a.uuid
FROM attendances a
JOIN meetings m           ON a.meeting_id = m.id
LEFT JOIN ffw_declarations f ON a.ffw_declaration_id = f.id
WHERE a.deleted_at IS NULL
  AND a.ffw_declaration_id IS NOT NULL
  AND (
        f.id IS NULL
     OR f.user_id <> a.user_id
     OR f.declaration_date <> m.meeting_date
     OR a.is_fit_snapshot            <> f.is_fit
     OR a.sleep_hours_snapshot       <> f.sleep_hours
     OR a.took_medication_snapshot   <> f.took_medication
     OR a.is_fasting_snapshot        <> f.is_fasting
  );

-- ---------- Bantuan I1 dan I9: integritas referensi attendance ----------
-- Setiap attendance harus menunjuk meeting yang ada dan tidak terhapus.
SELECT a.uuid
FROM attendances a
LEFT JOIN meetings m ON a.meeting_id = m.id
WHERE a.deleted_at IS NULL
  AND (m.id IS NULL OR m.deleted_at IS NOT NULL);
