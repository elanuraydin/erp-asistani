"""
Ajanların araçları (tool). Her araç veritabanında gerçek bir iş yapar.
Hesaplamalar (sipariş miktarı, tedarikçi seçimi, fatura farkı) burada, kodda yapılır;
model sadece hangi aracı ne zaman kullanacağına karar verir.
"""

import json
from datetime import datetime, timedelta

from veritabani import baglan, islem_kaydet, onay_limiti, stok_hareketi, simdi


# ---------------- yardımcılar ----------------
def tr_kucuk(s):
    return str(s).replace("I", "ı").replace("İ", "i").lower().strip()


def urun_bul(con, urun):
    """Ürünü id, kod veya adının bir kısmıyla bulur."""
    if urun is None or str(urun).strip() == "":
        return None
    s = str(urun).strip()
    if s.isdigit():
        r = con.execute("SELECT * FROM urunler WHERE id=?", (int(s),)).fetchone()
        if r:
            return r
    hepsi = con.execute("SELECT * FROM urunler").fetchall()
    aranan = tr_kucuk(s)
    for r in hepsi:
        if tr_kucuk(r["kod"]) == aranan or tr_kucuk(r["ad"]) == aranan:
            return r
    for r in hepsi:
        if aranan in tr_kucuk(r["ad"]) or aranan in tr_kucuk(r["kod"]):
            return r
    for r in hepsi:                                   # "rulman 6204" yerine "rulmanlar" vb.
        if tr_kucuk(r["ad"]).split()[0][:5] == aranan[:5]:
            return r
    return None


def gunluk_satis(con, urun_id, gun=30):
    r = con.execute("""SELECT COALESCE(SUM(k.miktar),0) FROM satis_kalemleri k
                       JOIN satis_siparisleri s ON s.id = k.siparis_id
                       WHERE k.urun_id=? AND s.durum='Sevk edildi'
                         AND s.tarih >= datetime('now','localtime',?)""",
                    (urun_id, f"-{gun} days")).fetchone()[0]
    return r / gun


def secenekler(con, urun_id):
    return [dict(r) for r in con.execute(
        """SELECT t.id AS tedarikci_id, t.ad AS tedarikci, ut.birim_fiyat, ut.teslim_suresi_gun,
                  ut.zamaninda_teslim_orani
           FROM urun_tedarikci ut JOIN tedarikciler t ON t.id = ut.tedarikci_id
           WHERE ut.urun_id=? ORDER BY ut.birim_fiyat""", (urun_id,))]


def _urun_analizi(con, u, artis_yuzde=0.0):
    """Bir ürün için kaç gün yeteceği, aciliyet ve önerilen sipariş miktarı."""
    gunluk = gunluk_satis(con, u["id"]) * (1 + artis_yuzde / 100)
    sec = secenekler(con, u["id"])
    en_ucuz = sec[0] if sec else None
    kac_gun = round(u["stok"] / gunluk, 1) if gunluk > 0 else None
    bekleyen = con.execute("SELECT COALESCE(SUM(miktar - gelen_miktar),0) FROM satin_alma "
                           "WHERE urun_id=? AND durum IN ('Bekliyor','Onay bekliyor')", (u["id"],)).fetchone()[0]
    if kac_gun is None:
        durum = "Satış yok"
    elif en_ucuz and kac_gun <= en_ucuz["teslim_suresi_gun"]:
        durum = "Acil"
    elif en_ucuz and kac_gun <= en_ucuz["teslim_suresi_gun"] * 2 or u["stok"] < u["min_stok"]:
        durum = "Yakında sipariş verilmeli"
    else:
        durum = "Yeterli"
    # stok bekleyen müşteri siparişleri (önce bunlar karşılanmalı)
    musteri_bekliyor = con.execute(
        "SELECT COALESCE(SUM(k.miktar),0) FROM satis_kalemleri k JOIN satis_siparisleri s ON s.id=k.siparis_id "
        "WHERE k.urun_id=? AND s.durum='Stok bekliyor'", (u["id"],)).fetchone()[0]
    if musteri_bekliyor and not durum.startswith("Acil"):
        durum = "Acil"
    if bekleyen and durum != "Yeterli":
        durum += f" (yolda {bekleyen} {u['birim']})"
    # öneri: bekleyen müşteri siparişlerini karşıla + stoğu minimumun 2 katına ya da
    # 30 günlük satışa (hangisi büyükse) tamamla
    hedef = max(u["min_stok"] * 2, round(gunluk * 30)) + musteri_bekliyor
    oneri = max(0, hedef - u["stok"] - bekleyen)
    bitis = (datetime.now() + timedelta(days=kac_gun)).strftime("%d.%m.%Y") if kac_gun is not None else None
    return {"id": u["id"], "kod": u["kod"], "ad": u["ad"], "stok": u["stok"], "min_stok": u["min_stok"],
            "birim": u["birim"], "gunluk_satis": round(gunluk, 2), "kac_gun_yeter": kac_gun,
            "tahmini_bitis": bitis, "yoldaki_miktar": bekleyen, "musteri_bekliyor": musteri_bekliyor,
            "en_ucuz_teslim_suresi": en_ucuz["teslim_suresi_gun"] if en_ucuz else None,
            "durum": durum, "onerilen_siparis": oneri}


# ======================================================================
#                              ARAÇLAR
# ======================================================================
def stok_durumu(urun=None):
    """Ürünlerin stok durumu; urun verilirse sadece o ürün."""
    con = baglan()
    if urun:
        u = urun_bul(con, urun)
        if not u:
            con.close()
            return {"hata": f"'{urun}' adında ürün bulunamadı"}
        sonuc = _urun_analizi(con, u)
    else:
        sonuc = [_urun_analizi(con, u) for u in con.execute("SELECT * FROM urunler ORDER BY id")]
    con.close()
    return sonuc


def stok_tahmini(artis_yuzde=0):
    """Satış hızına göre stokların ne zaman biteceği. artis_yuzde ile 'satışlar %X artarsa' senaryosu."""
    con = baglan()
    try:
        artis = float(artis_yuzde or 0)
    except (TypeError, ValueError):
        artis = 0.0
    liste = [_urun_analizi(con, u, artis) for u in con.execute("SELECT * FROM urunler")]
    con.close()
    liste.sort(key=lambda x: x["kac_gun_yeter"] if x["kac_gun_yeter"] is not None else 1e9)
    return {"senaryo": f"Satışlar %{artis:g} artarsa" if artis else "Mevcut satış hızı",
            "acil_urunler": [x["ad"] for x in liste if x["durum"].startswith("Acil") and "yolda" not in x["durum"]],
            "siparisi_yolda_olanlar": [x["ad"] for x in liste if "yolda" in x["durum"]],
            "urunler": liste}


def tedarikci_karsilastir(urun):
    """Bir ürünün tedarikçilerini karşılaştırır ve duruma göre en uygununu önerir."""
    con = baglan()
    u = urun_bul(con, urun)
    if not u:
        con.close()
        return {"hata": f"'{urun}' adında ürün bulunamadı"}
    analiz = _urun_analizi(con, u)
    sec = secenekler(con, u["id"])
    con.close()
    if not sec:
        return {"hata": f"{u['ad']} için kayıtlı tedarikçi yok"}
    kac_gun = analiz["kac_gun_yeter"]
    yetisenler = [s for s in sec if kac_gun is None or s["teslim_suresi_gun"] < kac_gun]
    if analiz["durum"].startswith("Acil"):
        # acil: stok bitmeden getirebilenler içinde en ucuzu; yoksa en hızlısı
        if yetisenler:
            secilen = min(yetisenler, key=lambda s: s["birim_fiyat"])
            neden = (f"Stok {kac_gun} günde bitiyor. {secilen['tedarikci']} {secilen['teslim_suresi_gun']} günde "
                     f"getirebiliyor; stok bitmeden yetişebilenler içinde en uygun fiyatlı o.")
        else:
            secilen = min(sec, key=lambda s: s["teslim_suresi_gun"])
            neden = (f"Stok {kac_gun} günde bitiyor ve hiçbir tedarikçi zamanında yetişemiyor; "
                     f"en hızlı olan {secilen['tedarikci']} ({secilen['teslim_suresi_gun']} gün) seçildi.")
    else:
        # acil değil: zamanında teslim oranı %75 ve üzeri olanlar içinde en ucuzu
        guvenilir = [s for s in sec if s["zamaninda_teslim_orani"] >= 0.75] or sec
        secilen = min(guvenilir, key=lambda s: s["birim_fiyat"])
        neden = (f"Acil değil, bu yüzden fiyat öncelikli. {secilen['tedarikci']} güvenilir "
                 f"(zamanında teslim %{secilen['zamaninda_teslim_orani']*100:.0f}) tedarikçiler içinde en ucuzu.")
    for s in sec:
        s["zamaninda_teslim"] = f"%{s.pop('zamaninda_teslim_orani')*100:.0f}"
    return {"urun": u["ad"], "stok": u["stok"], "kac_gun_yeter": kac_gun, "durum": analiz["durum"],
            "secenekler": sec, "onerilen_tedarikci": secilen["tedarikci"],
            "onerilen_tedarikci_id": secilen["tedarikci_id"], "neden": neden,
            "onerilen_miktar": analiz["onerilen_siparis"]}


def satin_alma_olustur(urun, miktar=None, tedarikci=None, _kaynak="Tedarik Ajanı"):
    """Tedarikçiye satın alma siparişi verir. Miktar/tedarikçi verilmezse önerilen kullanılır.
    Onay limitinin üzerindeki siparişler insan onayına düşer."""
    oneri = tedarikci_karsilastir(urun)
    if "hata" in oneri:
        return oneri
    con = baglan()
    u = urun_bul(con, urun)
    try:
        miktar = int(miktar) if miktar not in (None, "", 0, "0") else oneri["onerilen_miktar"]
    except (TypeError, ValueError):
        miktar = oneri["onerilen_miktar"]
    if miktar <= 0:
        con.close()
        return {"bilgi": f"{u['ad']} için sipariş gerekmiyor (stok ve yoldaki miktar yeterli)."}
    sec = {s["tedarikci"]: s for s in oneri["secenekler"]}
    if tedarikci:
        bulunan = [s for ad, s in sec.items() if tr_kucuk(tedarikci) in tr_kucuk(ad)] or \
                  [s for s in sec.values() if str(s["tedarikci_id"]) == str(tedarikci)]
        if not bulunan:
            con.close()
            return {"hata": f"{u['ad']} için '{tedarikci}' tedarikçisi yok. Seçenekler: {', '.join(sec)}"}
        s = bulunan[0]
    else:
        s = sec[oneri["onerilen_tedarikci"]]
    tutar = round(s["birim_fiyat"] * miktar, 2)
    limit = onay_limiti(con)
    durum = "Onay bekliyor" if tutar > limit else "Bekliyor"
    beklenen = (datetime.now() + timedelta(days=s["teslim_suresi_gun"])).strftime("%Y-%m-%d")
    cur = con.execute("INSERT INTO satin_alma (urun_id, tedarikci_id, miktar, birim_fiyat, tutar, tarih, "
                      "beklenen_tarih, durum, gelen_miktar, olusturan) VALUES (?,?,?,?,?,?,?,?,0,?)",
                      (u["id"], s["tedarikci_id"], miktar, s["birim_fiyat"], tutar, simdi(), beklenen, durum, _kaynak))
    islem_kaydet(con, _kaynak, f"Satın alma #{cur.lastrowid} oluşturdu",
                 f"{u['ad']} {miktar} {u['birim']} - {s['tedarikci']} - {tutar:.2f} TL - {durum}")
    con.commit()
    con.close()
    sonuc = {"satin_alma_no": cur.lastrowid, "urun": u["ad"], "miktar": miktar, "tedarikci": s["tedarikci"],
             "birim_fiyat": s["birim_fiyat"], "tutar_TL": tutar, "beklenen_teslim": beklenen, "durum": durum,
             "tedarikci_secim_nedeni": oneri["neden"] if not tedarikci else "Kullanıcının istediği tedarikçi"}
    if durum == "Onay bekliyor":
        sonuc["not"] = (f"Tutar onay limitini ({limit:.0f} TL) aştığı için sipariş yöneticinin onayını bekliyor. "
                        f"Ajanlar bu siparişi kendileri onaylayamaz; onay arayüzdeki Satın alma sekmesinden verilir.")
    return sonuc


def satis_siparisi_olustur(musteri, kalemler):
    """Müşteri siparişi. Stok yetiyorsa sevk eder ve stoktan düşer; yetmiyorsa 'Stok bekliyor' yapar."""
    con = baglan()
    if isinstance(kalemler, str):                     # bazı modeller listeyi metin olarak gönderir
        try:
            kalemler = json.loads(kalemler)
        except json.JSONDecodeError:
            kalemler = []
    if isinstance(kalemler, dict):
        kalemler = [kalemler]
    if not kalemler:
        con.close()
        return {"hata": "Siparişte ürün yok"}
    m = None
    for r in con.execute("SELECT * FROM musteriler"):
        if tr_kucuk(musteri) in tr_kucuk(r["ad"]) or tr_kucuk(r["ad"]) in tr_kucuk(musteri):
            m = r
            break
    if not m:
        cur = con.execute("INSERT INTO musteriler (ad, sehir) VALUES (?,?)", (str(musteri).strip(), ""))
        m = con.execute("SELECT * FROM musteriler WHERE id=?", (cur.lastrowid,)).fetchone()
        islem_kaydet(con, "Satış Ajanı", "Yeni müşteri kaydı", m["ad"])
    satirlar, eksikler = [], []
    for k in kalemler:
        u = urun_bul(con, k.get("urun") or k.get("urun_id") or k.get("ad"))
        if not u:
            con.close()
            return {"hata": f"'{k}' ürünü bulunamadı"}
        try:
            mk = int(k.get("miktar", 0))
        except (TypeError, ValueError):
            mk = 0
        if mk <= 0:
            con.close()
            return {"hata": f"{u['ad']} için miktar pozitif olmalı"}
        satirlar.append((u, mk))
        if u["stok"] < mk:
            eksikler.append({"urun": u["ad"], "urun_id": u["id"], "istenen": mk, "stokta": u["stok"],
                             "eksik": mk - u["stok"]})
    durum = "Stok bekliyor" if eksikler else "Sevk edildi"
    cur = con.execute("INSERT INTO satis_siparisleri (musteri_id, tarih, durum) VALUES (?,?,?)",
                      (m["id"], simdi(), durum))
    sno = cur.lastrowid
    toplam = 0.0
    for u, mk in satirlar:
        con.execute("INSERT INTO satis_kalemleri (siparis_id, urun_id, miktar, birim_fiyat) VALUES (?,?,?,?)",
                    (sno, u["id"], mk, u["satis_fiyati"]))
        toplam += mk * u["satis_fiyati"]
        if not eksikler:
            con.execute("UPDATE urunler SET stok = stok - ? WHERE id=?", (mk, u["id"]))
            stok_hareketi(con, u["id"], "Çıkış", mk, f"Satış siparişi #{sno} sevk edildi")
    ozet = ", ".join(f"{u['ad']} {mk}" for u, mk in satirlar)
    islem_kaydet(con, "Satış Ajanı", f"Satış siparişi #{sno} ({durum})", f"{m['ad']}: {ozet} - {toplam:.2f} TL")
    con.commit()
    sonuc = {"siparis_no": sno, "musteri": m["ad"], "durum": durum, "toplam_TL": round(toplam, 2),
             "kalemler": [{"urun": u["ad"], "miktar": mk} for u, mk in satirlar]}
    if eksikler:
        sonuc["eksikler"] = eksikler
        sonuc["not"] = "Stok yetersiz olduğu için sipariş sevk edilmedi. Eksik ürünler için Tedarik Ajanı'na devret."
    else:
        dusenler = []
        for u, _ in satirlar:
            y = con.execute("SELECT stok, min_stok FROM urunler WHERE id=?", (u["id"],)).fetchone()
            if y["stok"] < y["min_stok"]:
                dusenler.append({"urun": u["ad"], "kalan_stok": y["stok"], "min_stok": y["min_stok"]})
        if dusenler:
            sonuc["minimumun_altina_dusenler"] = dusenler
            sonuc["not"] = "Sevkiyat sonrası bazı ürünler minimum stoğun altına düştü; Tedarik Ajanı'na bildir."
    con.close()
    return sonuc


def siparis_listesi(musteri=None, adet=10):
    """Son satış siparişleri (müşteriye göre filtrelenebilir)."""
    con = baglan()
    rows = con.execute("""SELECT s.id, m.ad AS musteri, s.tarih, s.durum,
                                 ROUND(SUM(k.miktar*k.birim_fiyat),2) AS tutar,
                                 GROUP_CONCAT(u.ad || ' x' || k.miktar, ', ') AS kalemler
                          FROM satis_siparisleri s JOIN musteriler m ON m.id=s.musteri_id
                          JOIN satis_kalemleri k ON k.siparis_id=s.id JOIN urunler u ON u.id=k.urun_id
                          GROUP BY s.id ORDER BY s.id DESC""").fetchall()
    con.close()
    liste = [dict(r) for r in rows]
    if musteri:
        liste = [r for r in liste if tr_kucuk(musteri) in tr_kucuk(r["musteri"])]
    return liste[:int(adet or 10)]


def bekleyen_satislari_sevk_et():
    """Stok bekleyen satış siparişlerinden stoğu artık yetenleri sevk eder."""
    con = baglan()
    sevk, bekleyen = [], []
    for s in con.execute("SELECT s.id, m.ad FROM satis_siparisleri s JOIN musteriler m ON m.id=s.musteri_id "
                         "WHERE s.durum='Stok bekliyor' ORDER BY s.id").fetchall():
        kal = con.execute("SELECT k.urun_id, k.miktar, u.stok, u.ad FROM satis_kalemleri k "
                          "JOIN urunler u ON u.id=k.urun_id WHERE k.siparis_id=?", (s["id"],)).fetchall()
        if all(k["stok"] >= k["miktar"] for k in kal):
            for k in kal:
                con.execute("UPDATE urunler SET stok = stok - ? WHERE id=?", (k["miktar"], k["urun_id"]))
                stok_hareketi(con, k["urun_id"], "Çıkış", k["miktar"], f"Satış siparişi #{s['id']} sevk edildi")
            con.execute("UPDATE satis_siparisleri SET durum='Sevk edildi' WHERE id=?", (s["id"],))
            islem_kaydet(con, "Satış Ajanı", f"Satış siparişi #{s['id']} sevk edildi", s["ad"])
            sevk.append({"siparis_no": s["id"], "musteri": s["ad"]})
        else:
            bekleyen.append({"siparis_no": s["id"], "musteri": s["ad"],
                             "eksik": [f"{k['ad']} ({k['miktar'] - k['stok']})" for k in kal if k["stok"] < k["miktar"]]})
    con.commit()
    con.close()
    return {"sevk_edilenler": sevk, "hala_bekleyenler": bekleyen}


def tedarikci_epostasi():
    """Onaylanmış ve bekleyen satın almalar için tedarikçi başına e-posta taslağı (gönderilmez)."""
    con = baglan()
    rows = con.execute("""SELECT t.ad AS tedarikci, t.eposta, sa.id, u.ad, u.birim, sa.miktar, sa.birim_fiyat,
                                 sa.tutar, sa.beklenen_tarih
                          FROM satin_alma sa JOIN urunler u ON u.id=sa.urun_id JOIN tedarikciler t ON t.id=sa.tedarikci_id
                          WHERE sa.durum='Bekliyor' ORDER BY t.ad, sa.id""").fetchall()
    onay = con.execute("SELECT COUNT(*) FROM satin_alma WHERE durum='Onay bekliyor'").fetchone()[0]
    con.close()
    if not rows:
        return {"hata": "Gönderilecek onaylı sipariş yok." + (f" {onay} sipariş onay bekliyor." if onay else "")}
    gruplar = {}
    for r in rows:
        gruplar.setdefault((r["tedarikci"], r["eposta"]), []).append(r)
    taslaklar = []
    for (ted, eposta), kal in gruplar.items():
        satir = "\n".join(f"- {k['ad']}: {k['miktar']} {k['birim']} x {k['birim_fiyat']:.2f} TL = "
                          f"{k['tutar']:.2f} TL (Sipariş No: {k['id']}, istenen teslim: {k['beklenen_tarih']})"
                          for k in kal)
        toplam = sum(k["tutar"] for k in kal)
        taslaklar.append({"kime": eposta, "konu": f"Satın alma siparişi - {ted}",
                          "metin": f"Sayın {ted} yetkilisi,\n\nAşağıdaki ürünler için satın alma siparişimizi "
                                   f"iletiyoruz:\n\n{satir}\n\nToplam: {toplam:.2f} TL\n\n"
                                   f"Teslim tarihlerine uyulmasını rica ederiz.\n\nİyi çalışmalar,\nSatın Alma Birimi"})
    sonuc = {"not": "Taslaklar hazırlandı, e-posta gönderilmedi.", "taslaklar": taslaklar}
    if onay:
        sonuc["onay_bekleyen"] = f"{onay} sipariş onay beklediği için taslaklara eklenmedi."
    return sonuc


def mal_kabul(satin_alma_no=None, gelen_miktar=None, urun=None):
    """Depoya gelen malı teslim alır. Numara/ürün verilmezse bekleyen tüm siparişler tam teslim alınır.
    gelen_miktar ile kısmi teslim kaydedilebilir. Tedarikçi faturası otomatik gelir (simülasyon)."""
    con = baglan()
    q = ("SELECT sa.*, u.ad AS urun_ad, u.birim, t.ad AS tedarikci FROM satin_alma sa "
         "JOIN urunler u ON u.id=sa.urun_id JOIN tedarikciler t ON t.id=sa.tedarikci_id WHERE sa.durum='Bekliyor'")
    rows = con.execute(q).fetchall()
    if satin_alma_no:
        rows = [r for r in rows if str(r["id"]) == str(satin_alma_no)]
    elif urun:
        u = urun_bul(con, urun)
        rows = [r for r in rows if u and r["urun_id"] == u["id"]]
    if not rows:
        onay = con.execute("SELECT COUNT(*) FROM satin_alma WHERE durum='Onay bekliyor'").fetchone()[0]
        con.close()
        return {"hata": "Teslim alınacak (onaylı) sipariş yok." + (f" {onay} sipariş hâlâ onay bekliyor." if onay else "")}
    sonuc = []
    for r in rows:
        gelen = r["miktar"]
        if gelen_miktar not in (None, "") and len(rows) == 1:
            gelen = max(0, min(int(gelen_miktar), r["miktar"]))
        durum = "Teslim alındı" if gelen == r["miktar"] else "Kısmi teslim"
        con.execute("UPDATE satin_alma SET durum=?, gelen_miktar=? WHERE id=?", (durum, gelen, r["id"]))
        con.execute("UPDATE urunler SET stok = stok + ? WHERE id=?", (gelen, r["urun_id"]))
        stok_hareketi(con, r["urun_id"], "Giriş", gelen, f"Satın alma #{r['id']} {durum.lower()}")
        # tedarikçi faturası (simülasyon): sipariş miktarı faturalanır; Hareket Ltd. güncel fiyat uyguluyor
        f_fiyat = round(r["birim_fiyat"] * (1.05 if r["tedarikci"] == "Hareket Ltd." else 1.0), 2)
        con.execute("INSERT INTO faturalar (satin_alma_id, tedarikci_id, miktar, birim_fiyat, tutar, tarih, durum, aciklama) "
                    "VALUES (?,?,?,?,?,?,?,?)", (r["id"], r["tedarikci_id"], r["miktar"], f_fiyat,
                                                 round(f_fiyat * r["miktar"], 2), simdi(), "Kontrol bekliyor", ""))
        islem_kaydet(con, "Tedarik Ajanı", f"Satın alma #{r['id']} mal kabul ({durum})",
                     f"{r['urun_ad']} {gelen}/{r['miktar']} {r['birim']} - {r['tedarikci']}")
        sonuc.append({"satin_alma_no": r["id"], "urun": r["urun_ad"], "siparis": r["miktar"], "gelen": gelen,
                      "durum": durum})
    con.commit()
    con.close()
    sevk = bekleyen_satislari_sevk_et()
    cevap = {"teslim_alinanlar": sonuc, "not": "Tedarikçi faturaları geldi; kontrolü Muhasebe Ajanı yapar."}
    if sevk["sevk_edilenler"]:
        cevap["stok_bekleyen_satislardan_sevk_edilenler"] = sevk["sevk_edilenler"]
    return cevap


def bekleyen_onaylar():
    """Yönetici onayı bekleyen satın almalar (ajanlar onaylayamaz, sadece listeler)."""
    con = baglan()
    rows = con.execute("""SELECT sa.id AS satin_alma_no, u.ad AS urun, sa.miktar, t.ad AS tedarikci, sa.tutar,
                                 sa.olusturan FROM satin_alma sa JOIN urunler u ON u.id=sa.urun_id
                          JOIN tedarikciler t ON t.id=sa.tedarikci_id WHERE sa.durum='Onay bekliyor'""").fetchall()
    limit = onay_limiti(con)
    con.close()
    return {"onay_limiti_TL": limit, "bekleyenler": [dict(r) for r in rows],
            "not": "Onay ya da red arayüzdeki Satın alma sekmesinden yönetici tarafından verilir."}


def fatura_kontrol():
    """Kontrol bekleyen tedarikçi faturalarını sipariş ve teslimatla karşılaştırır (üç yönlü eşleştirme)."""
    con = baglan()
    rows = con.execute("""SELECT f.*, sa.miktar AS siparis_miktar, sa.gelen_miktar, sa.birim_fiyat AS siparis_fiyat,
                                 u.ad AS urun, t.ad AS tedarikci
                          FROM faturalar f JOIN satin_alma sa ON sa.id=f.satin_alma_id
                          JOIN urunler u ON u.id=sa.urun_id JOIN tedarikciler t ON t.id=f.tedarikci_id
                          WHERE f.durum='Kontrol bekliyor'""").fetchall()
    if not rows:
        con.close()
        return {"bilgi": "Kontrol bekleyen fatura yok."}
    sonuc = []
    for f in rows:
        sorunlar = []
        dogru_tutar = round(f["gelen_miktar"] * f["siparis_fiyat"], 2)
        if f["miktar"] != f["gelen_miktar"]:
            sorunlar.append(f"Faturada {f['miktar']} birim var ama depoya {f['gelen_miktar']} birim geldi")
        if abs(f["birim_fiyat"] - f["siparis_fiyat"]) > 0.005:
            sorunlar.append(f"Birim fiyat siparişte {f['siparis_fiyat']:.2f} TL, faturada {f['birim_fiyat']:.2f} TL")
        fark = round(f["tutar"] - dogru_tutar, 2)
        durum = "Uyuşmazlık" if sorunlar else "Onaylandı"
        aciklama = "; ".join(sorunlar) if sorunlar else "Sipariş, teslimat ve fatura uyumlu"
        con.execute("UPDATE faturalar SET durum=?, aciklama=? WHERE id=?", (durum, aciklama, f["id"]))
        islem_kaydet(con, "Muhasebe Ajanı", f"Fatura #{f['id']} kontrol edildi ({durum})",
                     f"{f['tedarikci']} - {f['urun']} - {aciklama}" + (f" - fazla tutar {fark:.2f} TL" if fark > 0 else ""))
        sonuc.append({"fatura_no": f["id"], "tedarikci": f["tedarikci"], "urun": f["urun"],
                      "siparis": f["siparis_miktar"], "teslim_alinan": f["gelen_miktar"], "faturalanan": f["miktar"],
                      "fatura_tutari_TL": f["tutar"], "olmasi_gereken_TL": dogru_tutar,
                      "fazla_faturalanan_TL": fark if fark > 0 else 0, "durum": durum, "aciklama": aciklama})
    con.commit()
    con.close()
    return {"kontrol_edilen": len(sonuc), "uyusmazlik": sum(1 for s in sonuc if s["durum"] == "Uyuşmazlık"),
            "faturalar": sonuc}


def rapor(tur="ozet", gun=30):
    """Raporlar: ozet | satis | satin_alma | stok_degeri"""
    con = baglan()
    try:
        gun = int(gun or 30)
    except (TypeError, ValueError):
        gun = 30
    aralik = f"-{gun} days"
    tur = tr_kucuk(tur or "ozet").replace(" ", "_").replace("ı", "i").replace("ş", "s")
    if tur.startswith("satin") or "harca" in tur:
        rows = con.execute("""SELECT t.ad AS tedarikci, COUNT(*) AS siparis, ROUND(SUM(sa.tutar),2) AS tutar_TL
                              FROM satin_alma sa JOIN tedarikciler t ON t.id=sa.tedarikci_id
                              WHERE sa.tarih >= datetime('now','localtime',?) AND sa.durum!='Reddedildi'
                              GROUP BY t.ad ORDER BY tutar_TL DESC""", (aralik,)).fetchall()
        liste = [dict(r) for r in rows]
        sonuc = {"rapor": f"Son {gun} gün satın alma harcaması (tedarikçiye göre)", "satirlar": liste,
                 "toplam_TL": round(sum(r["tutar_TL"] for r in liste), 2)}
    elif tur.startswith("satis") or "ciro" in tur:
        urun = con.execute("""SELECT u.ad AS urun, SUM(k.miktar) AS miktar, ROUND(SUM(k.miktar*k.birim_fiyat),2) AS ciro_TL
                              FROM satis_kalemleri k JOIN satis_siparisleri s ON s.id=k.siparis_id
                              JOIN urunler u ON u.id=k.urun_id
                              WHERE s.tarih >= datetime('now','localtime',?) AND s.durum='Sevk edildi'
                              GROUP BY u.ad ORDER BY ciro_TL DESC""", (aralik,)).fetchall()
        musteri = con.execute("""SELECT m.ad AS musteri, COUNT(DISTINCT s.id) AS siparis,
                                        ROUND(SUM(k.miktar*k.birim_fiyat),2) AS ciro_TL
                                 FROM satis_siparisleri s JOIN musteriler m ON m.id=s.musteri_id
                                 JOIN satis_kalemleri k ON k.siparis_id=s.id
                                 WHERE s.tarih >= datetime('now','localtime',?) AND s.durum='Sevk edildi'
                                 GROUP BY m.ad ORDER BY ciro_TL DESC""", (aralik,)).fetchall()
        sonuc = {"rapor": f"Son {gun} gün satış", "urune_gore": [dict(r) for r in urun],
                 "musteriye_gore": [dict(r) for r in musteri],
                 "toplam_ciro_TL": round(sum(r["ciro_TL"] for r in urun), 2)}
    elif tur.startswith("stok"):
        rows = con.execute("""SELECT kategori, COUNT(*) AS urun_sayisi, ROUND(SUM(stok*maliyet),2) AS stok_degeri_TL
                              FROM urunler GROUP BY kategori ORDER BY stok_degeri_TL DESC""").fetchall()
        liste = [dict(r) for r in rows]
        sonuc = {"rapor": "Stok değeri (maliyet üzerinden, kategoriye göre)", "satirlar": liste,
                 "toplam_TL": round(sum(r["stok_degeri_TL"] for r in liste), 2)}
    else:
        sonuc = ozet(con, gun)
    con.close()
    return sonuc


def ozet(con=None, gun=30):
    kapat = con is None
    con = con or baglan()
    aralik = f"-{gun} days"
    ciro, smm = con.execute("""SELECT COALESCE(SUM(k.miktar*k.birim_fiyat),0), COALESCE(SUM(k.miktar*u.maliyet),0)
                               FROM satis_kalemleri k JOIN satis_siparisleri s ON s.id=k.siparis_id
                               JOIN urunler u ON u.id=k.urun_id
                               WHERE s.tarih >= datetime('now','localtime',?) AND s.durum='Sevk edildi'""",
                            (aralik,)).fetchone()
    harcama = con.execute("SELECT COALESCE(SUM(tutar),0) FROM satin_alma WHERE tarih >= datetime('now','localtime',?) "
                          "AND durum!='Reddedildi'", (aralik,)).fetchone()[0]
    sonuc = {
        "donem": f"Son {gun} gün",
        "satis_cirosu_TL": round(ciro, 2),
        "brut_kar_TL": round(ciro - smm, 2),
        "satin_alma_harcamasi_TL": round(harcama, 2),
        "stok_degeri_TL": round(con.execute("SELECT SUM(stok*maliyet) FROM urunler").fetchone()[0], 2),
        "acil_urun": sum(1 for u in con.execute("SELECT * FROM urunler")
                         if (d := _urun_analizi(con, u)["durum"]).startswith("Acil") and "yolda" not in d),
        "siparisi_yolda_acil": sum(1 for u in con.execute("SELECT * FROM urunler")
                                   if (d := _urun_analizi(con, u)["durum"]).startswith("Acil") and "yolda" in d),
        "onay_bekleyen_satin_alma": con.execute("SELECT COUNT(*) FROM satin_alma WHERE durum='Onay bekliyor'").fetchone()[0],
        "yoldaki_satin_alma": con.execute("SELECT COUNT(*) FROM satin_alma WHERE durum='Bekliyor'").fetchone()[0],
        "stok_bekleyen_satis": con.execute("SELECT COUNT(*) FROM satis_siparisleri WHERE durum='Stok bekliyor'").fetchone()[0],
        "kontrol_bekleyen_fatura": con.execute("SELECT COUNT(*) FROM faturalar WHERE durum='Kontrol bekliyor'").fetchone()[0],
        "uyusmazlikli_fatura": con.execute("SELECT COUNT(*) FROM faturalar WHERE durum='Uyuşmazlık'").fetchone()[0],
    }
    if kapat:
        con.close()
    return sonuc


# ---------------- kullanıcı (insan) işlemleri: ajanlar bunları çağıramaz ----------------
def onay_ver(satin_alma_no, onayla=True):
    con = baglan()
    r = con.execute("SELECT sa.*, u.ad FROM satin_alma sa JOIN urunler u ON u.id=sa.urun_id "
                    "WHERE sa.id=? AND sa.durum='Onay bekliyor'", (satin_alma_no,)).fetchone()
    if not r:
        con.close()
        return {"hata": "Onay bekleyen böyle bir sipariş yok"}
    yeni = "Bekliyor" if onayla else "Reddedildi"
    con.execute("UPDATE satin_alma SET durum=? WHERE id=?", (yeni, satin_alma_no))
    islem_kaydet(con, "Kullanıcı", f"Satın alma #{satin_alma_no} {'onaylandı' if onayla else 'reddedildi'}",
                 f"{r['ad']} {r['miktar']} - {r['tutar']:.2f} TL")
    con.commit()
    con.close()
    return {"satin_alma_no": satin_alma_no, "durum": yeni}
