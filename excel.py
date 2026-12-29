"""
Excel desteği - ek paket gerekmez (.xlsx dosyası aslında içinde XML olan bir zip'tir).

  excel_oku(veri, dosya_adi)  -> .xlsx veya .csv dosyasından satırlar
  urunleri_yukle(satirlar)    -> ürün kartlarını ekler/günceller
  excel_yaz(sayfalar)         -> birden çok sayfalı .xlsx dosyası üretir
  disa_aktar()                -> stok, satış, satın alma, fatura sayfalarıyla rapor
"""

import csv
import io
import re
import zipfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from araclar import tr_kucuk
from veritabani import baglan, islem_kaydet, stok_hareketi

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


# ---------------- okuma ----------------
def _sutun_no(ref):
    harf = re.match(r"[A-Z]+", ref).group()
    n = 0
    for h in harf:
        n = n * 26 + ord(h) - 64
    return n - 1


def _xlsx_oku(veri):
    z = zipfile.ZipFile(io.BytesIO(veri))
    paylasilan = []
    if "xl/sharedStrings.xml" in z.namelist():
        kok = ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in kok.findall("m:si", NS):
            paylasilan.append("".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")))
    sayfalar = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
    if not sayfalar:
        raise ValueError("Excel dosyasında sayfa bulunamadı")
    kok = ET.fromstring(z.read(sayfalar[0]))
    satirlar = []
    for row in kok.iter(f"{{{NS['m']}}}row"):
        hucreler = {}
        for c in row.findall("m:c", NS):
            tip, v = c.get("t"), c.find("m:v", NS)
            if tip == "s" and v is not None:
                deger = paylasilan[int(v.text)]
            elif tip == "inlineStr":
                deger = "".join(t.text or "" for t in c.iter(f"{{{NS['m']}}}t"))
            else:
                deger = v.text if v is not None else ""
            hucreler[_sutun_no(c.get("r"))] = deger
        if hucreler:
            satirlar.append([hucreler.get(i, "") for i in range(max(hucreler) + 1)])
    return satirlar


def _csv_oku(veri):
    metin = veri.decode("utf-8-sig", errors="replace")
    ayirici = ";" if metin.count(";") > metin.count(",") else ","
    return [r for r in csv.reader(io.StringIO(metin), delimiter=ayirici) if any(h.strip() for h in r)]


def excel_oku(veri, dosya_adi):
    if dosya_adi.lower().endswith(".csv"):
        return _csv_oku(veri)
    if dosya_adi.lower().endswith((".xlsx", ".xlsm")):
        return _xlsx_oku(veri)
    raise ValueError("Sadece .xlsx veya .csv dosyası yüklenebilir (eski .xls desteklenmez, Excel'de "
                     "'Farklı kaydet → .xlsx' yapabilirsin)")


# ---------------- ürünleri içe aktarma ----------------
BASLIKLAR = {
    "kod": ["kod", "ürün kodu", "urun kodu", "stok kodu", "code", "sku"],
    "ad": ["ad", "ürün", "urun", "ürün adı", "urun adi", "ürün adi", "name", "açıklama"],
    "kategori": ["kategori", "grup", "category"],
    "birim": ["birim", "unit"],
    "stok": ["stok", "miktar", "stok miktarı", "mevcut", "quantity", "stock"],
    "min_stok": ["min stok", "min_stok", "minimum stok", "minimum", "kritik stok", "min"],
    "satis_fiyati": ["satış fiyatı", "satis fiyati", "satis_fiyati", "satış", "fiyat", "price"],
    "maliyet": ["maliyet", "alış fiyatı", "alis fiyati", "cost"],
}


def _sayi(s, varsayilan=0.0):
    if s in (None, ""):
        return varsayilan
    s = str(s).strip().replace("₺", "").replace("TL", "").strip()
    if "," in s and "." in s:          # 1.234,56 -> 1234.56
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return varsayilan


def urunleri_yukle(satirlar):
    if len(satirlar) < 2:
        return {"hata": "Dosyada başlık satırı ve en az bir ürün olmalı"}
    baslik = [tr_kucuk(h) for h in satirlar[0]]
    eslesme = {}
    for alan, adlar in BASLIKLAR.items():
        for i, h in enumerate(baslik):
            if h in adlar and alan not in eslesme and i not in eslesme.values():
                eslesme[alan] = i
    if "ad" not in eslesme and "kod" not in eslesme:
        return {"hata": "Başlıklarda 'Kod' ya da 'Ürün adı' sütunu bulunamadı. Bulunan başlıklar: "
                        + ", ".join(satirlar[0])}
    al = lambda r, alan: (r[eslesme[alan]].strip() if alan in eslesme and eslesme[alan] < len(r) else "")
    con = baglan()
    eklenen, guncellenen, atlanan = [], [], 0
    for r in satirlar[1:]:
        kod, ad = al(r, "kod"), al(r, "ad")
        if not kod and not ad:
            atlanan += 1
            continue
        mevcut = None
        if kod:
            mevcut = con.execute("SELECT * FROM urunler WHERE kod=?", (kod,)).fetchone()
        if not mevcut and ad:
            mevcut = con.execute("SELECT * FROM urunler WHERE ad=?", (ad,)).fetchone()
        if mevcut:
            yeni_stok = int(_sayi(al(r, "stok"), mevcut["stok"]))
            con.execute("""UPDATE urunler SET ad=?, kategori=?, birim=?, stok=?, min_stok=?, satis_fiyati=?, maliyet=?
                           WHERE id=?""",
                        (ad or mevcut["ad"], al(r, "kategori") or mevcut["kategori"], al(r, "birim") or mevcut["birim"],
                         yeni_stok, int(_sayi(al(r, "min_stok"), mevcut["min_stok"])),
                         _sayi(al(r, "satis_fiyati"), mevcut["satis_fiyati"]), _sayi(al(r, "maliyet"), mevcut["maliyet"]),
                         mevcut["id"]))
            if yeni_stok != mevcut["stok"]:
                fark = yeni_stok - mevcut["stok"]
                stok_hareketi(con, mevcut["id"], "Giriş" if fark > 0 else "Çıkış", abs(fark), "Excel ile sayım düzeltmesi")
            guncellenen.append(ad or mevcut["ad"])
        else:
            kod = kod or "URN-" + re.sub(r"[^A-Z0-9]", "", tr_kucuk(ad).upper().replace("İ", "I"))[:6]
            cur = con.execute("INSERT INTO urunler (kod, ad, kategori, birim, stok, min_stok, satis_fiyati, maliyet) "
                              "VALUES (?,?,?,?,?,?,?,?)",
                              (kod, ad or kod, al(r, "kategori") or "Genel", al(r, "birim") or "adet",
                               int(_sayi(al(r, "stok"))), int(_sayi(al(r, "min_stok"))),
                               _sayi(al(r, "satis_fiyati")), _sayi(al(r, "maliyet"))))
            stok_hareketi(con, cur.lastrowid, "Giriş", int(_sayi(al(r, "stok"))), "Excel ile açılış stoğu")
            eklenen.append(ad or kod)
    islem_kaydet(con, "Kullanıcı", "Excel'den ürün yüklendi",
                 f"{len(eklenen)} yeni, {len(guncellenen)} güncellenen ürün")
    con.commit()
    con.close()
    return {"eklenen": eklenen, "guncellenen": guncellenen, "atlanan_satir": atlanan}


# ---------------- yazma ----------------
def _hucre(ref, deger):
    if isinstance(deger, (int, float)) and not isinstance(deger, bool):
        return f'<c r="{ref}"><v>{deger}</v></c>'
    return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(str(deger if deger is not None else ""))}</t></is></c>'


def _sutun_harf(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def excel_yaz(sayfalar):
    """sayfalar: [(sayfa adı, [başlık satırı, satır, ...]), ...] -> .xlsx bayt"""
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i+1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                             for i in range(len(sayfalar))) + '</Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                   '</Relationships>')
        z.writestr("xl/workbook.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   + "".join(f'<sheet name="{escape(ad[:31])}" sheetId="{i+1}" r:id="rId{i+1}"/>'
                             for i, (ad, _) in enumerate(sayfalar)) + '</sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i+1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i+1}.xml"/>'
                             for i in range(len(sayfalar)))
                   + f'<Relationship Id="rId{len(sayfalar)+1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                   '</Relationships>')
        # stil 1 = kalın başlık
        z.writestr("xl/styles.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
                   '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
                   '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
                   '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
                   '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                   '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
                   '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
                   '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
        for i, (_, satirlar) in enumerate(sayfalar):
            genislik = [max(len(str(r[j])) if j < len(r) else 0 for r in satirlar) for j in range(len(satirlar[0]))] if satirlar else []
            cols = "".join(f'<col min="{j+1}" max="{j+1}" width="{min(max(w + 2, 8), 60)}" customWidth="1"/>'
                           for j, w in enumerate(genislik))
            rows = []
            for ri, r in enumerate(satirlar):
                hucreler = "".join(_hucre(f"{_sutun_harf(j)}{ri+1}", v) for j, v in enumerate(r))
                if ri == 0:
                    hucreler = hucreler.replace("<c ", '<c s="1" ')
                rows.append(f'<row r="{ri+1}">{hucreler}</row>')
            z.writestr(f"xl/worksheets/sheet{i+1}.xml",
                       '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                       '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                       '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" state="frozen"/></sheetView></sheetViews>'
                       f'<cols>{cols}</cols><sheetData>{"".join(rows)}</sheetData></worksheet>')
    return tampon.getvalue()


def disa_aktar():
    import araclar as A
    con = baglan()
    stok = [["Kod", "Ürün", "Kategori", "Birim", "Stok", "Min. stok", "Günlük satış", "Kaç gün yeter",
             "Durum", "Önerilen sipariş", "Satış fiyatı (TL)", "Maliyet (TL)", "Stok değeri (TL)"]]
    for u in con.execute("SELECT * FROM urunler ORDER BY id"):
        a = A._urun_analizi(con, u)
        stok.append([u["kod"], u["ad"], u["kategori"], u["birim"], u["stok"], u["min_stok"], a["gunluk_satis"],
                     a["kac_gun_yeter"] if a["kac_gun_yeter"] is not None else "", a["durum"], a["onerilen_siparis"],
                     u["satis_fiyati"], u["maliyet"], round(u["stok"] * u["maliyet"], 2)])
    satis = [["Sipariş no", "Tarih", "Müşteri", "Ürün", "Miktar", "Birim fiyat (TL)", "Tutar (TL)", "Durum"]]
    for r in con.execute("""SELECT s.id, s.tarih, m.ad AS musteri, u.ad, k.miktar, k.birim_fiyat, s.durum
                            FROM satis_siparisleri s JOIN musteriler m ON m.id=s.musteri_id
                            JOIN satis_kalemleri k ON k.siparis_id=s.id JOIN urunler u ON u.id=k.urun_id
                            ORDER BY s.id DESC"""):
        satis.append([r["id"], r["tarih"], r["musteri"], r["ad"], r["miktar"], r["birim_fiyat"],
                      round(r["miktar"] * r["birim_fiyat"], 2), r["durum"]])
    satin = [["No", "Tarih", "Ürün", "Tedarikçi", "Miktar", "Gelen", "Birim fiyat (TL)", "Tutar (TL)",
              "Beklenen teslim", "Durum", "Oluşturan"]]
    for r in con.execute("""SELECT sa.*, u.ad AS urun, t.ad AS tedarikci FROM satin_alma sa
                            JOIN urunler u ON u.id=sa.urun_id JOIN tedarikciler t ON t.id=sa.tedarikci_id
                            ORDER BY sa.id DESC"""):
        satin.append([r["id"], r["tarih"], r["urun"], r["tedarikci"], r["miktar"], r["gelen_miktar"],
                      r["birim_fiyat"], r["tutar"], r["beklenen_tarih"], r["durum"], r["olusturan"]])
    fatura = [["Fatura no", "Tarih", "Tedarikçi", "Satın alma no", "Miktar", "Birim fiyat (TL)", "Tutar (TL)",
               "Durum", "Açıklama"]]
    for r in con.execute("""SELECT f.*, t.ad AS tedarikci FROM faturalar f JOIN tedarikciler t ON t.id=f.tedarikci_id
                            ORDER BY f.id DESC"""):
        fatura.append([r["id"], r["tarih"], r["tedarikci"], r["satin_alma_id"], r["miktar"], r["birim_fiyat"],
                       r["tutar"], r["durum"], r["aciklama"]])
    gecmis = [["Tarih", "Kim", "İşlem", "Detay"]]
    for r in con.execute("SELECT * FROM islem_gecmisi ORDER BY id DESC"):
        gecmis.append([r["tarih"], r["kaynak"], r["islem"], r["detay"]])
    con.close()
    return excel_yaz([("Stok", stok), ("Satış", satis), ("Satın alma", satin), ("Faturalar", fatura),
                      ("İşlem geçmişi", gecmis)])


def ornek_dosya():
    """Excel'den yükleme özelliğini denemek için örnek ürün listesi."""
    return excel_yaz([("Ürünler", [
        ["Kod", "Ürün adı", "Kategori", "Birim", "Stok", "Min stok", "Satış fiyatı", "Maliyet"],
        ["RLM-6205", "Rulman 6205", "Hareket", "adet", 12, 20, 95, 52],
        ["ZNC-08", "Zincir 08B (5 m)", "Hareket", "adet", 6, 5, 640, 410],
        ["CVT-M8", "Cıvata M8", "Bağlantı elemanı", "adet", 350, 400, 1.6, 0.7],
        ["GRS-EP2", "Gres Yağı EP2 (1 kg)", "Kimyasal", "kutu", 18, 10, 260, 150],
        ["VDA-M6", "Vida M6", "Bağlantı elemanı", "adet", 150, 200, 1.2, 0.5],
    ])])
