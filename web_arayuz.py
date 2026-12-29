"""
ERP Asistanı - web arayüzü
Çalıştırma:  python web_arayuz.py   (tarayıcı kendiliğinden açılır: http://127.0.0.1:8000)
Ek paket gerekmez.
"""

import json
import os
import threading
import urllib.parse
import webbrowser
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import ajanlar as J
import araclar as A
import excel as E
import veritabani as V

PORT = 8000
KLASOR = os.path.dirname(os.path.abspath(__file__))
KILIT = threading.Lock()
EKIP = J.Ekip()


def panel_verisi():
    con = V.baglan()
    urunler = [A._urun_analizi(con, u) | {"kategori": u["kategori"], "satis_fiyati": u["satis_fiyati"],
                                           "maliyet": u["maliyet"]}
               for u in con.execute("SELECT * FROM urunler ORDER BY id")]
    bugun = datetime.now().date()
    ciro = {r[0]: r[1] for r in con.execute(
        """SELECT date(s.tarih), SUM(k.miktar*k.birim_fiyat) FROM satis_siparisleri s
           JOIN satis_kalemleri k ON k.siparis_id=s.id
           WHERE s.durum='Sevk edildi' AND s.tarih >= date('now','localtime','-30 days') GROUP BY date(s.tarih)""")}
    gunluk_ciro = [{"tarih": (bugun - timedelta(days=i)).isoformat(),
                    "ciro": round(ciro.get((bugun - timedelta(days=i)).isoformat(), 0), 2)} for i in range(29, -1, -1)]
    harcama = [dict(r) for r in con.execute(
        """SELECT t.ad AS tedarikci, ROUND(SUM(sa.tutar),2) AS tutar FROM satin_alma sa
           JOIN tedarikciler t ON t.id=sa.tedarikci_id
           WHERE sa.tarih >= datetime('now','localtime','-30 days') AND sa.durum!='Reddedildi'
           GROUP BY t.ad ORDER BY tutar DESC""")]
    satislar = [dict(r) for r in con.execute(
        """SELECT s.id, s.tarih, m.ad AS musteri, s.durum, ROUND(SUM(k.miktar*k.birim_fiyat),2) AS tutar,
                  GROUP_CONCAT(u.ad || ' × ' || k.miktar, ', ') AS kalemler
           FROM satis_siparisleri s JOIN musteriler m ON m.id=s.musteri_id
           JOIN satis_kalemleri k ON k.siparis_id=s.id JOIN urunler u ON u.id=k.urun_id
           GROUP BY s.id ORDER BY s.id DESC LIMIT 40""")]
    satin = [dict(r) for r in con.execute(
        """SELECT sa.id, sa.tarih, u.ad AS urun, u.birim, t.ad AS tedarikci, sa.miktar, sa.gelen_miktar,
                  sa.birim_fiyat, sa.tutar, sa.beklenen_tarih, sa.durum, sa.olusturan
           FROM satin_alma sa JOIN urunler u ON u.id=sa.urun_id JOIN tedarikciler t ON t.id=sa.tedarikci_id
           ORDER BY sa.id DESC""")]
    faturalar = [dict(r) for r in con.execute(
        """SELECT f.id, f.tarih, t.ad AS tedarikci, u.ad AS urun, f.satin_alma_id, f.miktar, f.birim_fiyat,
                  f.tutar, f.durum, f.aciklama FROM faturalar f JOIN tedarikciler t ON t.id=f.tedarikci_id
           JOIN satin_alma sa ON sa.id=f.satin_alma_id JOIN urunler u ON u.id=sa.urun_id ORDER BY f.id DESC""")]
    tedarik = [dict(r) for r in con.execute(
        """SELECT u.ad AS urun, t.ad AS tedarikci, ut.birim_fiyat, ut.teslim_suresi_gun, ut.zamaninda_teslim_orani
           FROM urun_tedarikci ut JOIN urunler u ON u.id=ut.urun_id JOIN tedarikciler t ON t.id=ut.tedarikci_id
           ORDER BY u.id, ut.birim_fiyat""")]
    gecmis = [dict(r) for r in con.execute("SELECT * FROM islem_gecmisi ORDER BY id DESC LIMIT 80")]
    limit = V.onay_limiti(con)
    con.close()
    return {"ozet": A.ozet(), "urunler": urunler, "gunluk_ciro": gunluk_ciro, "harcama": harcama,
            "satislar": satislar, "satin_alma": satin, "faturalar": faturalar, "tedarik": tedarik,
            "gecmis": gecmis, "onay_limiti": limit, "model": J.MODEL,
            "ajanlar": {k: {"ad": v["ad"], "simge": v["simge"], "gorev": v["gorev"]} for k, v in J.AJANLAR.items()}}


class Isleyici(BaseHTTPRequestHandler):
    def _gonder(self, kod, govde, tip="application/json; charset=utf-8", ek_baslik=None):
        if isinstance(govde, (dict, list)):
            govde = json.dumps(govde, ensure_ascii=False, default=str).encode()
        elif isinstance(govde, str):
            govde = govde.encode()
        self.send_response(kod)
        self.send_header("Content-Type", tip)
        self.send_header("Content-Length", str(len(govde)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (ek_baslik or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(govde)

    def _govde(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        return self.rfile.read(n) if n else b""

    def do_GET(self):
        yol = urllib.parse.urlparse(self.path).path
        if yol == "/":
            with open(os.path.join(KLASOR, "arayuz.html"), "rb") as f:
                self._gonder(200, f.read(), "text/html; charset=utf-8")
        elif yol == "/veri":
            self._gonder(200, panel_verisi())
        elif yol == "/brifing":
            self._gonder(200, J.brifing())
        elif yol in ("/aktar", "/ornek"):
            veri = E.disa_aktar() if yol == "/aktar" else E.ornek_dosya()
            ad = f"erp_rapor_{datetime.now():%Y%m%d_%H%M}.xlsx" if yol == "/aktar" else "ornek_urunler.xlsx"
            self._gonder(200, veri, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                         {"Content-Disposition": f'attachment; filename="{ad}"'})
        else:
            self.send_error(404)

    def do_POST(self):
        yol = urllib.parse.urlparse(self.path).path
        try:
            if yol == "/sor":
                soru = json.loads(self._govde() or b"{}").get("soru", "").strip()
                if not soru:
                    return self._gonder(400, {"hata": "Soru boş"})
                with KILIT:
                    try:
                        sonuc = EKIP.sor(soru)
                    except Exception as e:
                        sonuc = {"hata": str(e), "adimlar": [], "cevaplar": []}
                self._gonder(200, sonuc)
            elif yol == "/onay":
                g = json.loads(self._govde() or b"{}")
                self._gonder(200, A.onay_ver(int(g.get("no")), bool(g.get("onayla"))))
            elif yol == "/yukle":
                ad = urllib.parse.unquote(self.headers.get("X-Dosya-Adi", "dosya.xlsx"))
                try:
                    sonuc = E.urunleri_yukle(E.excel_oku(self._govde(), ad))
                except Exception as e:
                    sonuc = {"hata": f"Dosya okunamadı: {e}"}
                self._gonder(200, sonuc)
            elif yol == "/sifirla":
                with KILIT:
                    V.kur(sifirla=True)
                    EKIP.sohbet.clear()
                self._gonder(200, {"tamam": True})
            else:
                self.send_error(404)
        except Exception as e:
            self._gonder(500, {"hata": str(e)})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    if not J.API_KEY:
        raise SystemExit("API anahtarı bulunamadı. Anahtarını bu klasörde nvidia-anahtar.txt dosyasına kaydet.")
    V.kur()
    adres = f"http://127.0.0.1:{PORT}"
    try:
        sunucu = ThreadingHTTPServer(("127.0.0.1", PORT), Isleyici)
    except OSError:
        raise SystemExit("HATA: Program zaten başka bir pencerede çalışıyor (port 8000 dolu). Eski programı kapat "
                         "(Ctrl + C veya Görev Yöneticisi'nden Python'u sonlandır), sonra tekrar çalıştır.")
    J.log(f"ERP Asistanı çalışıyor: {adres}")
    J.log("Kapatmak için bu pencerede Ctrl + C")
    threading.Timer(1, lambda: webbrowser.open(adres)).start()
    try:
        sunucu.serve_forever()
    except KeyboardInterrupt:
        J.log("Kapatıldı.")
