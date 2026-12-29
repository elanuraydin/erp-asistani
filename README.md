# ERP Asistanı – Çoklu Ajan (Multi-Agent) Sistemi

Bir üretim/dağıtım şirketinin satış, satın alma, stok ve muhasebe süreçlerini yöneten yapay zekâ **ajan ekibi**.
Kullanıcı doğal dille iş verir ("Yılmaz Makine 50 rulman istiyor"). Koordinatör işi doğru ajana yönlendirir,
ajanlar araçlarını kullanarak veritabanında gerçek işlem yapar ve gerektiğinde işi birbirine devreder.

## Ajan ekibi

| Ajan | Görevi | Araçları |
|---|---|---|
| 🧭 Koordinatör | Soruyu doğru ajana yönlendirir (kural tabanlı, anında) | – |
| 🛒 Satış Ajanı | Müşteri siparişleri, sevkiyat | `satis_siparisi_olustur`, `siparis_listesi`, `bekleyen_satislari_sevk_et`, `stok_durumu` |
| 📦 Tedarik Ajanı | Stok takibi, tükenme tahmini ve senaryolar, tedarikçi seçimi, satın alma, mal kabul | `stok_durumu`, `stok_tahmini`, `tedarikci_karsilastir`, `satin_alma_olustur`, `tedarikci_epostasi`, `mal_kabul`, `bekleyen_onaylar` |
| 🧾 Muhasebe Ajanı | Fatura kontrolü (üç yönlü eşleştirme), raporlar | `fatura_kontrol`, `rapor`, `bekleyen_onaylar` |

Her ajanın bir de `devret` aracı vardır. Örneğin Satış Ajanı stoğun yetmediğini görünce işi Tedarik Ajanı'na devreder.

## Öne çıkan özellikler

- **Ajanlar arası iş devri:** Müşteri siparişi → stok yetersiz → Tedarik Ajanı satın alma yapar → mal gelince sipariş otomatik sevk edilir.
- **Akıllı tedarikçi seçimi:** Stok tedarikçi getirene kadar bitecekse zamanında yetişen en uygun tedarikçi, acil değilse güvenilir olanlar içinde en ucuzu seçilir ve nedeni açıklanır.
- **İnsan onayı:** Onay limitinin (5.000 TL) üzerindeki satın almalar yöneticinin onayını bekler; ajanlar kendi siparişlerini onaylayamaz.
- **Üç yönlü fatura eşleştirme:** Fatura, sipariş ve depoya gelen miktarla karşılaştırılır; fazla faturalanan tutar bulunur.
- **"Ya şöyle olursa?" senaryoları:** "Satışlar %30 artarsa ne olur?" – hem ajana sorulabilir hem panelde kaydırıcıyla görülür.
- **Sabah brifingi:** Sayfa açılınca ekip günün özetini verir (kodla hesaplanır, beklemesiz).
- **İşlem geçmişi (denetim kaydı):** Her değişiklik, kimin yaptığıyla (ajan / kullanıcı) birlikte kaydedilir.
- **Excel:** Ürün listesi Excel'den (.xlsx/.csv) yüklenebilir; tüm veriler çok sayfalı Excel dosyası olarak indirilebilir.
- **Panel:** Özet kartlar, stok yeterlilik grafiği, günlük ciro ve tedarikçi harcama grafikleri, sekmeli tablolar.

## Mimari

```
Kullanıcı (tarayıcı)
   │  soru
   ▼
Koordinatör ──► Satış / Tedarik / Muhasebe Ajanı ──► LLM (NVIDIA API, araç seçimi)
                         │   ▲                              │
                         │   └──── araç sonucu ◄────────────┘
                         ▼
                  Araçlar (Python) ──► SQLite veritabanı
```

- **Model:** NVIDIA API Catalog üzerinden cloud LLM (varsayılan Nemotron 3.5 Super). Model cevap vermezse program
  NVIDIA'daki güncel modeller arasından araç kullanabilen birini otomatik bulur.
- **Hesaplamalar kodda:** Sipariş miktarı, tedarikçi seçimi ve fatura farkı modele bırakılmaz, araçlar hesaplar.
  Model yalnızca hangi aracın ne zaman kullanılacağına karar verir. Bu, sonuçları tutarlı ve güvenilir yapar.
- **Ek paket yok:** Sadece Python standart kütüphanesi (Excel okuma/yazma dahil). Python 3.9 veya üzeri gerekir.

## Dosyalar

| Dosya | İçerik |
|---|---|
| `web_arayuz.py` | Web sunucusu – **programı bu dosyayla başlat** |
| `ajanlar.py` | Koordinatör, ajanlar, model bağlantısı, sabah brifingi |
| `araclar.py` | Ajanların araçları (iş mantığı) |
| `veritabani.py` | Veritabanı şeması ve örnek veri (8 ürün, 5 tedarikçi, 4 müşteri, 60 günlük geçmiş) |
| `excel.py` | Excel içe/dışa aktarma |
| `arayuz.html` | Arayüz (sohbet, sekmeler, grafikler) |
| `ornek_urunler.xlsx` | Excel'den yükleme özelliğini denemek için örnek dosya |

## Çalıştırma

0. Python 3.9 veya üzeri kurulu olmalı (`python --version` ile kontrol edilebilir).
1. https://build.nvidia.com adresinden ücretsiz API anahtarı (`nvapi-...`) al.
2. Anahtarı bu klasörde `nvidia-anahtar.txt` adlı bir dosyaya yapıştır.
3. Çalıştır:
   ```
   python web_arayuz.py
   ```
4. Tarayıcı kendiliğinden açılır (açılmazsa: http://127.0.0.1:8000). Kapatmak için terminalde `Ctrl + C`.

Not: İlk soruda program çalışan modeli seçtiği için cevap 1-2 dakika sürebilir; sonraki sorular daha hızlıdır.
Model ilerleme durumu terminalde `[model] ...` satırlarıyla görünür.

## Örnek demo akışı

1. **"Yılmaz Makine 50 rulman istiyor"** → Satış Ajanı siparişi kaydeder, stok yetmez (15 adet) → işi Tedarik Ajanı'na
   devreder → Tedarik Ajanı 95 rulmanı 3 günde getiren Hızlı Tedarik'ten sipariş eder (en ucuz tedarikçi 14 gün sürdüğü için).
2. **"Acil ürünler için sipariş oluştur"** → Redüktör siparişi 13.000 TL olduğu için onaya düşer → panelde **Onayla**.
3. **"Tedarikçilere sipariş e-postası hazırla"** → tedarikçi başına e-posta taslağı.
4. **"Bütün siparişler depoya geldi"** → stoklar güncellenir, Yılmaz Makine'nin bekleyen siparişi otomatik sevk edilir.
5. **"Faturaları kontrol et"** → Muhasebe Ajanı uyuşmazlıkları bulur (ör. 10 bidon faturalanmış ama 8 bidon gelmiş: 1.240 TL fazla).
6. **"Satışlar %30 artarsa ne olur?"** ve **"Bu ay ne kadar harcadık?"**

"Demoyu sıfırla" düğmesi her şeyi başlangıç verisine döndürür.