"""
Ajan ekibi
----------
  Koordinatör     : soruyu doğru ajana yönlendirir (kural tabanlı, model kullanmaz -> anında)
  Satış Ajanı     : müşteri siparişleri, sevkiyat
  Tedarik Ajanı   : stok, tahmin ve senaryolar, tedarikçi seçimi, satın alma, mal kabul
  Muhasebe Ajanı  : fatura kontrolü, raporlar

Ajanlar gerektiğinde 'devret' aracıyla işi birbirine devreder.
Model: NVIDIA'nın ücretsiz cloud API'si (OpenAI uyumlu). Ek paket gerekmez.
"""

import json
import os
import re
import urllib.error
import urllib.request

import araclar as A
from veritabani import baglan


def log(*a):
    """Terminale yazar; pencere kapalıysa hatayı yok sayar."""
    try:
        print(*a, flush=True)
    except (OSError, ValueError):
        pass


# ======================================================================
#                          MODEL BAĞLANTISI
# ======================================================================
API_URL = os.getenv("LLM_API_URL", "https://integrate.api.nvidia.com/v1/chat/completions")
ZAMAN_ASIMI = 60


def _anahtar_bul():
    if os.getenv("LLM_API_KEY"):
        return os.getenv("LLM_API_KEY").strip()
    klasor = os.path.dirname(os.path.abspath(__file__))
    for ad in ("nvidia-anahtar.txt", "nvidia-anahtar.txt.txt"):
        yol = os.path.join(klasor, ad)
        if os.path.exists(yol):
            with open(yol, encoding="utf-8-sig") as f:
                for satir in f:
                    if "nvapi-" in satir:
                        return satir[satir.index("nvapi-"):].split()[0]
    return ""


API_KEY = _anahtar_bul()
ADAY_MODELLER = [m for m in [os.getenv("LLM_MODEL"),
                             "nvidia/nemotron-3.5-super-vl-120b-a12b",
                             "nvidia/nemotron-3.5-bolt-e4b"] if m]
TERCIH_EDILEN = ["nemotron-3.5-super", "nemotron-3.5-bolt", "nemotron-3-super", "nemotron-3-nano",
                 "deepseek-v4", "deepseek-v3", "glm-5", "glm-4.7", "qwen", "kimi", "llama"]
ATLANACAK = ["embed", "rerank", "parse", "guard", "safety", "retriev", "reward", "asr", "tts",
             "transcribe", "clip", "ocr", "omni", "vision", "coder", "base", "tabular"]
MODEL = None


def _istek(model, mesajlar, araclar):
    govde = {"model": model, "messages": mesajlar, "temperature": 0.2, "max_tokens": 4000}
    if araclar:
        govde["tools"] = araclar
        govde["tool_choice"] = "auto"
    req = urllib.request.Request(API_URL, data=json.dumps(govde).encode(), headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {API_KEY}"})
    with urllib.request.urlopen(req, timeout=ZAMAN_ASIMI) as r:
        return json.loads(r.read())["choices"][0]["message"]


def guncel_modeller():
    url = API_URL.rsplit("/chat/completions", 1)[0] + "/models"
    try:
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {API_KEY}"})
        with urllib.request.urlopen(req, timeout=20) as r:
            idler = [m.get("id", "") for m in json.loads(r.read()).get("data", [])]
    except Exception as e:
        log(f"  [model] güncel model listesi alınamadı: {e}")
        return []
    sonuc = []
    for anahtar in TERCIH_EDILEN:
        for mid in idler:
            k = mid.lower()
            if anahtar in k and not any(a in k for a in ATLANACAK) and mid not in sonuc:
                sonuc.append(mid)
    return sonuc[:8]


def llm_cagir(mesajlar, araclar):
    """Çalışan bir model bulana kadar dener; bulduğu modeli hatırlar."""
    global MODEL
    if MODEL:
        try:
            return _istek(MODEL, mesajlar, araclar)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            log(f"  [model] {MODEL} cevap vermedi ({e}), başka model deneniyor")
            MODEL = None
    son_hata, denenen = "", set()

    def adaylar():
        yield from ADAY_MODELLER
        log("  [model] listedeki modeller olmadı, NVIDIA'daki güncel modellere bakılıyor...")
        yield from guncel_modeller()

    for aday in adaylar():
        if aday in denenen:
            continue
        denenen.add(aday)
        log(f"  [model] {aday} deneniyor...")
        try:
            cevap = _istek(aday, mesajlar, araclar)
            MODEL = aday
            log(f"  [model] {aday} kullanılıyor")
            return cevap
        except urllib.error.HTTPError as e:
            detay = e.read().decode(errors="ignore")[:200]
            son_hata = f"{e.code} {detay}"
            log(f"  [model] {aday} çalışmadı ({e.code}): {detay}")
            if e.code in (401, 403):
                raise RuntimeError("API anahtarı geçersiz veya süresi dolmuş. build.nvidia.com'dan yeni anahtar al.")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            son_hata = str(e)
            log(f"  [model] {aday} cevap vermedi: {e}")
    raise RuntimeError("Hiçbir model cevap vermedi. İnternet bağlantını kontrol et, birkaç dakika sonra "
                       f"tekrar dene. (Son hata: {son_hata[:150]})")


# ======================================================================
#                             ARAÇ ŞEMALARI
# ======================================================================
def _sema(ad, aciklama, ozellikler=None, zorunlu=None):
    p = {"type": "object", "properties": ozellikler or {}}
    if zorunlu:
        p["required"] = zorunlu
    return {"type": "function", "function": {"name": ad, "description": aciklama, "parameters": p}}


URUN = {"type": "string", "description": "Ürün adı, kodu veya ID'si (ör. 'Rulman 6204', 'RLM-6204', '3')"}
SEMALAR = {
    "stok_durumu": _sema("stok_durumu", "Ürünlerin stok, günlük satış, kaç gün yeteceği ve durumunu getirir. "
                         "urun verilirse sadece o ürün.", {"urun": URUN}),
    "stok_tahmini": _sema("stok_tahmini", "Satış hızına göre stokların ne zaman biteceğini tahmin eder ve acil "
                          "ürünleri listeler. 'Satışlar %30 artarsa' gibi senaryolar için artis_yuzde ver.",
                          {"artis_yuzde": {"type": "number", "description": "Satış artışı yüzdesi, ör. 30"}}),
    "tedarikci_karsilastir": _sema("tedarikci_karsilastir", "Bir ürünün tedarikçilerini fiyat, teslim süresi ve "
                                   "güvenilirliğe göre karşılaştırır, duruma göre en uygununu önerir.",
                                   {"urun": URUN}, ["urun"]),
    "satin_alma_olustur": _sema("satin_alma_olustur", "Tedarikçiye satın alma siparişi verir. Miktar ve tedarikçi "
                                "verilmezse sistemin önerdiği kullanılır (önerilir). Onay limitini aşan siparişler "
                                "yönetici onayına düşer.",
                                {"urun": URUN, "miktar": {"type": "integer", "description": "Boş bırakılabilir"},
                                 "tedarikci": {"type": "string", "description": "Boş bırakılabilir"}}, ["urun"]),
    "tedarikci_epostasi": _sema("tedarikci_epostasi", "Onaylı satın almalar için tedarikçi başına sipariş e-postası "
                                "taslağı hazırlar (göndermez)."),
    "mal_kabul": _sema("mal_kabul", "Depoya gelen malı teslim alır, stoğa ekler. Parametresiz çağrılırsa bekleyen "
                       "tüm siparişler tam teslim alınır. Kısmi teslim için urun ve gelen_miktar ver.",
                       {"satin_alma_no": {"type": "integer"}, "urun": URUN,
                        "gelen_miktar": {"type": "integer", "description": "Kısmi teslimde gelen miktar"}}),
    "bekleyen_onaylar": _sema("bekleyen_onaylar", "Yönetici onayı bekleyen satın almaları listeler."),
    "satis_siparisi_olustur": _sema("satis_siparisi_olustur", "Müşteri siparişi oluşturur. Stok yetiyorsa sevk eder, "
                                    "yetmiyorsa 'Stok bekliyor' yapar ve eksikleri döndürür.",
                                    {"musteri": {"type": "string", "description": "Müşteri adı"},
                                     "kalemler": {"type": "array", "items": {"type": "object", "properties": {
                                         "urun": URUN, "miktar": {"type": "integer"}}, "required": ["urun", "miktar"]}}},
                                    ["musteri", "kalemler"]),
    "siparis_listesi": _sema("siparis_listesi", "Son satış siparişlerini listeler (müşteriye göre filtrelenebilir).",
                             {"musteri": {"type": "string"}, "adet": {"type": "integer"}}),
    "bekleyen_satislari_sevk_et": _sema("bekleyen_satislari_sevk_et", "Stok bekleyen satış siparişlerinden stoğu "
                                        "artık yetenleri sevk eder."),
    "fatura_kontrol": _sema("fatura_kontrol", "Kontrol bekleyen tedarikçi faturalarını sipariş ve teslimatla "
                            "karşılaştırır (üç yönlü eşleştirme), fark varsa uyuşmazlık olarak işaretler."),
    "rapor": _sema("rapor", "Rapor üretir. tur: 'ozet' (genel durum), 'satis' (ciro, en çok satanlar, müşteriler), "
                   "'satin_alma' (tedarikçiye göre harcama), 'stok_degeri'.",
                   {"tur": {"type": "string", "enum": ["ozet", "satis", "satin_alma", "stok_degeri"]},
                    "gun": {"type": "integer", "description": "Kaç günlük dönem, varsayılan 30"}}),
}
FONKSIYONLAR = {
    "stok_durumu": A.stok_durumu, "stok_tahmini": A.stok_tahmini,
    "tedarikci_karsilastir": A.tedarikci_karsilastir, "satin_alma_olustur": A.satin_alma_olustur,
    "tedarikci_epostasi": A.tedarikci_epostasi, "mal_kabul": A.mal_kabul,
    "bekleyen_onaylar": A.bekleyen_onaylar, "satis_siparisi_olustur": A.satis_siparisi_olustur,
    "siparis_listesi": A.siparis_listesi, "bekleyen_satislari_sevk_et": A.bekleyen_satislari_sevk_et,
    "fatura_kontrol": A.fatura_kontrol, "rapor": A.rapor,
}

# ======================================================================
#                               AJANLAR
# ======================================================================
ORTAK_KURALLAR = (
    "Türkçe, kısa ve net cevap ver. Bilgiyi uydurma, her zaman araçları kullan. "
    "Hesaplamaları (miktar, tedarikçi seçimi, fatura farkı) araçlar yapar; onların sonucunu aynen kullan. "
    "Cevabında ne yaptığını ve önemli sayıları söyle. Bir işlemin durumunu (ör. 'Onay bekliyor', 'Bekliyor', "
    "'Sevk edildi') yalnızca aracın döndürdüğü sonuçta yazdığı gibi aktar; araç sonucunda olmayan bir durumu ya da "
    "önceki konuşmalardaki bir durumu bu işleme yakıştırma. Markdown tablo, LaTeX veya $ işareti kullanma; "
    "düz metin ve basit madde işaretleri kullan. Para ve miktarları Türkçe biçimde yaz (ör. 44.222 TL, "
    "1.240,50 TL). Cevabına ajan adıyla ya da köşeli parantezli etiketle başlama. Kendi alanın dışındaki bir "
    "iş gerekirse devret aracıyla ilgili ajana devret ve devretmeden önce kendi kısmını bitir. Devret aracını "
    "çağırmadıysan 'devrediyorum' deme; bunun yerine o işi hangi ajanın yapabileceğini öner."
)

AJANLAR = {
    "satis": {
        "ad": "Satış Ajanı", "simge": "🛒",
        "gorev": "Müşteri siparişlerini işler ve sevkiyatı yönetir.",
        "araclar": ["satis_siparisi_olustur", "siparis_listesi", "bekleyen_satislari_sevk_et", "stok_durumu"],
        "talimat": (
            "Sen bir ERP sisteminin Satış Ajanı'sın. Müşteri siparişlerini satis_siparisi_olustur ile kaydedersin. "
            "Stok yetmezse sipariş 'Stok bekliyor' olur; bu durumda müşteriye bilgi ver ve eksik ürünlerin tedariki "
            "için Tedarik Ajanı'na devret (görevde ürünleri ve eksik miktarları yaz). Sevkiyat sonrası ürünler "
            "minimum stoğun altına düştüyse bunu da Tedarik Ajanı'na devret."),
    },
    "tedarik": {
        "ad": "Tedarik Ajanı", "simge": "📦",
        "gorev": "Stok, tahmin ve senaryolar, tedarikçi seçimi, satın alma ve mal kabul.",
        "araclar": ["stok_durumu", "stok_tahmini", "tedarikci_karsilastir", "satin_alma_olustur",
                    "tedarikci_epostasi", "mal_kabul", "bekleyen_onaylar"],
        "talimat": (
            "Sen bir ERP sisteminin Tedarik Ajanı'sın. Stokları izler, ne zaman biteceklerini tahmin eder, "
            "tedarikçileri karşılaştırır ve satın alma siparişi verirsin. Sipariş verirken miktar ve tedarikçiyi "
            "boş bırak; sistem aciliyete göre en uygun tedarikçiyi ve miktarı seçer, sen seçimin nedenini açıkla. "
            "Kullanıcı sipariş istemediyse önce öneri sun. Bir satın alma 'Onay bekliyor' olursa onu kendin "
            "onaylayamazsın; yöneticinin Satın alma sekmesinden onaylaması gerektiğini söyle. Mal kabulden sonra "
            "yeni faturalar gelir; kullanıcı istemedikçe devretme, sadece 'Faturaları kontrol et' diyerek Muhasebe "
            "Ajanı'na kontrol ettirebileceğini söyle."),
    },
    "muhasebe": {
        "ad": "Muhasebe Ajanı", "simge": "🧾",
        "gorev": "Fatura kontrolü (üç yönlü eşleştirme) ve raporlar.",
        "araclar": ["fatura_kontrol", "rapor", "bekleyen_onaylar"],
        "talimat": (
            "Sen bir ERP sisteminin Muhasebe Ajanı'sın. Tedarikçi faturalarını fatura_kontrol ile sipariş ve "
            "teslimat kayıtlarıyla karşılaştırırsın. Uyuşmazlık varsa farkı TL olarak belirt ve tedarikçiden "
            "düzeltilmiş fatura istenmesini öner. Harcama, ciro ve stok değeri sorularını rapor aracıyla cevaplarsın."),
    },
}

DEVRET_SEMA = _sema("devret", "İşin bir kısmı başka bir ajanın alanındaysa işi o ajana devreder.",
                    {"ajan": {"type": "string", "enum": ["satis", "tedarik", "muhasebe"],
                              "description": "satis = Satış Ajanı, tedarik = Tedarik Ajanı, muhasebe = Muhasebe Ajanı"},
                     "gorev": {"type": "string", "description": "Devredilen ajanın yapması gereken iş, gerekli "
                                                                "bilgilerle (ürün, miktar, sipariş no)"}},
                    ["ajan", "gorev"])


def ajan_araclari(anahtar):
    return [SEMALAR[a] for a in AJANLAR[anahtar]["araclar"]] + [DEVRET_SEMA]


# ======================================================================
#                   KOORDİNATÖR (kural tabanlı yönlendirme)
# ======================================================================
ANAHTAR_KELIMELER = {
    "muhasebe": ["fatura", "harca", "maliyet", "rapor", "ciro", "kâr", "kar ", "kazanç", "ödeme", "bütçe",
                 "muhasebe", "uyuşmazlık", "gelir", "gider", "stok değeri"],
    "satis": ["müşteri", "satış sipariş", "sevk", "istiyor", "talep", "sipariş verdi", "sipariş geldi",
              "satış ajan", "siparişleri listele", "son siparişler", "teslim et", "gönder"],
    "tedarik": ["stok", "tedarik", "satın al", "sipariş oluştur", "sipariş ver", "mal kabul", "depoya", "geldi",
                "acil", "kaç gün", "biter", "senaryo", "artarsa", "azalırsa", "e-posta", "eposta", "onay",
                "kritik", "azalmış", "rulman", "vida", "kayış"],
}


def koordinator(soru):
    """Soruyu en uygun ajana yönlendirir. Model kullanmaz, anında karar verir."""
    s = A.tr_kucuk(soru)
    puan = {k: sum(2 if len(kelime) > 6 else 1 for kelime in liste if kelime in s)
            for k, liste in ANAHTAR_KELIMELER.items()}
    con = baglan()
    musteriler = [A.tr_kucuk(r[0]) for r in con.execute("SELECT ad FROM musteriler")]
    con.close()
    if any(m.split()[0] in s for m in musteriler):
        puan["satis"] += 3
    if "geldi" in s and ("depo" in s or "teslim" in s or "mal" in s):
        puan["tedarik"] += 3
    secilen = max(puan, key=lambda k: (puan[k], k == "tedarik"))
    if puan[secilen] == 0:
        secilen = "tedarik"
    neden = {k: v for k, v in puan.items() if v}
    return secilen, neden


# ======================================================================
#                        AJAN ÇALIŞTIRMA DÖNGÜSÜ
# ======================================================================
def _yazidan_arac_cikar(metin, gecerli):
    """Bazı modeller aracı çağırmak yerine 'kritik_stoklar()' diye yazar; bunu gerçek çağrıya çevirir."""
    if not metin:
        return []
    desen = r"(" + "|".join(map(re.escape, gecerli)) + r")\s*\(([^)]*)\)"
    bulunan = re.findall(desen, metin)
    kalan = re.sub(desen, "", metin)
    kalan = re.sub(r"<[^>]*>", "", kalan)
    kalan = re.sub(r"json|python|tool_?calls?|functions?", "", kalan, flags=re.I)
    kalan = re.sub(r"[^A-Za-zÇĞİÖŞÜçğıöşü]", "", kalan)
    if not bulunan or len(kalan) > 3:
        return []
    cagrilar = []
    for i, (ad, arg_metni) in enumerate(bulunan):
        arg_metni = arg_metni.strip()
        if arg_metni.startswith("{"):
            try:
                arg = json.loads(arg_metni)
            except json.JSONDecodeError:
                arg = {}
        else:
            arg = {}
            for parca in filter(None, (p.strip() for p in arg_metni.split(","))):
                k, _, v = parca.partition("=")
                v = v.strip().strip("'\"")
                arg[k.strip()] = int(v) if v.lstrip("-").isdigit() else v
        cagrilar.append({"id": f"metin_{i}", "type": "function",
                         "function": {"name": ad, "arguments": json.dumps(arg, ensure_ascii=False)}})
    return cagrilar


def _temizle(metin):
    """Model cevabından düşünce bloklarını ve baştaki '[Ajan adı]' etiketlerini temizler."""
    metin = re.sub(r"<think>.*?</think>", "", metin or "", flags=re.S).strip()
    metin = re.sub(r"^\s*(\[(Satış|Tedarik|Muhasebe) Ajanı\]|(Satış|Tedarik|Muhasebe) Ajanı\s*(:|\n))\s*", "", metin)
    return metin.strip()


def ajani_calistir(anahtar, gorev, sohbet, adimlar, max_adim=6):
    """Bir ajanı çalıştırır. Döner: (cevap metni, devir) - devir = (hedef ajan, görev) veya None."""
    ajan = AJANLAR[anahtar]
    araclar = ajan_araclari(anahtar)
    gecerli = set(ajan["araclar"]) | {"devret"}
    mesajlar = [{"role": "system", "content": ajan["talimat"] + " " + ORTAK_KURALLAR}] + sohbet[-8:] + \
               [{"role": "user", "content": gorev}]
    for _ in range(max_adim):
        cevap = llm_cagir(mesajlar, araclar)
        cagrilar = cevap.get("tool_calls") or _yazidan_arac_cikar(cevap.get("content"), gecerli)
        if not cagrilar:
            return _temizle(cevap.get("content")), None
        mesajlar.append({"role": "assistant", "content": cevap.get("content") if cevap.get("tool_calls") else None,
                         "tool_calls": cagrilar})
        devir = None
        for c in cagrilar:
            ad = c["function"]["name"]
            try:
                arg = json.loads(c["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                arg = {}
            if ad == "devret":
                hedef = arg.get("ajan") if arg.get("ajan") in AJANLAR else None
                if hedef and hedef != anahtar:
                    devir = (hedef, arg.get("gorev") or gorev)
                    sonuc = {"durum": f"Görev {AJANLAR[hedef]['ad']}'na devredildi"}
                else:
                    sonuc = {"hata": "Geçersiz ajan"}
            elif ad in gecerli:
                log(f"  [{ajan['ad']}] {ad}({arg})")
                adimlar.append({"tip": "arac", "ajan": anahtar, "arac": ad, "arg": arg})
                try:
                    sonuc = FONKSIYONLAR[ad](**arg)
                except TypeError as e:
                    sonuc = {"hata": f"Hatalı parametre: {e}"}
                except Exception as e:
                    sonuc = {"hata": str(e)}
            else:
                sonuc = {"hata": f"{ajan['ad']} '{ad}' aracını kullanamaz"}
            mesajlar.append({"role": "tool", "tool_call_id": c["id"],
                             "content": json.dumps(sonuc, ensure_ascii=False, default=str)})
        if devir:
            # ekstra model çağrısı yapmadan devret (hız için); modelin yazdığı not varsa onu kullan
            ozet = _temizle(cevap.get("content")) if cevap.get("tool_calls") else ""
            if not ozet:
                ozet = f"Kendi kısmımı tamamladım, devamı için işi {AJANLAR[devir[0]]['ad']}'na devrediyorum."
            return ozet, devir
    return "İşlem adım sınırına ulaştı.", None


class Ekip:
    """Koordinatör + ajanlar. Sohbet geçmişini tutar."""

    def __init__(self):
        self.sohbet = []          # sadece kullanıcı soruları ve ajanların son cevapları

    def sor(self, soru, max_devir=2):
        adimlar = []
        anahtar, neden = koordinator(soru)
        adimlar.append({"tip": "yonlendirme", "ajan": anahtar, "neden": neden})
        log(f"  [Koordinatör] -> {AJANLAR[anahtar]['ad']} {neden}")
        gorev = soru
        cevaplar = []
        for _ in range(max_devir + 1):
            metin, devir = ajani_calistir(anahtar, gorev, self.sohbet, adimlar)
            if metin:
                cevaplar.append({"ajan": anahtar, "metin": metin})
                adimlar.append({"tip": "cevap", "ajan": anahtar, "metin": metin})
            if not devir:
                break
            hedef, gorev = devir
            log(f"  [{AJANLAR[anahtar]['ad']}] işi {AJANLAR[hedef]['ad']}'na devretti: {gorev}")
            adimlar.append({"tip": "devir", "kimden": anahtar, "kime": hedef, "gorev": gorev})
            gorev = f"{AJANLAR[anahtar]['ad']} sana şu görevi devretti: {gorev}"
            anahtar = hedef
        self.sohbet.append({"role": "user", "content": soru})
        self.sohbet.append({"role": "assistant", "content": "\n\n".join(c["metin"] for c in cevaplar)})
        self.sohbet = self.sohbet[-12:]
        return {"adimlar": adimlar, "cevaplar": cevaplar}


# ======================================================================
#                 SABAH BRİFİNGİ (kodla hesaplanır, beklemesiz)
# ======================================================================
def brifing():
    oz = A.ozet()
    tahmin = A.stok_tahmini()
    satirlar = []
    if tahmin["acil_urunler"]:
        acil = [u for u in tahmin["urunler"] if u["durum"].startswith("Acil") and "yolda" not in u["durum"]]
        satirlar.append({"ajan": "tedarik", "metin": f"{len(acil)} ürün acil: " + ", ".join(
            f"{u['ad']} ({u['kac_gun_yeter']} gün yeter)" for u in acil) + "."})
    else:
        satirlar.append({"ajan": "tedarik", "metin": "Acil durumda ürün yok."})
    if tahmin["siparisi_yolda_olanlar"]:
        satirlar.append({"ajan": "tedarik", "metin": "Siparişi yolda olanlar: " + ", ".join(tahmin["siparisi_yolda_olanlar"]) + "."})
    if oz["onay_bekleyen_satin_alma"]:
        satirlar.append({"ajan": "tedarik", "metin": f"{oz['onay_bekleyen_satin_alma']} satın alma onayınızı bekliyor."})
    if oz["kontrol_bekleyen_fatura"]:
        satirlar.append({"ajan": "muhasebe", "metin": f"{oz['kontrol_bekleyen_fatura']} tedarikçi faturası kontrol bekliyor."})
    if oz["uyusmazlikli_fatura"]:
        satirlar.append({"ajan": "muhasebe", "metin": f"{oz['uyusmazlikli_fatura']} faturada uyuşmazlık var."})
    if oz["stok_bekleyen_satis"]:
        satirlar.append({"ajan": "satis", "metin": f"{oz['stok_bekleyen_satis']} müşteri siparişi stok bekliyor."})
    con = baglan()
    dun = con.execute("SELECT COUNT(*), COALESCE(SUM(k.miktar*k.birim_fiyat),0) FROM satis_siparisleri s "
                      "JOIN satis_kalemleri k ON k.siparis_id=s.id WHERE s.durum='Sevk edildi' "
                      "AND date(s.tarih) = date('now','localtime','-1 day')").fetchone()
    con.close()
    satirlar.append({"ajan": "satis", "metin": f"Dün sevk edilen satışların tutarı {dun[1]:,.0f} TL."
                     .replace(",", ".")})
    return {"baslik": "Günaydın! Ekibin bugünkü özeti", "satirlar": satirlar}


# ======================================================================
#                      TERMİNALDEN KULLANIM (isteğe bağlı)
# ======================================================================
if __name__ == "__main__":
    import veritabani
    veritabani.kur()
    if not API_KEY:
        raise SystemExit("API anahtarı bulunamadı. Anahtarı bu klasörde nvidia-anahtar.txt dosyasına kaydet.")
    ekip = Ekip()
    b = brifing()
    print(b["baslik"])
    for s in b["satirlar"]:
        print(f"  {AJANLAR[s['ajan']]['simge']} {s['metin']}")
    while True:
        soru = input("\nSen: ").strip()
        if soru.lower() in ("q", "çık", "exit"):
            break
        try:
            for c in ekip.sor(soru)["cevaplar"]:
                print(f"{AJANLAR[c['ajan']]['simge']} {AJANLAR[c['ajan']]['ad']}: {c['metin']}")
        except Exception as e:
            print("Hata:", e)
