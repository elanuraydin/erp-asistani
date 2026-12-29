"""
Veritabanı: örnek bir üretim/dağıtım şirketinin ERP verisi (SQLite).

Tablolar
  urunler            ürün kartları (stok, minimum stok, satış fiyatı, maliyet)
  tedarikciler       tedarikçi firmalar
  urun_tedarikci     hangi ürünü hangi tedarikçi kaça, kaç günde getiriyor
  musteriler         müşteriler
  satis_siparisleri  müşteri siparişleri (+ satis_kalemleri)
  satin_alma         tedarikçiye verilen siparişler
  faturalar          tedarikçi faturaları
  stok_hareketleri   her stok giriş/çıkışı
  islem_gecmisi      kim (ajan/kullanıcı) ne yaptı - denetim kaydı
  ayarlar            onay limiti gibi ayarlar
"""

import os
import random
import sqlite3
from datetime import date, datetime, timedelta

KLASOR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(KLASOR, "erp_veri.db")
ONAY_LIMITI_TL = 5000          # bu tutarın üzerindeki satın almalar insan onayı bekler


def baglan():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def simdi():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def islem_kaydet(con, kaynak, islem, detay=""):
    """Denetim kaydı: her değişiklik kimin yaptığıyla birlikte saklanır."""
    con.execute("INSERT INTO islem_gecmisi (tarih, kaynak, islem, detay) VALUES (?,?,?,?)",
                (simdi(), kaynak, islem, detay))


def stok_hareketi(con, urun_id, tip, miktar, aciklama, tarih=None):
    con.execute("INSERT INTO stok_hareketleri (tarih, urun_id, tip, miktar, aciklama) VALUES (?,?,?,?,?)",
                (tarih or simdi(), urun_id, tip, miktar, aciklama))


SEMA = """
CREATE TABLE IF NOT EXISTS urunler (
    id INTEGER PRIMARY KEY, kod TEXT UNIQUE, ad TEXT, kategori TEXT, birim TEXT,
    stok INTEGER, min_stok INTEGER, satis_fiyati REAL, maliyet REAL);
CREATE TABLE IF NOT EXISTS tedarikciler (
    id INTEGER PRIMARY KEY, ad TEXT UNIQUE, eposta TEXT, telefon TEXT);
CREATE TABLE IF NOT EXISTS urun_tedarikci (
    urun_id INTEGER, tedarikci_id INTEGER, birim_fiyat REAL,
    teslim_suresi_gun INTEGER, zamaninda_teslim_orani REAL,
    PRIMARY KEY (urun_id, tedarikci_id));
CREATE TABLE IF NOT EXISTS musteriler (
    id INTEGER PRIMARY KEY, ad TEXT UNIQUE, sehir TEXT);
CREATE TABLE IF NOT EXISTS satis_siparisleri (
    id INTEGER PRIMARY KEY AUTOINCREMENT, musteri_id INTEGER, tarih TEXT, durum TEXT);
CREATE TABLE IF NOT EXISTS satis_kalemleri (
    id INTEGER PRIMARY KEY AUTOINCREMENT, siparis_id INTEGER, urun_id INTEGER,
    miktar INTEGER, birim_fiyat REAL);
CREATE TABLE IF NOT EXISTS satin_alma (
    id INTEGER PRIMARY KEY AUTOINCREMENT, urun_id INTEGER, tedarikci_id INTEGER,
    miktar INTEGER, birim_fiyat REAL, tutar REAL, tarih TEXT, beklenen_tarih TEXT,
    durum TEXT, gelen_miktar INTEGER DEFAULT 0, olusturan TEXT);
CREATE TABLE IF NOT EXISTS faturalar (
    id INTEGER PRIMARY KEY AUTOINCREMENT, satin_alma_id INTEGER, tedarikci_id INTEGER,
    miktar INTEGER, birim_fiyat REAL, tutar REAL, tarih TEXT, durum TEXT, aciklama TEXT);
CREATE TABLE IF NOT EXISTS stok_hareketleri (
    id INTEGER PRIMARY KEY AUTOINCREMENT, tarih TEXT, urun_id INTEGER, tip TEXT,
    miktar INTEGER, aciklama TEXT);
CREATE TABLE IF NOT EXISTS islem_gecmisi (
    id INTEGER PRIMARY KEY AUTOINCREMENT, tarih TEXT, kaynak TEXT, islem TEXT, detay TEXT);
CREATE TABLE IF NOT EXISTS ayarlar (anahtar TEXT PRIMARY KEY, deger TEXT);
"""

# (kod, ad, kategori, birim, stok, min_stok, satış fiyatı, maliyet)
URUNLER = [
    ("VDA-M6",   "Vida M6",            "Bağlantı elemanı", "adet",   120, 200,    1.20,    0.50),
    ("SMN-M6",   "Somun M6",           "Bağlantı elemanı", "adet",   500, 200,    0.80,    0.30),
    ("RLM-6204", "Rulman 6204",        "Hareket",          "adet",    15,  30,   85.00,   45.00),
    ("KYS-A42",  "Kayış A42",          "Hareket",          "adet",     8,  10,  210.00,  120.00),
    ("BYA-GRI",  "Boya (Gri, 1L)",     "Kimyasal",         "kutu",    60,  25,  140.00,   85.00),
    ("RDK-24",   "Redüktör 1:24",      "Hareket",          "adet",     3,   4, 4200.00, 2600.00),
    ("CVT-M12",  "Cıvata M12",         "Bağlantı elemanı", "adet",   900, 300,    2.50,    1.10),
    ("YAG-H68",  "Hidrolik Yağ 68",    "Kimyasal",         "bidon",   14,  10,  950.00,  620.00),
]
# ortalama günlük satış (geçmiş veriyi üretmek için)
GUNLUK_SATIS = {"VDA-M6": 12, "SMN-M6": 15, "RLM-6204": 1.8, "KYS-A42": 0.8, "BYA-GRI": 2.8,
                "RDK-24": 0.15, "CVT-M12": 25, "YAG-H68": 0.6}

TEDARIKCILER = [
    ("Demir A.Ş.",     "satinalma@demir-as.example.com",     "0212 555 10 10"),
    ("Hareket Ltd.",   "siparis@hareket-ltd.example.com",    "0216 555 20 20"),
    ("Renk Kimya",     "satis@renk-kimya.example.com",       "0232 555 30 30"),
    ("Anadolu Rulman", "info@anadolu-rulman.example.com",    "0312 555 40 40"),
    ("Hızlı Tedarik",  "acil@hizli-tedarik.example.com",     "0224 555 50 50"),
]
# (ürün kodu, tedarikçi, birim fiyat, teslim süresi gün, zamanında teslim oranı)
URUN_TEDARIKCI = [
    ("VDA-M6",   "Demir A.Ş.",       0.50,  3, 0.95), ("VDA-M6",   "Hızlı Tedarik",   0.62,  1, 0.98),
    ("SMN-M6",   "Demir A.Ş.",       0.30,  3, 0.95),
    ("RLM-6204", "Hareket Ltd.",    45.00, 10, 0.80), ("RLM-6204", "Anadolu Rulman", 41.00, 14, 0.70),
    ("RLM-6204", "Hızlı Tedarik",   52.00,  3, 0.97),
    ("KYS-A42",  "Hareket Ltd.",   120.00, 10, 0.80), ("KYS-A42",  "Hızlı Tedarik",  138.00,  3, 0.97),
    ("BYA-GRI",  "Renk Kimya",      85.00,  5, 0.90),
    ("RDK-24",   "Hareket Ltd.",  2600.00, 12, 0.80), ("RDK-24",   "Anadolu Rulman", 2450.00, 20, 0.70),
    ("CVT-M12",  "Demir A.Ş.",       1.10,  3, 0.95),
    ("YAG-H68",  "Renk Kimya",     620.00,  5, 0.90), ("YAG-H68",  "Hızlı Tedarik",  690.00,  2, 0.97),
]
MUSTERILER = [("Yılmaz Makine", "İstanbul"), ("Ege Otomasyon", "İzmir"),
              ("Kaya İnşaat", "Ankara"), ("Bursa Tekstil", "Bursa")]


def _gun(n):
    """Bugünden n gün önceki tarih (saatli)."""
    return (datetime.now() - timedelta(days=n)).strftime("%Y-%m-%d 10:00")


def kur(sifirla=False):
    """Veritabanını oluşturur; boşsa örnek veriyle doldurur."""
    if sifirla and os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    con = baglan()
    con.executescript(SEMA)
    if con.execute("SELECT COUNT(*) FROM urunler").fetchone()[0] == 0:
        _ornek_veri(con)
    con.commit()
    con.close()


def _ornek_veri(con):
    rng = random.Random(42)                      # her sıfırlamada aynı veri
    con.executemany("INSERT INTO urunler (kod, ad, kategori, birim, stok, min_stok, satis_fiyati, maliyet) "
                    "VALUES (?,?,?,?,?,?,?,?)", URUNLER)
    con.executemany("INSERT INTO tedarikciler (ad, eposta, telefon) VALUES (?,?,?)", TEDARIKCILER)
    uid = {r["kod"]: r["id"] for r in con.execute("SELECT id, kod FROM urunler")}
    tid = {r["ad"]: r["id"] for r in con.execute("SELECT id, ad FROM tedarikciler")}
    con.executemany("INSERT INTO urun_tedarikci VALUES (?,?,?,?,?)",
                    [(uid[k], tid[t], f, g, o) for k, t, f, g, o in URUN_TEDARIKCI])
    con.executemany("INSERT INTO musteriler (ad, sehir) VALUES (?,?)", MUSTERILER)
    mid = [r[0] for r in con.execute("SELECT id FROM musteriler")]
    fiyat = {r["id"]: r["satis_fiyati"] for r in con.execute("SELECT id, satis_fiyati FROM urunler")}

    # --- 60 günlük satış geçmişi: her gün 1-3 müşteri siparişi, sevk edilmiş ---
    for gun in range(60, 0, -1):
        gunluk = {}
        for kod, ort in GUNLUK_SATIS.items():
            # ortalama etrafında dalgalanan tam sayı miktar
            m = int(ort + rng.uniform(-0.6, 0.6) * max(1.0, ort * 0.5) + rng.random())
            if ort < 1:
                m = 1 if rng.random() < ort else 0
            if m > 0:
                gunluk[kod] = max(0, m)
        siparis_sayisi = rng.randint(1, 3)
        kodlar = list(gunluk)
        rng.shuffle(kodlar)
        parcalar = [kodlar[i::siparis_sayisi] for i in range(siparis_sayisi)]
        for parca in parcalar:
            if not parca:
                continue
            cur = con.execute("INSERT INTO satis_siparisleri (musteri_id, tarih, durum) VALUES (?,?,?)",
                              (rng.choice(mid), _gun(gun), "Sevk edildi"))
            for kod in parca:
                con.execute("INSERT INTO satis_kalemleri (siparis_id, urun_id, miktar, birim_fiyat) "
                            "VALUES (?,?,?,?)", (cur.lastrowid, uid[kod], gunluk[kod], fiyat[uid[kod]]))
                stok_hareketi(con, uid[kod], "Çıkış", gunluk[kod], f"Satış siparişi #{cur.lastrowid}", _gun(gun))

    # --- geçmiş satın almalar (teslim alınmış, faturası onaylanmış) ---
    gecmis = [(55, "VDA-M6", "Demir A.Ş.", 600), (52, "CVT-M12", "Demir A.Ş.", 1500),
              (48, "RLM-6204", "Hareket Ltd.", 60), (45, "BYA-GRI", "Renk Kimya", 80),
              (40, "SMN-M6", "Demir A.Ş.", 800), (36, "KYS-A42", "Hareket Ltd.", 25),
              (33, "YAG-H68", "Renk Kimya", 12), (30, "VDA-M6", "Demir A.Ş.", 500),
              (26, "RDK-24", "Hareket Ltd.", 3), (24, "CVT-M12", "Demir A.Ş.", 1200),
              (20, "BYA-GRI", "Renk Kimya", 70), (15, "SMN-M6", "Demir A.Ş.", 600),
              (12, "RLM-6204", "Anadolu Rulman", 40), (9, "VDA-M6", "Hızlı Tedarik", 300)]
    for gun, kod, ted, miktar in gecmis:
        f = con.execute("SELECT birim_fiyat, teslim_suresi_gun FROM urun_tedarikci WHERE urun_id=? AND tedarikci_id=?",
                        (uid[kod], tid[ted])).fetchone()
        tutar = round(f[0] * miktar, 2)
        cur = con.execute("INSERT INTO satin_alma (urun_id, tedarikci_id, miktar, birim_fiyat, tutar, tarih, "
                          "beklenen_tarih, durum, gelen_miktar, olusturan) VALUES (?,?,?,?,?,?,?,?,?,?)",
                          (uid[kod], tid[ted], miktar, f[0], tutar, _gun(gun), _gun(gun - f[1])[:10],
                           "Teslim alındı", miktar, "Sistem"))
        con.execute("INSERT INTO faturalar (satin_alma_id, tedarikci_id, miktar, birim_fiyat, tutar, tarih, durum, aciklama) "
                    "VALUES (?,?,?,?,?,?,?,?)", (cur.lastrowid, tid[ted], miktar, f[0], tutar,
                                                 _gun(max(gun - f[1], 1)), "Onaylandı", "Sipariş ve teslimatla uyumlu"))
        stok_hareketi(con, uid[kod], "Giriş", miktar, f"Satın alma #{cur.lastrowid} teslim alındı",
                      _gun(max(gun - f[1], 1)))

    # --- kontrol bekleyen iki fatura (biri sorunsuz, biri uyuşmazlıklı) ---
    # 1) Cıvata: 600 sipariş, 600 geldi, 600 faturalandı -> sorunsuz
    cur = con.execute("INSERT INTO satin_alma (urun_id, tedarikci_id, miktar, birim_fiyat, tutar, tarih, beklenen_tarih, "
                      "durum, gelen_miktar, olusturan) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (uid["CVT-M12"], tid["Demir A.Ş."], 600, 1.10, 660.0, _gun(6), _gun(3)[:10],
                       "Teslim alındı", 600, "Sistem"))
    con.execute("INSERT INTO faturalar (satin_alma_id, tedarikci_id, miktar, birim_fiyat, tutar, tarih, durum, aciklama) "
                "VALUES (?,?,?,?,?,?,?,?)", (cur.lastrowid, tid["Demir A.Ş."], 600, 1.10, 660.0, _gun(2),
                                             "Kontrol bekliyor", ""))
    stok_hareketi(con, uid["CVT-M12"], "Giriş", 600, f"Satın alma #{cur.lastrowid} teslim alındı", _gun(3))
    # 2) Hidrolik yağ: 10 sipariş, 8 geldi, 10 faturalandı -> miktar uyuşmazlığı
    cur = con.execute("INSERT INTO satin_alma (urun_id, tedarikci_id, miktar, birim_fiyat, tutar, tarih, beklenen_tarih, "
                      "durum, gelen_miktar, olusturan) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (uid["YAG-H68"], tid["Renk Kimya"], 10, 620.0, 6200.0, _gun(8), _gun(3)[:10],
                       "Kısmi teslim", 8, "Sistem"))
    con.execute("INSERT INTO faturalar (satin_alma_id, tedarikci_id, miktar, birim_fiyat, tutar, tarih, durum, aciklama) "
                "VALUES (?,?,?,?,?,?,?,?)", (cur.lastrowid, tid["Renk Kimya"], 10, 620.0, 6200.0, _gun(1),
                                             "Kontrol bekliyor", ""))
    stok_hareketi(con, uid["YAG-H68"], "Giriş", 8, f"Satın alma #{cur.lastrowid} kısmi teslim", _gun(3))

    con.execute("INSERT INTO ayarlar VALUES ('onay_limiti', ?)", (str(ONAY_LIMITI_TL),))
    islem_kaydet(con, "Sistem", "Demo verisi yüklendi", "8 ürün, 5 tedarikçi, 4 müşteri, 60 günlük geçmiş")


def onay_limiti(con):
    r = con.execute("SELECT deger FROM ayarlar WHERE anahtar='onay_limiti'").fetchone()
    return float(r[0]) if r else ONAY_LIMITI_TL


if __name__ == "__main__":
    kur(sifirla=True)
    con = baglan()
    for t in ["urunler", "satis_siparisleri", "satis_kalemleri", "satin_alma", "faturalar", "stok_hareketleri"]:
        print(t, con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
