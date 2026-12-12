#!/usr/bin/env python3
"""
AYARLAR - sistemin bütün ayarları tek yerde. Bir şeyi değiştirmek için SADECE bu dosyayı düzenle.
"""
import os

KLASOR = os.path.dirname(os.path.abspath(__file__))

# ------------------------- KAMERA (Logitech C920 + Raspberry Pi 4) -------------------------
KAYNAK = 0                 # 0 = webcam. Video ile denemek için: KAYNAK = "/home/pinar/kayit3v.mp4"
KAMERA_GENISLIK, KAMERA_YUKSEKLIK = 1280, 720   # MJPG 1280x720 @30: C920'nin 30 kare/s verdiği en yüksek
KAMERA_FPS = 30            # çözünürlük. Daha düşük çözünürlük hassasiyeti düşürür (hata kaçar).
ODAK = 150                 # focus_absolute (0-250)
POZLAMA = 100              # exposure_time_absolute (100 = 10 ms; C920 en az ~15.6 ms uyguluyor)
ODAK_ADIM, POZLAMA_ADIM = 10, 10
KENAR_ORAN = 0.15          # görüntünün iki ucundaki %15 kullanılmaz (lens kenarı / makaralar)

# ------------------------- ÖLÇÜM (SÜRÜM 8 ile aynı) -------------------------
ALT_SINIR_MM, UST_SINIR_MM = 6.40, 6.60   # GOOD aralığı
NOMINAL_MM = 6.50          # şeridin ortalama genişliği bu kabul edilir (ölçek)
KAYIS_BOY_MM = 459         # kayış "HTD 459-3M" -> hız m/s olarak gösterilir
HATA_ESIK_MM = 0.60        # ÖNDEN ışıkta: genişlik normalden bu kadar sapınca çentik/çapak
                           # (kayış üzerindeki yazı sahte çentik yapmasın diye yüksek)
HATA_ESIK_MM_ARKA = 0.40   # ARKA ışıkta (kayış siyah silüet, yazı görünmez): daha hassas
ISIK_DUZENI = "otomatik"   # "otomatik": kalibrasyonda kayışın içine bakıp anlar | "arka" | "on"
ARKA_ISIK_DOKU_SINIR = 0.022   # kayış içi doku bundan azsa arka ışık sayılır (videolarda: arka 0.012, önden 0.03-0.09)
MIN_HATA_UZUNLUK_PX = 6
MIN_KONTRAST = 25
KENAR_ARAMA_PX = 30
SERIT_GEN_PX = 31
KENAR_TOLERANS_PX = 10
KENAR_ESIK_ORAN = 0.65
CENTIK_MAKS_IC_ORAN = 1.1  # çentiğin içi zeminden bu kadar parlaksa yazı/yansımadır, hata değil
CENTIK_IC_ORAN = None
KENAR_IC_PX = 10
MAKARA_PAYI_ORAN = 0.05
SABIT_ARTEFAKT_ORAN = 0.30
FAZ_TOLERANS_ORAN = 0.03   # aynı hata sonraki turda tur süresinin %3'ü kadar sapmayla gelir
FAZ_TOLERANS_MIN_S = 0.06
BIRLESTIRME_MM = 1.0
ONAY_TUR = 2               # bir hata iki ayrı turda görülünce sayılır (tek seferlik gürültü sayılmaz)
KANAL = 2
TERS = False

# ------------------------- KALİBRASYON (açılışta öğrenme YOK) -------------------------
KALIBRASYON_DOSYASI = os.path.join(KLASOR, "kalibrasyon.pkl")
KALIBRASYON_SURE_S = 12    # 'k' ile kalibrasyon: kayış dönerken ~12 s (en az 3 tur görmeli)
# Açılışta kayıtlı kalibrasyon her karede doğrulanır; görüntü uyuşmazsa SAYIM YAPILMAZ:
DOGRULA_KENAR_ORAN = 0.80  # satırların en az %80'inde iki kenar bulunmalı
DOGRULA_GENISLIK_ORAN = 0.04   # ortalama genişlik kayıtlıdan en fazla %4 farklı olabilir
DOGRULA_KONTRAST = (0.6, 1.7)  # kayış/zemin kontrastı kayıtlının bu katları arasında olmalı
DOGRULA_KARE = 10          # bu kadar kare üst üste uyuşmazsa "GEÇERSİZ" denir

# ------------------------- HIZ -------------------------
HIZ_KONTROL_KARE = 10      # her 10 karede bir hız ölçülür
HIZ_DEGISIM_ORAN = 0.15    # hız bu orandan fazla değişirse sayım duraklar (fren)
HIZ_ONAY_KONTROL = 4       # bu kadar ölçüm üst üste aynı yeni hızı gösterirse yeni hıza geçilir

# ------------------------- GOOD / NOT GOOD -------------------------
NOT_GOOD_TUT_S = 0.20      # hata ölçüm çizgisinden geçince NOT GOOD en az bu süre yanık kalır (gözle görülsün)
GOOD_ONAY_S = 0.05         # GOOD a dönmek için bu süre boyunca çizgide kusur görülmemeli

# ------------------------- ARAYÜZ VE KAYIT -------------------------
TUR_INCELTME_SN = 2.0      # tur süresi kesinleşince kaç saniyede bir görüntüden yeniden doğrulansın
ARAYUZ_FPS = 12            # ekran saniyede en fazla bu kadar yenilenir (işlemden bağımsız)
KAMERA_ZAMAN_ASIMI_S = 1.5 # bu kadar süre yeni kare gelmezse "KAMERA YOK"
ISLEM_ZAMAN_ASIMI_S = 2.0  # bu kadar süre sonuç gelmezse "İŞLEM YANIT VERMİYOR"
FOTO_KAYDET = True         # her hatanın fotoğrafı hata_fotograflari/<tarih>/ klasörüne
METRIK_DOSYASI = os.path.join(KLASOR, "metrik.csv")   # fps, gecikme, CPU, RAM (2 s'de bir)

# ------------------------- MİKROSERVİS -------------------------
ARACI_ADRES = ("127.0.0.1", int(os.environ.get("SERIT_PORT", "6050")))   # mesaj yolunun adresi
ARACI_ANAHTAR = b"serit-mikroservis"
KARE_YUVA = 8              # paylaşılan bellekte kaç kare tutulur (halka tampon)
VIDEO_FPS = None           # video ile denerken: videonun gerçek kare hızı (None = dosyadan okunur)
