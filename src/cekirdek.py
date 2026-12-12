#!/usr/bin/env python3
"""
ÇEKİRDEK - ölçüm, hata bulma, hata takibi ve GOOD / NOT GOOD kararı.
Hem canlı sistem (isleme.py) hem de test (test_video.py) AYNI sınıfı kullanır.

Hata bulma yöntemi SÜRÜM 8 ile aynıdır (serit_lib.py). Değişenler:
  1) Açılışta öğrenme yok: şeridin yeri, normal genişliği, kontrastı ve kayış boyu (piksel) bir kez
     KALİBRASYON ile kaydedilir (Kalibrator). Her açılışta bu dosya yüklenir ve her karede
     görüntüyle uyuşup uyuşmadığı kontrol edilir; uyuşmazsa sayım YAPILMAZ (yanlış sayım yerine uyarı).
  2) Tur süresi beklenmez: kayış boyu (piksel) kalibrasyondan bilindiği için ilk ~10 karede
     ölçülen hızdan tur süresi hemen hesaplanır: P = kayış boyu / hız.
  3) Hız değişince sayım SIFIRLANMAZ: ilk tutarsızlıkta sayım duraklar (fren), yeni hız kesinleşince
     sayılmış hataların kayıştaki yerleri yeni hıza taşınır ve sayım kaldığı yerden devam eder.
  4) GOOD / NOT GOOD bir durum makinesiyle verilir: yanıp sönmez, çelişmez.
"""
import os
import pickle
import queue
import threading
import time
from collections import deque

import cv2
import numpy as np

import serit_lib as lib
from ayarlar import (TUR_INCELTME_SN, HATA_ESIK_MM_ARKA, ISIK_DUZENI, ARKA_ISIK_DOKU_SINIR,
                     NOMINAL_MM, HATA_ESIK_MM, KENAR_TOLERANS_PX, SABIT_ARTEFAKT_ORAN, BIRLESTIRME_MM,
                     CENTIK_MAKS_IC_ORAN, ALT_SINIR_MM, UST_SINIR_MM, KAYIS_BOY_MM, KALIBRASYON_SURE_S,
                     DOGRULA_KENAR_ORAN, DOGRULA_GENISLIK_ORAN, DOGRULA_KONTRAST, DOGRULA_KARE,
                     HIZ_KONTROL_KARE, HIZ_DEGISIM_ORAN, HIZ_ONAY_KONTROL, NOT_GOOD_TUT_S, GOOD_ONAY_S,
                     FAZ_TOLERANS_ORAN, FAZ_TOLERANS_MIN_S)

_OTO = ("KANAL", "TERS", "MIN_KONTRAST", "SERIT_GEN_PX", "KENAR_ARAMA_PX", "KENAR_IC_PX")
_TR = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def ic_doku_olc(kare, L, R, y0):
    """Kayışın içindeki doku / kontrast. Arka ışıkta kayış düz siyah silüettir (~0.01);
    önden ışıkta yazı ve yüzey dokusu görünür (>0.03). Işık düzenini otomatik anlamak için."""
    g = lib.gri(kare, lib.KANAL).astype(np.float32)
    if lib.TERS:
        g = 255 - g
    ic, zemin = [], []
    w = g.shape[1]
    for yy in range(0, len(L), 2):
        if np.isnan(L[yy]) or np.isnan(R[yy]):
            continue
        a, b = int(L[yy]), int(R[yy])
        d = b - a
        if d < 8:
            continue
        ic.append(g[y0 + yy, a + d // 4:b - d // 4])
        zemin.append(np.median(np.r_[g[y0 + yy, max(a - 12, 0):max(a - 4, 1)], g[y0 + yy, min(b + 4, w - 1):min(b + 12, w)]]))
    if len(ic) < 10:
        return None
    ic = np.concatenate(ic)
    k = float(np.median(zemin) - np.median(ic))
    return float(np.std(ic) / k) if k > 5 else None


def kontrast_olc(kare, L, R, cx, y0, y1):
    """Kayış ile zemin arasındaki parlaklık farkı (ışık değişti mi / görüntü karanlık mı)."""
    g = lib.gri(kare, lib.KANAL)
    if lib.TERS:
        g = 255 - g
    sat = np.arange(y0, y1, 8)
    i = (sat - y0)
    Ls, Rs = L[i], R[i]
    ok = ~np.isnan(Ls) & ~np.isnan(Rs)
    if ok.sum() < 5:
        return None
    sat, Ls, Rs = sat[ok], Ls[ok].astype(int), Rs[ok].astype(int)
    w = g.shape[1] - 1
    ic = np.median(g[sat, np.clip(((Ls + Rs) // 2), 0, w)])
    zemin = np.median(np.concatenate([g[sat, np.clip(Ls - 8, 0, w)], g[sat, np.clip(Rs + 8, 0, w)]]))
    return float(zemin - ic)


# ======================================================================================
#  KALİBRASYON: bir kez yapılır, dosyaya kaydedilir
# ======================================================================================
class Kalibrator:
    """Kayış dönerken kareleri alır; şeridi bulur, normal genişliği, kontrastı ve kayış boyunu
    (piksel) ölçer. bitti olunca sonuc dosyaya yazılabilir. Açılışta DEĞİL, kullanıcı istediğinde
    ('c' tuşu) bir kez çalışır."""

    def __init__(self):
        self.arama, self.secim, self.secim_hazir = [], None, None
        self.kareler, self.zamanlar = [], []
        self.oz, self.oz_z, self.kontrastlar, self.genislikler = [], [], [], []
        self.dokular = []
        self.serit = None
        self.W_nom = None
        self.bas = None
        self.mesaj = "Kalibrasyon: şerit aranıyor..."
        self.bitti = False
        self.hata = None
        self.sonuc = None

    def ekle(self, kare, t):
        if self.bitti:
            return
        if self.secim is None:
            self.arama.append(kare)
            if len(self.arama) >= 15:
                self.secim, m = lib.otomatik_bul(self.arama)
                self.arama = []
                if self.secim is None:
                    self.mesaj = "Kalibrasyon: " + m[:60]
            return
        if self.secim_hazir is None:
            self.secim_hazir = lib.secimi_hazirla(kare, self.secim)
        k = lib.kirp(kare, self.secim_hazir)
        if self.serit is None:
            self.kareler.append(k)
            self.zamanlar.append(t)
            self.mesaj = f"Kalibrasyon: şerit ölçülüyor {len(self.kareler)}/30"
            if len(self.kareler) >= 30:
                s = lib.serit_bul(self.kareler, self.secim_hazir["cx"])
                if s is None:
                    self.hata = "Şerit ölçülemedi (ışık / kontrast yetersiz)"
                    self.bitti = True
                    return
                cx, y0, y1, L_off, R_off = s
                lib.KENAR_IC_PX = max(KENAR_TOLERANS_PX, int(0.35 * float(np.median(R_off - L_off))))
                gen, c = [], cx
                for kk, z in zip(self.kareler, self.zamanlar):
                    L, R, _, _, c = lib.kare_olc(kk, c, y0, y1, L_off, R_off)
                    gen.append(R - L)
                    self.oz.append(lib.ozellik_cikar(kk, L, R, c, y0, y1))
                    self.oz_z.append(z)
                W = lib.kayan_medyan(np.nanmedian(np.stack(gen), axis=0), 9)
                self.W_nom = np.where(np.isnan(W), R_off - L_off, W)
                self.serit = (cx, y0, y1, L_off, R_off)
                self.bas = self.zamanlar[0]
                self.kareler = []
            return
        cx, y0, y1, L_off, R_off = self.serit
        L, R, _, _, c = lib.kare_olc(k, cx, y0, y1, L_off, R_off)
        self.serit = (c, y0, y1, L_off, R_off)
        self.oz.append(lib.ozellik_cikar(k, L, R, c, y0, y1))
        self.oz_z.append(t)
        self.genislikler.append(float(np.nanmedian(R - L)))
        ko = kontrast_olc(k, L, R, c, y0, y1)
        if ko is not None:
            self.kontrastlar.append(ko)
        if len(self.oz) % 3 == 0:
            dk = ic_doku_olc(k, L, R, y0)
            if dk is not None:
                self.dokular.append(dk)
        gecen = t - self.bas
        self.mesaj = f"Kalibrasyon: kayış boyu ölçülüyor {gecen:.0f}/{KALIBRASYON_SURE_S} s"
        if gecen >= KALIBRASYON_SURE_S:
            self._bitir()

    def _bitir(self):
        self.bitti = True
        oz = np.array(self.oz[-300:])
        z = self.oz_z[-300:]
        r = lib.periyot_bul_saniye(oz, z)
        if not r or not r[1]:
            self.hata = "Kayışın turu bulunamadı (kayış dönüyor mu? en az 3 tur görülmeli)"
            return
        P, v = r
        cx, y0, y1, L_off, R_off = self.serit
        doku = float(np.median(self.dokular)) if self.dokular else None
        if ISIK_DUZENI == "arka" or (ISIK_DUZENI == "otomatik" and doku is not None and doku < ARKA_ISIK_DOKU_SINIR):
            isik, esik_mm = "arka", HATA_ESIK_MM_ARKA
        else:
            isik, esik_mm = "on", HATA_ESIK_MM
        self.sonuc = {
            "secim_hazir": self.secim_hazir, "serit": self.serit, "W_nom": self.W_nom,
            "oto": {k: getattr(lib, k) for k in _OTO},
            "L_px": abs(v) * P, "v_isaret": float(np.sign(v)), "P_kal": P,
            "genislik_px": float(np.median(self.genislikler)),
            "kontrast": float(np.median(self.kontrastlar)) if self.kontrastlar else None,
            "kare_boyu": None, "tarih": time.strftime("%Y-%m-%d %H:%M:%S"),
            "isik": isik, "ic_doku": doku, "hata_esik_mm": esik_mm,
        }
        self.mesaj = (f"Kalibrasyon tamam: kayış boyu {self.sonuc['L_px']:.0f} piksel, "
                      f"tur {P * 1000:.0f} ms. Işık: {'ARKA ışık' if isik == 'arka' else 'ÖNDEN ışık'} "
                      f"(kayış içi doku {doku if doku is not None else 0:.3f}) -> hata eşiği {esik_mm:.2f} mm")


def kalibrasyon_kaydet(dosya, kal, kare_boyu):
    kal = dict(kal, kare_boyu=tuple(kare_boyu))
    for a, v in list(kal.items()):          # hız için tutulan ara veriyi (_hizli harita) dosyaya yazma
        if isinstance(v, dict) and any(str(k).startswith("_") for k in v):
            kal[a] = {k: x for k, x in v.items() if not str(k).startswith("_")}
    gecici = dosya + ".tmp"
    with open(gecici, "wb") as f:
        pickle.dump(kal, f, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(gecici, dosya)


def kalibrasyon_yukle(dosya):
    try:
        with open(dosya, "rb") as f:
            return pickle.load(f)
    except (OSError, EOFError, pickle.UnpicklingError, AttributeError, ImportError):
        return None


# ======================================================================================
#  GOOD / NOT GOOD durum makinesi
# ======================================================================================
class DurumMakinesi:
    """Tek gerçek kaynak. Kurallar:
      - Ölçüm geçerli değilse (kalibrasyon yok/uyuşmuyor, hız kesinleşmedi, kamera yok): BEKLE
        (durum kutusu boş). GOOD ve NOT GOOD sayaçları artmaz.
      - Bir karede hata görülür ya da genişlik tolerans dışındaysa: hemen NOT GOOD.
      - NOT GOOD en az NOT_GOOD_TUT_S yanık kalır; GOOD'a dönmek için GOOD_ONAY_S boyunca
        hiç kusur görülmemeli. Böylece göstergeler yanıp sönmez, aynı anda ikisi asla yanmaz."""

    def __init__(self):
        self.durum = "BEKLE"
        self.son_kusur = -1e9
        self.temiz_bas = None
        self.toplam_good = self.toplam_not_good = 0

    def guncelle(self, t, aktif, kusurlu):
        if not aktif:
            self.durum, self.temiz_bas = "BEKLE", None
            return self.durum
        if kusurlu:
            self.son_kusur, self.temiz_bas = t, None
            self.durum = "NOT GOOD"
        else:
            if self.temiz_bas is None:
                self.temiz_bas = t
            if t - self.son_kusur >= NOT_GOOD_TUT_S and t - self.temiz_bas >= GOOD_ONAY_S:
                self.durum = "GOOD"
            elif self.durum == "BEKLE":
                self.durum = "BEKLE"            # ilk GOOD için de GOOD_ONAY_S temiz kare gerekir
        if self.durum == "GOOD":
            self.toplam_good += 1
        elif self.durum == "NOT GOOD":
            self.toplam_not_good += 1
        return self.durum


# ======================================================================================
#  HATA FOTOĞRAFLARI (ayrı iş parçacığında yazılır, ölçümü bekletmez)
# ======================================================================================
class FotoKaydedici:
    def __init__(self, klasor):
        self.klasor = klasor
        os.makedirs(klasor, exist_ok=True)
        self.q = queue.Queue(maxsize=8)
        threading.Thread(target=self._calis, daemon=True).start()

    def ekle(self, *args):
        try:
            self.q.put_nowait(args)
        except queue.Full:
            pass

    def _calis(self):
        while True:
            no, tip, derin, an, ham, nokta, yaricap, yakin = self.q.get()
            try:
                genel = ham.copy()
                cv2.circle(genel, nokta, yaricap, (0, 0, 255), 3)
                cv2.putText(genel, f"H{no}", (nokta[0] + yaricap + 5, nokta[1]), cv2.FONT_HERSHEY_SIMPLEX,
                            1.2, (0, 0, 255), 3)
                genel = cv2.resize(genel, None, fx=540 / genel.shape[0], fy=540 / genel.shape[0])
                yakin = cv2.resize(yakin, None, fx=540 / yakin.shape[0], fy=540 / yakin.shape[0])
                govde = np.hstack([genel, np.full((540, 10, 3), 255, np.uint8), yakin])
                ust = np.full((50, govde.shape[1], 3), 30, np.uint8)
                yazi = f"H{no}  {tip}  derinlik {derin:+.2f} mm  ({an:.1f}. saniye)".translate(_TR)
                cv2.putText(ust, yazi, (10, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
                cv2.imwrite(os.path.join(self.klasor, f"H{no}.jpg"), np.vstack([ust, govde]),
                            [cv2.IMWRITE_JPEG_QUALITY, 90])
            except Exception as e:                 # fotoğraf yazılamasa da ölçüm sürer
                print(f"(H{no} fotoğrafı kaydedilemedi: {e})", flush=True)


def ham_nokta(secim, x, y):
    """Düzleştirilmiş şeritteki (x, y) noktasının kameranın ham görüntüsündeki yeri (kirp'in tersi)."""
    j = int(round(x)) - secim.get("pad", 0)
    Hr, Wr = secim["map_x"].shape
    r = int(np.clip(Hr - 1 - j, 0, Hr - 1))
    c = int(np.clip(round(y), 0, Wr - 1))
    return int(secim["map_x"][r, c]), int(secim["map_y"][r, c])


# ======================================================================================
#  İŞLEM ÇEKİRDEĞİ
# ======================================================================================
class IslemCekirdek:
    def __init__(self, kal, foto_klasor=None):
        self.kal = kal
        self.foto = FotoKaydedici(foto_klasor) if foto_klasor else None
        self.foto_dev = {}
        self.durum = DurumMakinesi()
        self.kalibrator = None
        self.olay = deque(maxlen=50)          # konsola yazılacak olaylar (yeni hata, hız değişti...)
        self.sifirla_sayim()
        self._kalibrasyonu_kur(kal)

    # ---------- kurulum ----------
    def _kalibrasyonu_kur(self, kal):
        self.kal = kal
        self.hazir = kal is not None
        if not self.hazir:
            return
        for k, v in kal["oto"].items():
            setattr(lib, k, v)
        self.secim = kal["secim_hazir"]
        self.serit = kal["serit"]
        self.W_nom = kal["W_nom"]
        self.L_px = kal["L_px"]
        self.mm_px = NOMINAL_MM / float(np.median(self.W_nom))          # SÜRÜM 8 ile aynı ölçek
        self.hata_esik_mm = kal.get("hata_esik_mm", HATA_ESIK_MM)
        self.esik_px = self.hata_esik_mm / self.mm_px
        self.birlestir_px = max(3, int(round(BIRLESTIRME_MM / self.mm_px)))
        self.mm_px_gercek = KAYIS_BOY_MM / self.L_px if KAYIS_BOY_MM > 0 else None
        cx, y0, y1, _, _ = self.serit
        self.takip = lib.HataTakip((y0 + y1) / 2)
        self.satir_hata = np.zeros(y1 - y0)
        self.satir_sayac = 0

    def sifirla_sayim(self):
        """Sayaçları sıfırlar ('r' tuşu ya da yeni kalibrasyon). Kalibrasyona dokunmaz."""
        if getattr(self, "kal", None) is not None:
            cx, y0, y1, _, _ = self.kal["serit"]
            self.takip = lib.HataTakip((y0 + y1) / 2)
            self.satir_hata = np.zeros(y1 - y0)
            self.satir_sayac = 0
        self.durum = DurumMakinesi()
        self.foto_dev = {}
        self.oz, self.oz_z = deque(maxlen=300), deque(maxlen=300)
        self.v = self.P = None
        self.v_gecmis = deque(maxlen=3)
        self.farkli_sayac, self.farkli_bas = 0, None
        self.hareketler, self.durdu_bas, self.durdu_sayac = deque(maxlen=15), None, 0
        self.P_tahmin = deque(maxlen=7)
        self.tur_hesap = lib.TurHesaplayici()
        self.bekleyen = []
        self.n = 0
        self.son_tur_hesap = -1e9
        self.gecersiz_sayac = 0
        self.uyusma_sayac = 0
        self.gecerli = False
        self.p_kesin = False
        self.hizalama = None
        self.gecmis_tau = {}
        self.genislikler = deque(maxlen=30)
        self.son_mesaj = ""
        self.ofsetler = deque(maxlen=60)       # ışık kenarı birkaç piksel kaydırırsa normal genişlik izler
        self.ofset = 0.0
        self.ilk_uyari = False

    def kalibrasyon_baslat(self):
        self.kalibrator = Kalibrator()

    # ---------- bir kare ----------
    def isle(self, ham, t, goruntu_iste=True):
        """Bir kareyi işler. Dönüş: ekran verisi (dict). ham: kameranın BGR karesi, t: çekim anı (s)."""
        if self.kalibrator is not None:
            return self._kalibrasyon_karesi(ham, t)
        if not self.hazir:
            return self._bekle_veri(ham, "KALİBRASYON YOK: kayış dönerken 'c' tuşuna bas (~15 s, bir kez)")
        if tuple(ham.shape) != tuple(self.kal["kare_boyu"]):
            return self._bekle_veri(ham, "Kamera çözünürlüğü kalibrasyondan farklı: 'c' ile yeniden kalibre et")

        kare = lib.kirp(ham, self.secim)
        cx, y0, y1, L_off, R_off = self.serit
        L, R, bL, bR, cx = lib.kare_olc(kare, cx, y0, y1, L_off, R_off)
        ic_oran = lib.CENTIK_IC_ORAN
        self.serit = (cx, y0, y1, L_off, R_off)
        W = R - L
        gen_px = float(np.nanmedian(W)) if np.any(~np.isnan(W)) else np.nan
        self.n += 1

        # 1) kalibrasyon bu görüntüye uyuyor mu? (ışık / kamera / kayış değişti mi)
        kenar_oran = float(np.mean(~np.isnan(W)))
        ko = kontrast_olc(kare, L, R, cx, y0, y1)
        kref = self.kal["kontrast"]
        uyusuyor = (kenar_oran >= DOGRULA_KENAR_ORAN and
                    abs(gen_px - self.kal["genislik_px"]) <= DOGRULA_GENISLIK_ORAN * self.kal["genislik_px"] and
                    (ko is not None and kref is not None and
                     DOGRULA_KONTRAST[0] * kref <= ko <= DOGRULA_KONTRAST[1] * kref))
        self.gecersiz_sayac = 0 if uyusuyor else self.gecersiz_sayac + 1
        self.uyusma_sayac = self.uyusma_sayac + 1 if uyusuyor else 0
        onceki = self.gecerli
        # geçersiz olmak: DOGRULA_KARE kare üst üste uyuşmazlık; geri dönmek: 5 kare üst üste uyum
        self.gecerli = self.gecersiz_sayac < DOGRULA_KARE if self.gecerli else self.uyusma_sayac >= 5
        if uyusuyor and np.isfinite(gen_px):
            self.ofsetler.append(gen_px - self.kal["genislik_px"])
            if self.n % 5 == 0:
                self.ofset = float(np.median(self.ofsetler))
        if not self.gecerli and not self.ilk_uyari and self.gecersiz_sayac >= DOGRULA_KARE:
            self.ilk_uyari = True
            self.olay.append(f"UYARI: görüntü kalibrasyonla uyuşmuyor (genişlik {gen_px:.1f}/"
                             f"{self.kal['genislik_px']:.1f} px, kontrast {ko or 0:.0f}/{kref:.0f}). "
                             f"Sayım yapılmıyor: ışığı/kamerayı kontrol et ya da 'c' ile kalibre et.")
        if onceki and not self.gecerli:
            self.olay.append(f"UYARI: görüntü kalibrasyonla uyuşmuyor (genişlik {gen_px:.1f}/"
                             f"{self.kal['genislik_px']:.1f} px, kontrast {ko or 0:.0f}/{kref:.0f}). Sayım durdu.")
        elif not onceki and self.gecerli and self.n > 1:
            self.olay.append("Görüntü kalibrasyonla uyuşuyor: sayım devam ediyor.")

        # 2) hız ve tur süresi (kayış boyu kalibrasyondan bilindiği için hemen)
        if self.gecerli:
            self.oz.append(lib.ozellik_cikar(kare, L, R, cx, y0, y1))
            self.oz_z.append(t)
        self._hiz_guncelle(t)
        olcum_aktif = self.gecerli and self.P is not None and self.farkli_sayac == 0 and self.durdu_bas is None
        sayim_aktif = olcum_aktif and self.p_kesin
        arama = self.gecerli and uyusuyor and self.farkli_sayac == 0 and self.durdu_bas is None

        # 3) hata arama (SÜRÜM 8 ile aynı)
        tespitler = []
        if arama:
            sabit = (self.satir_hata / max(self.satir_sayac, 1)) > SABIT_ARTEFAKT_ORAN \
                if self.satir_sayac >= 60 else np.zeros(len(L), bool)
            sabit = lib.kayan_medyan(sabit.astype(float), 9) > 0
            tespitler, ham_hata = lib.hatalari_bul(t, L, R, bL, bR, self.W_nom + self.ofset, self.esik_px, sabit, y0,
                                                   self.birlestir_px)
            if ic_oran is not None:
                tespitler = [tsp for tsp in tespitler if not (
                    tsp[4] < 0 and np.nanmedian(ic_oran[0 if "SOL" in tsp[5] else 1]
                                                [tsp[2] - y0:tsp[3] - y0 + 1]) > CENTIK_MAKS_IC_ORAN)]
            self.satir_hata += ham_hata
            self.satir_sayac += 1

        # 4) hata takibi: aynı hata bir kez
        cizim = kare if not goruntu_iste else kare.copy()
        kutular = []
        ks = float(np.median(np.diff(list(self.oz_z)[-10:]))) if len(self.oz_z) > 3 else 1 / 30
        if self.hizalama is not None and self.hizalama["P_hazir"] and olcum_aktif:
            if self.hizalama["bas"] is None:
                self.hizalama["bas"] = t
            yeterli = self.bekleyen and self.bekleyen[-1][0][0] - self.bekleyen[0][0][0] >= 1.1 * self.P
            if yeterli or t - self.hizalama["bas"] > 3 * self.P:
                self._hizala()
                sayim_aktif = olcum_aktif and self.p_kesin
        if self.P is not None and self.bekleyen and sayim_aktif:
            for b_tsp, b_ks in self.bekleyen:
                self._takip_ekle(b_tsp, b_ks, None, None, None)
            self.bekleyen = []
        for tsp in tespitler:
            _, yc, a, b, dev, tip = tsp
            kutu = (int(np.nanmin(L)) - 14, a - 8, int(np.nanmax(R)) + 14, b + 8)
            if not sayim_aktif:
                self.bekleyen.append((tsp, ks))
                kutular.append(kutu + ("?", (0, 220, 255)))
                continue
            h = self._takip_ekle(tsp, ks, ham, cizim, kutu)
            kutular.append(kutu + ((f"H{h['no']}", (0, 0, 255)) if h["no"] else ("?", (0, 220, 255))))
        if len(self.bekleyen) > 400:
            self.bekleyen = self.bekleyen[-400:]

        # 5) GOOD / NOT GOOD: ÖLÇÜM ÇİZGİSİNİN (ekrandaki sarı ok, görüntünün ortası) altından geçen
        #    kayış parçasına göre. Hata bu çizgiden geçerken ya da çizgideki genişlik tolerans
        #    dışındayken NOT GOOD. (Bütün görüntüye bakılsaydı kamera her an bir hata gördüğü için
        #    sürekli NOT GOOD yanardı.)
        orta = (y0 + y1) // 2
        bant = max(8, int(0.03 * (y1 - y0)))
        # genişlik: her satır kendi normal genişliğine bölünür (lens farkı silinir), bütün satırların
        # ortancası; karar için son ~1 s'nin ortancası (tek karelik titreme göstergeyi oynatmasın)
        oran = W / self.W_nom                   # genişlik: ofset YOK (gerçek genişlik değişimi görünsün)
        if np.any(~np.isnan(oran)):
            self.genislikler.append(NOMINAL_MM * float(np.nanmedian(oran)))
        genislik_mm = float(np.median(self.genislikler)) if self.genislikler else gen_px * self.mm_px
        cizgide_hata = any(a - bant <= orta <= b + bant for _, _, a, b, _, _ in tespitler)
        kusurlu = cizgide_hata or not (ALT_SINIR_MM <= genislik_mm <= UST_SINIR_MM)
        durum = self.durum.guncelle(t, olcum_aktif, kusurlu)

        # 6) ekran verisi
        veri = {"durum": "OGRENME" if durum == "BEKLE" else durum,
                "genislik_mm": genislik_mm if self.gecerli else None,
                "toplam_good": self.durum.toplam_good, "toplam_not_good": self.durum.toplam_not_good,
                "hata_sayisi": self.takip.onayli, "kutular_ham": kutular,
                "mesaj": self._mesaj(sayim_aktif)}
        if self.P:
            veri.update(tur_ms=self.P * 1000, devir_dk=60 / self.P,
                        hiz_ms=(KAYIS_BOY_MM / 1000) / self.P if KAYIS_BOY_MM > 0 else None)
        if goruntu_iste:
            for yy in range(0, len(L), 4):
                for x in (L[yy], R[yy]):
                    if not np.isnan(x):
                        cizim[y0 + yy, int(x)] = (0, 255, 0)
            x0, ky = max(cx - 90, 0), max(y0 - 20, 0)
            orta = (y1 - y0) // 2
            veri["goruntu"] = np.ascontiguousarray(cizim[ky:y1 + 20, x0:cx + 90])
            veri["kutular"] = [(k0 - x0, k1 - ky, k2 - x0, k3 - ky, e, r) for k0, k1, k2, k3, e, r in kutular]
            veri["olcum_cizgi"] = (float(np.nan_to_num(L[orta], nan=cx - 15)) - x0,
                                   float(np.nan_to_num(R[orta], nan=cx + 15)) - x0, orta + y0 - ky)
        veri.pop("kutular_ham")
        return veri

    # ---------- hız / tur ----------
    def _hiz_guncelle(self, t):
        n = len(self.oz)
        # İlk hız: 30 kare (~1 s). Hız kalibrasyondaki hızla aynıysa (±%4) tur süresi kalibrasyondan
        # alınır (kesin) ve sayım HEMEN başlar. Farklıysa tur süresi = kayış boyu / hız (yaklaşık);
        # hatalar bekletilir, tur süresi görüntüden doğrulanınca (~2.3 tur) sayılır.
        if self.v is None:
            if n >= 30 and n % 5 == 0:
                v = lib.hiz_olc(np.array(self.oz)[-30:], list(self.oz_z)[-30:])
                if v:
                    v_kal = self.L_px / self.kal["P_kal"]
                    if abs(abs(v) - v_kal) <= 0.04 * v_kal:
                        self.v, self.P, self.p_kesin = float(np.sign(v)) * v_kal, self.kal["P_kal"], True
                        self.olay.append(f"Hız kalibrasyondakiyle aynı: tur {self.P * 1000:.0f} ms. Sayım başladı.")
                    else:
                        self.v, self.P, self.p_kesin = v, self.L_px / abs(v), False
                        self.olay.append(f"Hız kalibrasyondakinden farklı (tur ~{self.P * 1000:.0f} ms): "
                                         f"tur süresi doğrulanıyor, hatalar bekletiliyor.")
                    self.takip.v_olculen = self.v
            return
        # tur süresini görüntüden doğrulama / inceltme (arka planda)
        # SÜRE ile (kare sayısıyla değil): Pi kare atlasa da hesap sıklığı ve hesaplanan pencere aynı kalır.
        gerekli_s = max(2.0, 2.3 * self.P) if self.p_kesin else max(2.0, 2.6 * self.P)
        aralik_s = TUR_INCELTME_SN if (self.p_kesin and len(self.P_tahmin) >= 5) else 0.5
        z = self.oz_z
        if n >= 20 and z[-1] - z[0] >= min(gerekli_s, 9.6) and t - self.son_tur_hesap >= aralik_s \
                and not self.tur_hesap.calisiyor and self.farkli_sayac == 0 and self.durdu_bas is None:
            self.son_tur_hesap = t
            i0 = int(np.searchsorted(np.asarray(z), z[-1] - 10.0))       # en fazla son 10 s
            self.tur_hesap.baslat(np.array(list(self.oz)[i0:]), list(z)[i0:], self.P, not self.p_kesin)
        gelen = self.tur_hesap.al()
        if gelen is not None and gelen[0]:
            P_yeni, v_yeni = gelen[0]
            if P_yeni and abs(P_yeni - self.P) < (0.1 if self.p_kesin else 0.25) * self.P:
                self.P_tahmin.append(P_yeni)
                self.P = float(np.median(self.P_tahmin))
                self.v = float(np.sign(self.v)) * (abs(v_yeni) if v_yeni else self.L_px / self.P)
                self.takip.v_olculen = self.v
                if not self.p_kesin:
                    if self.hizalama is not None:
                        self.hizalama["P_hazir"] = True   # hizalama ilk turdaki hatalarla yapılacak
                    else:
                        self.p_kesin = True
                    self.olay.append(f"Tur süresi doğrulandı: {self.P * 1000:.0f} ms.")
        # hız değişti mi / durdu mu? (her HIZ_KONTROL_KARE karede)
        if self.n % HIZ_KONTROL_KARE != 0 or n < 30:
            return
        son = list(self.oz)[-30:]
        v_simdi = lib.hiz_olc(np.array(son), list(self.oz_z)[-30:])
        hareket = lib.hareket_olc(son[-11:])
        pencere = self.oz_z[-1] - self.oz_z[-30]      # hız ölçümünün kapsadığı süre (gecikmesi)
        # kayış durdu mu? hız ölçülemiyor (görüntü kaymıyor) VE görüntü değişimi normalin %60'ının
        # altında; iki kontrol üst üste
        ref = float(np.median(self.hareketler)) if len(self.hareketler) >= 5 else None
        az = bool(ref and hareket is not None and hareket < 0.6 * ref and
                  (v_simdi is None or abs(v_simdi) < 0.3 * abs(self.v)))
        self.durdu_sayac = self.durdu_sayac + 1 if az else 0
        if self.durdu_bas is None:
            if self.durdu_sayac >= 2:
                self.durdu_bas = t
                self._bozulma(t - pencere - 1.0, "Kayış durdu")
                if self.hizalama is not None:
                    self.hizalama["P_hazir"] = True       # aynı hızla yeniden dönerse tur süresi aynı
                return
            if hareket is not None and not az:
                self.hareketler.append(hareket)
        else:
            if v_simdi is not None and abs(v_simdi) > 0.5 * abs(self.v):
                self.durdu_bas, self.durdu_sayac = None, 0
                self.bekleyen = []                    # hızlanma sırasındaki görüntüler hizalamaya katılmaz
                self.oz.clear(), self.oz_z.clear()
                self.v_gecmis.clear()
                self.olay.append("Kayış yeniden dönüyor: ilk turdaki hatalarla hizalanıp sayım devam edecek.")
            return
        if v_simdi is not None:
            self.v_gecmis.append(v_simdi)
        vg = self.v_gecmis
        if len(vg) < 2:
            return
        v_ort = float(np.median(vg))
        farkli = np.sign(v_ort) != np.sign(self.v) or abs(v_ort - self.v) > HIZ_DEGISIM_ORAN * abs(self.v)
        if not farkli:
            self.farkli_sayac, self.farkli_bas = 0, None
            return
        if self.farkli_sayac == 0:
            self.farkli_bas = t - pencere           # değişim en geç ölçüm penceresinin başında başladı
        self.farkli_sayac += 1
        tutarli = len(vg) == 3 and (max(vg) - min(vg)) < 0.15 * abs(v_ort) and \
            all(abs(x - self.v) > HIZ_DEGISIM_ORAN * abs(self.v) for x in vg)
        if self.farkli_sayac >= HIZ_ONAY_KONTROL and tutarli:
            P_eski = self.P
            self._bozulma(self.farkli_bas, "Kayış hızı değişti")
            self.v, self.P = v_ort, self.L_px / abs(v_ort)
            self.hizalama["P_hazir"] = False          # yeni tur süresi görüntüden doğrulanmalı
            self.takip.v_olculen = v_ort
            self.takip.hizlar.clear()
            self.P_tahmin.clear()
            self.tur_hesap.sifirla()
            self.oz.clear(), self.oz_z.clear()
            self.v_gecmis.clear()
            self.bekleyen = []
            self.farkli_sayac, self.farkli_bas = 0, None
            self.olay.append(f"KAYIŞ HIZI DEĞİŞTİ: tur {P_eski * 1000:.0f} -> ~{self.P * 1000:.0f} ms. Sayım "
                             f"SIFIRLANMADI ({self.takip.onayli} hata korunuyor).")

    # ---------- hız değişince / durunca: sayılmış hataları yeniden hizalama ----------
    def kesinti(self, t):
        """Kamera bağlantısı koptu ve geri geldi: arada kayış dönmeye devam etti, konum belirsiz.
        Sayım SIFIRLANMAZ: sayılmış hataların dizilimi yeni turdakilerle hizalanır (hız değişimi gibi)."""
        self.oz.clear(), self.oz_z.clear()
        self.v_gecmis.clear()
        self.bekleyen = []
        self.tur_hesap.sifirla()
        if self.P is None or self.v is None:
            return
        self._bozulma(t, "Kamera kesintisi")
        self.hizalama["P_hazir"] = True          # hız aynı kabul edilir; değiştiyse hız kontrolü yakalar

    def _bozulma(self, t_c, neden):
        """Sayılmış her hatanın kayış üzerindeki yerini (tur içindeki konum, 0-1) saklar ve sayımı
        bekletir. Kayışın üzerindeki yerler hızdan bağımsızdır; yeni hızda ilk turda görülen hatalar
        bu dizilimle eşleştirilince hangi hatanın hangisi olduğu bulunur (_hizala)."""
        if self.hizalama is None:
            tk = self.takip
            eski = []
            for h in tk.adaylar:
                if not h["no"] or h.get("kopya"):
                    continue
                # yavaşlama/hızlanma sırasındaki görüntüler yanıltır: değişimden ÖNCEKİ son geçiş kullanılır
                # (hız ölçümü ~1-1.5 s geriden gelir: değişimden 1.5 s öncesine kadar olanlar kesin sağlam)
                saglam = [tau for ts, tau in self.gecmis_tau.get(h["no"], ()) if ts < t_c - 1.5]
                tau = saglam[-1] if saglam else tk._gecis_tau(h["gecis"], self.v)
                eski.append((h, ((tau - t_c) / self.P) % 1.0))
            # onaylanmamış adaylar ve kopyalar atılır (yeni turda yeniden görülecekler)
            tk.adaylar = [h for h in tk.adaylar if h["no"] and not h.get("kopya")]
            self.hizalama = {"eski": eski, "t_c": t_c, "P_hazir": False, "bas": None}
            self.olay.append(f"{neden}: sayım bekliyor ({self.takip.onayli} hata korunuyor).")
        self.p_kesin = False

    def _hizala(self):
        tk, P, v = self.takip, self.P, self.v
        hz = self.hizalama
        eski = hz["eski"]
        isaret_y = np.array([tsp[4] < 0 for tsp, _ in self.bekleyen])
        tau_y = np.array([tsp[0] + (tk.y_ref - tsp[1]) / v for tsp, _ in self.bekleyen])
        t_ref = float(tau_y.min())
        psi = ((tau_y - t_ref) / P) % 1.0
        en_iyi, en_skor, en_mesafe = None, -1, 1e9
        tol = 0.03                                   # turun %3'ü (takipteki tolerans ile aynı)
        if eski and len(psi):
            phi = np.array([p for _, p in eski])
            isaret_e = np.array([h["isaret"] for h, _ in eski])
            ayni = isaret_e[:, None] == isaret_y[None, :]
            for d in np.arange(0, 1, 0.002):
                fark = np.abs(((psi[None, :] - (phi[:, None] + d)) + 0.5) % 1.0 - 0.5)
                fark = np.where(ayni, fark, 1.0)
                enk = fark.min(axis=1)
                skor = int((enk < tol).sum())
                mesafe = float(enk[enk < tol].sum())
                if skor > en_skor or (skor == en_skor and mesafe < en_mesafe):
                    en_iyi, en_skor, en_mesafe = d, skor, mesafe
        gerekli = min(2, len(eski)) if eski else 0
        if eski and en_skor > 0:                      # kaymayı eşleşen hataların ortancasıyla incelt
            isaretli = ((psi[None, :] - (phi[:, None] + en_iyi)) + 0.5) % 1.0 - 0.5
            isaretli = np.where(ayni, isaretli, 1.0)
            j = np.abs(isaretli).argmin(axis=1)
            r = isaretli[np.arange(len(eski)), j]
            r = r[np.abs(r) < tol]
            if len(r):
                en_iyi += float(np.median(r))
        if eski and en_skor >= gerekli and en_skor >= 0.5 * len(eski):
            for h, p in eski:
                tau_onceki = t_ref + ((p + en_iyi) % 1.0) * P - P
                h["gecis"], h["son_t"] = [(tau_onceki, tk.y_ref)], tau_onceki
            self.olay.append(f"Hizalandı: önceki {len(eski)} hatanın {en_skor} tanesi yeni turda bulundu. "
                             f"Sayım devam ediyor.")
        elif eski:                                   # eşleşme zayıf: tahmini değişim anına göre taşı
            for h, p in eski:
                tau_onceki = hz["t_c"] + p * P - P
                h["gecis"], h["son_t"] = [(tau_onceki, tk.y_ref)], tau_onceki
            self.olay.append(f"UYARI: hizalama zayıf ({en_skor}/{len(eski)} hata eşleşti); tahmini konumla "
                             f"devam ediliyor, sayım kontrol edilmeli.")
        self.hizalama = None
        self.p_kesin = True

    # ---------- takip ----------
    def _takip_ekle(self, tsp, ks, ham, cizim, kutu):
        h, yeni = self.takip.ekle(tsp, self.P, ks)
        if h["no"] and not h.get("kopya"):            # hatanın kayış üzerindeki yeri (hizalama için)
            self.gecmis_tau.setdefault(h["no"], deque(maxlen=80)).append(
                (tsp[0], tsp[0] + (self.takip.y_ref - tsp[1]) / self.v))
        olcek = self.mm_px
        if yeni:
            self.olay.append(f"[{tsp[0]:6.1f} s] YENİ HATA H{h['no']}: {tsp[5]}, derinlik "
                             f"{h['en'][4] * olcek:+.2f} mm ({h['tur']} turda görüldü)")
        # fotoğraf: hatanın en derin (en net) göründüğü an
        if self.foto and ham is not None and h["no"] and not h.get("kopya") \
                and abs(tsp[4]) > self.foto_dev.get(h["no"], 0) * 1.05:
            self.foto_dev[h["no"]] = abs(tsp[4])
            _, yc, a, b, dev, tip = tsp
            cx = self.serit[0]
            xa, ya = max(cx - 120, 0), max(a - 120, 0)
            parca = cizim[ya:b + 120, xa:cx + 120].copy()
            cv2.rectangle(parca, (kutu[0] - xa, kutu[1] - ya), (kutu[2] - xa, kutu[3] - ya), (0, 0, 255), 2)
            self.foto.ekle(h["no"], tip, dev * olcek, tsp[0], ham, ham_nokta(self.secim, cx, (a + b) / 2),
                           max(25, int(b - a) + 15), cv2.resize(parca, None, fx=2, fy=2))
        return h

    # ---------- yardımcılar ----------
    def _mesaj(self, sayim_aktif):
        if not self.gecerli and self.gecersiz_sayac < DOGRULA_KARE:
            return "Görüntü kalibrasyonla karşılaştırılıyor..."
        if not self.gecerli:
            return "GÖRÜNTÜ KALİBRASYONLA UYUŞMUYOR (ışık/kamera değişmiş?) - sayım durdu, 'c' ile kalibre et"
        if self.durdu_bas is not None:
            return "Kayış duruyor - sayım bekliyor"
        if self.farkli_sayac:
            return "Hız değişiyor - sayım bekliyor (sayı korunuyor)"
        if self.P is None:
            return "Hız ölçülüyor..."
        if self.hizalama is not None:
            return "Hız değişti / kayış durdu: hatalar yeni turla hizalanıyor (sayı korunuyor)"
        if not self.p_kesin:
            return "Tur süresi doğrulanıyor - hatalar bekletiliyor (sayılacak)"
        return ""

    def _bekle_veri(self, ham, mesaj):
        self.durum.guncelle(0, False, False)
        return {"durum": "OGRENME", "goruntu": ham, "mesaj": mesaj, "hata_sayisi": getattr(
            getattr(self, "takip", None), "onayli", 0), "toplam_good": self.durum.toplam_good,
            "toplam_not_good": self.durum.toplam_not_good}

    def _kalibrasyon_karesi(self, ham, t):
        k = self.kalibrator
        k.ekle(ham, t)
        if k.bitti:
            self.kalibrator = None
            if k.sonuc:
                k.sonuc["kare_boyu"] = tuple(ham.shape)
                self.yeni_kalibrasyon = k.sonuc
                self._kalibrasyonu_kur(k.sonuc)
                self.sifirla_sayim()
                self.olay.append(k.mesaj)
            else:
                self.olay.append(f"KALİBRASYON BAŞARISIZ: {k.hata}")
        return {"durum": "OGRENME", "goruntu": ham, "mesaj": k.mesaj,
                "toplam_good": self.durum.toplam_good, "toplam_not_good": self.durum.toplam_not_good,
                "hata_sayisi": 0}

    def ozet(self):
        tk = self.takip if self.hazir else None
        satirlar = [f"DOĞRULANMIŞ HATA    : {tk.onayli if tk else 0}"]
        if tk:
            for h in sorted([h for h in tk.adaylar if h["no"] and not h.get("kopya")], key=lambda h: h["no"]):
                satirlar.append(f"H{h['no']}: {h['tip']:24s} derinlik {h['en'][4] * self.mm_px:+.2f} mm  "
                                f"{h['tur']} turda görüldü")
        return satirlar
