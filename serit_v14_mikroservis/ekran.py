#!/usr/bin/env python3
"""
Genişlik Kontrol Sistemi - MONİTÖR ARAYÜZÜ (front-end)

Bu dosya sadece EKRANI çizer, hiçbir ölçüm/hesap yapmaz.
Ölçüm programı (serit_kamera.py) her karede bir 'veri' sözlüğü hazırlar ve
    ekran.guncelle(veri)
diye çağırır. Ekran bu verileri gösterir ve basılan tuşu geri döndürür.

veri sözlüğündeki alanlar (hepsi isteğe bağlı):
    "goruntu"      : ölçüm görüntüsü (OpenCV BGR resmi, şeridin kesiti)
    "olcum_cizgi"  : (x_sol, x_sag, y) -> görüntü üzerinde genişlik oku
    "kutular"      : [(x0, y0, x1, y1, "H1", (B, G, R)), ...] -> hata kutuları
    "genislik_mm"  : ölçülen genişlik (float)
    "durum"        : "GOOD", "NOT GOOD" veya "OGRENME"
    "toplam_good", "toplam_not_good", "hata_sayisi" : sayaçlar (int)
    "hiz_ms"       : şerit hızı m/s (None = bilinmiyor)
    "tur_ms"       : bir tur süresi milisaniye (None = bilinmiyor)
    "devir_dk"     : dakikadaki devir (None = bilinmiyor)
    "fps"          : saniyedeki işlenen kare
    "mesaj"        : alt satırda gösterilecek kısa bilgi yazısı

Ekran, Raspberry Pi'nin AYRI bir işlemci çekirdeğinde çalışır (AYRI_ISLEM = True):
ölçüm programı ekranın çizilmesini beklemez, böylece ekran çizimi ölçümü yavaşlatmaz.

Tek başına denemek için:  python3 ekran.py   (sahte verilerle demo gösterir)
"""
import multiprocessing as mp
import queue
import time

import cv2
import numpy as np

try:
    from PIL import Image, ImageDraw, ImageFont
    PIL_VAR = True
except ImportError:          # Pillow yoksa OpenCV ile (Türkçe karaktersiz) çizilir
    PIL_VAR = False

# ------------------------- EKRAN AYARLARI -------------------------
GENISLIK, YUKSEKLIK = 1280, 720     # arayüz çözünürlüğü
TAM_EKRAN = False                   # True: monitörü tamamen kaplar
EKRAN_FPS = 10                      # ekran saniyede en fazla kaç kez yeniden çizilsin
AYRI_ISLEM = True                   # ekranı ayrı çekirdekte çiz (ölçüm hiç beklemez)
GORUNTUYU_YATAY_GOSTER = True       # dikey şerit görüntüsünü posterdeki gibi yatay göster
YAZI_TIPI = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
KALIN_YAZI_TIPI = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

# renkler (R, G, B)
ARKA = (24, 28, 34)
PANEL = (34, 39, 47)
CERCEVE = (70, 78, 90)
BEYAZ = (235, 238, 242)
GRI = (150, 158, 170)
YESIL = (46, 160, 67)
KIRMIZI = (210, 45, 45)
SARI = (245, 205, 40)
MAVI = (60, 110, 190)


class _Cizici:
    """Arayüzü çizen asıl sınıf (ayrı işlemde veya doğrudan çalışır)."""

    def __init__(self, baslik="GENİŞLİK KONTROL SİSTEMİ", alt_sinir=6.40, ust_sinir=6.60,
                 pencere="Genislik Kontrol Sistemi"):
        self.baslik = baslik
        self.alt, self.ust = alt_sinir, ust_sinir
        self.pencere = pencere
        self.son_cizim = 0.0
        self.tuval = None
        self._fontlar = {}
        cv2.namedWindow(self.pencere, cv2.WINDOW_NORMAL)
        if TAM_EKRAN:
            cv2.setWindowProperty(self.pencere, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
        else:
            cv2.resizeWindow(self.pencere, GENISLIK, YUKSEKLIK)
        self.sabit = self._sabit_arka_plan()

    # --------------- yardımcı çizim fonksiyonları ---------------
    def _font(self, boyut, kalin=False):
        anahtar = (boyut, kalin)
        if anahtar not in self._fontlar:
            try:
                self._fontlar[anahtar] = ImageFont.truetype(KALIN_YAZI_TIPI if kalin else YAZI_TIPI, boyut)
            except (OSError, NameError):
                self._fontlar[anahtar] = ImageFont.load_default() if PIL_VAR else None
        return self._fontlar[anahtar]

    def _yazi(self, ciz, xy, metin, boyut, renk=BEYAZ, kalin=False, ortala=False):
        f = self._font(boyut, kalin)
        if ortala:
            x0, y0, x1, y1 = ciz.textbbox((0, 0), metin, font=f)
            xy = (xy[0] - (x1 - x0) // 2, xy[1] - (y1 - y0) // 2 - y0)
        ciz.text(xy, metin, font=f, fill=renk)

    def _kutu(self, ciz, x0, y0, x1, y1, dolgu=PANEL, cerceve=CERCEVE, kalinlik=2, r=14):
        ciz.rounded_rectangle((x0, y0, x1, y1), radius=r, fill=dolgu, outline=cerceve, width=kalinlik)

    # --------------- sabit (değişmeyen) kısımlar ---------------
    def _sabit_arka_plan(self):
        if not PIL_VAR:
            return np.full((YUKSEKLIK, GENISLIK, 3), ARKA[::-1], np.uint8)
        img = Image.new("RGB", (GENISLIK, YUKSEKLIK), ARKA)
        c = ImageDraw.Draw(img)
        self._yazi(c, (32, 22), self.baslik, 38, BEYAZ, kalin=True)
        # ölçüm görüntüsü paneli
        self._kutu(c, 30, 85, 690, 520)
        self._yazi(c, (50, 97), "ÖLÇÜM GÖRÜNTÜSÜ", 20, GRI, kalin=True)
        # durum paneli
        self._kutu(c, 710, 85, 1250, 520)
        self._yazi(c, (730, 97), "DURUM", 20, GRI, kalin=True)
        self._yazi(c, (730, 395), f"Tolerans: {self.alt:.2f} – {self.ust:.2f} mm", 20, BEYAZ)
        self._yazi(c, (730, 428), f"GOOD: {self.alt:.2f} mm ≤ Ölçüm ≤ {self.ust:.2f} mm", 18, GRI)
        self._yazi(c, (730, 456), f"NOT GOOD: < {self.alt:.2f} mm  /  > {self.ust:.2f} mm", 18, GRI)
        # alt sayaç kutuları
        for i, (etiket, renk) in enumerate([("TOPLAM GOOD", YESIL), ("TOPLAM NOT GOOD", KIRMIZI),
                                            ("HATA SAYISI", SARI), ("ŞERİT HIZI", MAVI)]):
            x0 = 30 + i * 307
            self._kutu(c, x0, 540, x0 + 290, 690)
            self._yazi(c, (x0 + 145, 565), etiket, 20, renk, kalin=True, ortala=True)
        return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)

    # --------------- ölçüm görüntüsünü panele yerleştir ---------------
    def _goruntu_yerlestir(self, tuval, goruntu):
        """Görüntüyü panele sığdırır. Görüntü koordinatını ekran koordinatına çeviren
        bir fonksiyon ve görüntünün döndürülüp döndürülmediğini geri verir."""
        x0, y0, x1, y1 = 50, 130, 670, 505          # panel içi alan
        if goruntu is None or goruntu.size == 0:
            return None, False
        img = goruntu
        h0, w0 = img.shape[:2]
        dondu = GORUNTUYU_YATAY_GOSTER and h0 > w0
        if dondu:
            img = cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
        olcek = min((x1 - x0) / img.shape[1], (y1 - y0) / img.shape[0])
        img = cv2.resize(img, None, fx=olcek, fy=olcek, interpolation=cv2.INTER_AREA)
        ox = x0 + ((x1 - x0) - img.shape[1]) // 2
        oy = y0 + ((y1 - y0) - img.shape[0]) // 2
        tuval[oy:oy + img.shape[0], ox:ox + img.shape[1]] = img

        def donustur(x, y):
            if dondu:                    # saat yönünün tersine 90°: (x, y) -> (y, w0-1-x)
                x, y = y, w0 - 1 - x
            return int(ox + x * olcek), int(oy + y * olcek)
        return donustur, dondu

    # --------------- her karede çağrılan fonksiyon ---------------
    def guncelle(self, veri):
        """Ekranı verilerle günceller, basılan tuşun kodunu döndürür (-1 = tuş yok)."""
        simdi = time.time()
        if self.tuval is not None and simdi - self.son_cizim < 1.0 / EKRAN_FPS:
            return cv2.waitKey(1)
        self.son_cizim = simdi

        tuval = self.sabit.copy()
        donustur, dondu = self._goruntu_yerlestir(tuval, veri.get("goruntu"))
        durum = veri.get("durum", "OGRENME")

        if not PIL_VAR:          # yedek: Pillow yoksa basit OpenCV yazıları
            cv2.putText(tuval, f"{durum if durum in ('GOOD', 'NOT GOOD') else ''}  "
                               f"{veri.get('genislik_mm') or 0:.3f} mm", (730, 250),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.4, (255, 255, 255), 3)
            self.tuval = tuval
            cv2.imshow(self.pencere, tuval)
            return cv2.waitKey(1)

        img = Image.fromarray(cv2.cvtColor(tuval, cv2.COLOR_BGR2RGB))
        c = ImageDraw.Draw(img)

        # hata kutuları: veri["kutular"] = [(x0, y0, x1, y1, "H1", (B, G, R)), ...]
        if donustur:
            for x0, y0, x1, y1, etiket, renk in veri.get("kutular", []):
                p0, p1 = donustur(x0, y0), donustur(x1, y1)
                rgb = tuple(int(v) for v in renk[::-1])
                c.rectangle((min(p0[0], p1[0]), min(p0[1], p1[1]), max(p0[0], p1[0]), max(p0[1], p1[1])),
                            outline=rgb, width=3)
                self._yazi(c, (min(p0[0], p1[0]), min(p0[1], p1[1]) - 26), etiket, 20, rgb, kalin=True)

        # genişlik oku ve değeri (posterdeki sarı ok)
        gmm = veri.get("genislik_mm")
        cizgi = veri.get("olcum_cizgi")
        if donustur and cizgi:
            xs, xr, y = cizgi
            (ax, ay), (bx, by) = donustur(xs, y), donustur(xr, y)
            if dondu:                    # şerit yatay görünüyor: ok dikey
                s_, a_, b_ = ax, min(ay, by), max(ay, by)
                c.line((s_, a_, s_, b_), fill=SARI, width=3)
                c.polygon([(s_, a_), (s_ - 8, a_ + 14), (s_ + 8, a_ + 14)], fill=SARI)
                c.polygon([(s_, b_), (s_ - 8, b_ - 14), (s_ + 8, b_ - 14)], fill=SARI)
                if gmm:
                    self._yazi(c, (s_ + 14, (a_ + b_) // 2 - 16), f"{gmm:.2f} mm", 28, SARI, kalin=True)
            else:
                s_, a_, b_ = ay, min(ax, bx), max(ax, bx)
                c.line((a_, s_, b_, s_), fill=SARI, width=3)
                c.polygon([(a_, s_), (a_ + 14, s_ - 8), (a_ + 14, s_ + 8)], fill=SARI)
                c.polygon([(b_, s_), (b_ - 14, s_ - 8), (b_ - 14, s_ + 8)], fill=SARI)
                if gmm:
                    self._yazi(c, ((a_ + b_) // 2 - 50, s_ - 44), f"{gmm:.2f} mm", 28, SARI, kalin=True)

        # durum kutusu
        if durum == "GOOD":
            renk, metin = YESIL, "GOOD"
        elif durum == "NOT GOOD":
            renk, metin = KIRMIZI, "NOT GOOD"
        else:                    # ölçüm başlamadan önceki kısa an: kutu boş (yazı yok)
            renk, metin = CERCEVE, ""
        self._kutu(c, 740, 140, 1220, 300, dolgu=renk, cerceve=renk, r=10)
        if metin:
            self._yazi(c, (980, 220), metin, 72 if len(metin) <= 5 else 56, BEYAZ, kalin=True, ortala=True)
        if gmm:
            self._yazi(c, (730, 320), f"Ölçülen genişlik: {gmm:.3f} mm", 26, BEYAZ, kalin=True)

        # NOT GOOD ise panelin çerçevesi kırmızı yanıp söner (uyarı)
        if durum == "NOT GOOD" and int(simdi * 4) % 2 == 0:
            c.rounded_rectangle((706, 81, 1254, 524), radius=16, outline=KIRMIZI, width=6)

        # sayaçlar
        sayac = [f"{veri.get('toplam_good', 0):05d}", f"{veri.get('toplam_not_good', 0):04d}",
                 f"{veri.get('hata_sayisi', 0)}"]
        for i, m in enumerate(sayac):
            self._yazi(c, (30 + i * 307 + 145, 630), m, 54, BEYAZ, kalin=True, ortala=True)
        # şerit hızı kutusu: kayış boyu biliniyorsa m/s, bilinmiyorsa devir/dk ve tur süresi
        hiz = veri.get("hiz_ms")
        tur, devir = veri.get("tur_ms"), veri.get("devir_dk")
        xm = 30 + 3 * 307 + 145
        if hiz:
            self._yazi(c, (xm, 620), f"{hiz:.2f} m/s", 40, BEYAZ, kalin=True, ortala=True)
            if tur:
                self._yazi(c, (xm, 668), f"tur {tur:.0f} ms · {devir:.0f} devir/dk", 16, GRI, ortala=True)
        elif tur:
            self._yazi(c, (xm, 620), f"{devir:.0f} devir/dk", 36, BEYAZ, kalin=True, ortala=True)
            self._yazi(c, (xm, 668), f"1 tur = {tur:.0f} ms", 18, GRI, ortala=True)
        else:
            self._yazi(c, (xm, 625), "ölçülüyor...", 28, GRI, ortala=True)

        # alt bilgi satırı
        alt = f"İşleme: {veri.get('fps', 0):.0f} kare/s"
        if veri.get("mesaj"):
            alt += "    " + veri["mesaj"]
        self._yazi(c, (32, 698), alt, 15, GRI)
        self._yazi(c, (1000, 32), time.strftime("%d.%m.%Y  %H:%M:%S"), 18, GRI)

        self.tuval = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
        cv2.imshow(self.pencere, self.tuval)
        return cv2.waitKey(1)

    def kapat(self):
        cv2.destroyWindow(self.pencere)


# ------------------------- ayrı işlem (çekirdek) desteği -------------------------
def _ekran_islemi(veri_kuyrugu, tus_kuyrugu, ayarlar):
    """Ayrı çekirdekte çalışır: gelen en son veriyi çizer, basılan tuşları geri yollar."""
    cizici = _Cizici(**ayarlar)
    veri = {"durum": "OGRENME"}
    while True:
        try:
            gelen = veri_kuyrugu.get(timeout=0.02)
        except queue.Empty:
            gelen = None
        if isinstance(gelen, tuple) and gelen and gelen[0] == "KAPAT":
            if gelen[1]:                       # özet okunurken son ekranı açık tut
                cizici.son_cizim = 0
                cizici.guncelle(veri)
                cv2.waitKey(0)
            break
        if gelen is not None:
            veri = gelen
            tus = cizici.guncelle(veri)
        else:
            tus = cv2.waitKey(10)
        if tus != -1:
            tus_kuyrugu.put(tus)
    cizici.kapat()


class Ekran:
    """Ölçüm programının kullandığı arayüz. guncelle(veri) ölçümü hiç bekletmez:
    veri ayrı çekirdekteki çiziciye gönderilir, eski çizilmemiş veri atlanır."""

    def __init__(self, baslik="GENİŞLİK KONTROL SİSTEMİ", alt_sinir=6.40, ust_sinir=6.60,
                 pencere="Genislik Kontrol Sistemi"):
        ayarlar = dict(baslik=baslik, alt_sinir=alt_sinir, ust_sinir=ust_sinir, pencere=pencere)
        self.ayri = AYRI_ISLEM
        if self.ayri:
            ctx = mp.get_context("spawn")
            self.veri_kuyrugu = ctx.Queue(maxsize=1)
            self.tus_kuyrugu = ctx.Queue()
            self.islem = ctx.Process(target=_ekran_islemi,
                                     args=(self.veri_kuyrugu, self.tus_kuyrugu, ayarlar), daemon=True)
            self.islem.start()
        else:
            self.cizici = _Cizici(**ayarlar)

    def guncelle(self, veri):
        """Veriyi ekrana gönderir, basılan tuşun kodunu döndürür (-1 = tuş yok)."""
        if not self.ayri:
            return self.cizici.guncelle(veri)
        try:
            self.veri_kuyrugu.put_nowait(veri)
        except queue.Full:                   # ekran henüz eskisini çizmediyse yenisiyle değiştir
            try:
                self.veri_kuyrugu.get_nowait()
            except queue.Empty:
                pass
            try:
                self.veri_kuyrugu.put_nowait(veri)
            except queue.Full:
                pass
        try:
            return self.tus_kuyrugu.get_nowait()
        except queue.Empty:
            return -1

    def kapat(self, bekle=False):
        """Ekranı kapatır. bekle=True: kullanıcı bir tuşa basana kadar son ekran açık kalır."""
        if not self.ayri:
            if bekle:
                cv2.waitKey(0)
            self.cizici.kapat()
            return
        while True:                           # kuyruktaki eski veriyi boşalt, kapat komutu yolla
            try:
                self.veri_kuyrugu.get_nowait()
            except queue.Empty:
                break
        self.veri_kuyrugu.put(("KAPAT", bekle))
        self.islem.join(timeout=None if bekle else 3)
        if self.islem.is_alive():
            self.islem.terminate()


# ------------------------- tek başına deneme -------------------------
if __name__ == "__main__":
    ekran = Ekran()
    t0 = time.time()
    good = bad = 0
    while True:
        t = time.time() - t0
        # sahte ölçüm görüntüsü: beyaz zemin üzerinde dikey siyah şerit
        g = np.full((420, 160, 3), 225, np.uint8)
        sapma = 6 if int(t) % 5 == 4 else 0
        g[:, 64:96] = 30
        g[180:220, 96 - sapma:96] = 225
        gmm = 6.50 + 0.03 * np.sin(t) - (0.25 if sapma else 0)
        durum = "GOOD" if 6.40 <= gmm <= 6.60 else "NOT GOOD"
        good += durum == "GOOD"
        bad += durum == "NOT GOOD"
        tus = ekran.guncelle({"goruntu": g, "olcum_cizgi": (64, 96, 300), "genislik_mm": gmm,
                              "durum": durum if t > 2 else "OGRENME", "toplam_good": good,
                              "toplam_not_good": bad, "hata_sayisi": 2, "hiz_ms": 0.21,
                              "tur_ms": 301, "devir_dk": 199, "fps": 30,
                              "mesaj": "Demo modu - çıkmak için q"})
        if tus in (ord("q"), 27):
            break
        time.sleep(1 / 30)
    ekran.kapat()
