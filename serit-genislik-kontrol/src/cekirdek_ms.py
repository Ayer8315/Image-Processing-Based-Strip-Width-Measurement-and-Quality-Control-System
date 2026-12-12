#!/usr/bin/env python3
"""
ÇEKİRDEK (MİKROSERVİS) - SÜRÜM 14'ün işlem çekirdeği iki servise bölünmüş hali.

  GoruntuCekirdek  (görüntü işleme servisi):  kare -> düzleştirme, kenarlar, genişlik, kalibrasyon
                   doğrulaması, hata (çentik/çapak) bulma. Sonucu küçük bir "olcum" mesajı olarak verir.
  TakipCekirdek    (hata takip servisi):      olcum -> hız / tur süresi, hizalama, AYNI HATAYI BİR KEZ
                   SAYMA, GOOD / NOT GOOD durum makinesi, ekran verisi, fotoğraf istekleri.

Hesaplamalar SÜRÜM 14 (cekirdek.py) ile aynı fonksiyonlarla yapılır; sadece iki servise dağıtılmıştır.
"""
from collections import deque

import cv2
import numpy as np

import serit_lib as lib
import cekirdek
from cekirdek import IslemCekirdek, kontrast_olc, ham_nokta
from ayarlar import (DOGRULA_KENAR_ORAN, DOGRULA_GENISLIK_ORAN, DOGRULA_KONTRAST, DOGRULA_KARE,
                     SABIT_ARTEFAKT_ORAN, CENTIK_MAKS_IC_ORAN, NOMINAL_MM, ALT_SINIR_MM, UST_SINIR_MM,
                     KAYIS_BOY_MM)


# ======================================================================================
#  GÖRÜNTÜ İŞLEME SERVİSİNİN ÇEKİRDEĞİ
# ======================================================================================
class GoruntuCekirdek(IslemCekirdek):
    def __init__(self, kal, foto_klasor=None):
        super().__init__(kal, foto_klasor)
        self.son_kareler = deque(maxlen=20)         # fotoğraf istekleri için: son hatalı kareler (~1 s)
        self.arama_izni = True                      # takip servisinden: hız değişiyor / kayış duruyorsa False

    def olc(self, ham, t, goruntu_iste=True):
        """Bir kareyi ölçer. Dönüş: takip servisine gidecek 'olcum' mesajı (dict)."""
        if self.kalibrator is not None:
            veri = self._kalibrasyon_karesi(ham, t)
            return {"tip": "bekle", "t": t, "veri": self._kucult(veri)}
        if not self.hazir:
            return {"tip": "bekle", "t": t, "veri": self._kucult(self._bekle_veri(
                ham, "KALİBRASYON YOK: kayış dönerken 'c' tuşuna bas (~15 s, bir kez)"))}
        if tuple(ham.shape) != tuple(self.kal["kare_boyu"]):
            return {"tip": "bekle", "t": t, "veri": self._kucult(self._bekle_veri(
                ham, "Kamera çözünürlüğü kalibrasyondan farklı: 'c' ile yeniden kalibre et"))}

        kare = lib.kirp(ham, self.secim)
        cx, y0, y1, L_off, R_off = self.serit
        L, R, bL, bR, cx = lib.kare_olc(kare, cx, y0, y1, L_off, R_off)
        ic_oran = lib.CENTIK_IC_ORAN
        self.serit = (cx, y0, y1, L_off, R_off)
        W = R - L
        gen_px = float(np.nanmedian(W)) if np.any(~np.isnan(W)) else np.nan
        self.n += 1

        # 1) kalibrasyon bu görüntüye uyuyor mu? (SÜRÜM 14 ile aynı)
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

        oz = lib.ozellik_cikar(kare, L, R, cx, y0, y1).astype(np.float32) if self.gecerli else None
        arama = self.gecerli and uyusuyor and self.arama_izni

        # 3) hata arama (SÜRÜM 14 ile aynı)
        tespitler = []
        if arama:
            sabit = (self.satir_hata / max(self.satir_sayac, 1)) > SABIT_ARTEFAKT_ORAN \
                if self.satir_sayac >= 60 else np.zeros(len(L), bool)
            sabit = lib.kayan_medyan(sabit.astype(float), 9) > 0
            tespitler, ham_hata = lib.hatalari_bul(t, L, R, bL, bR, self.W_nom + self.ofset, self.esik_px, sabit,
                                                   y0, self.birlestir_px)
            if ic_oran is not None:
                tespitler = [tsp for tsp in tespitler if not (
                    tsp[4] < 0 and np.nanmedian(ic_oran[0 if "SOL" in tsp[5] else 1]
                                                [tsp[2] - y0:tsp[3] - y0 + 1]) > CENTIK_MAKS_IC_ORAN)]
            self.satir_hata += ham_hata
            self.satir_sayac += 1

        kutular = [(int(np.nanmin(L)) - 14, a - 8, int(np.nanmax(R)) + 14, b + 8) for _, _, a, b, _, _ in tespitler]
        oran = W / self.W_nom
        genislik_orani = float(np.nanmedian(oran)) if np.any(~np.isnan(oran)) else None
        if tespitler:                               # fotoğraf isteği gelirse bu kare lazım olabilir
            self.son_kareler.append((t, ham, kare, cx))

        m = {"tip": "olcum", "t": t, "gecerli": self.gecerli, "gecersiz_sayac": self.gecersiz_sayac,
             "uyusuyor": uyusuyor, "oz": oz, "gen_px": gen_px, "genislik_orani": genislik_orani,
             "tespitler": [tuple(x) for x in tespitler], "kutular": kutular, "serit": self.serit}
        if goruntu_iste:
            cizim = kare.copy()
            for yy in range(0, len(L), 4):
                for x in (L[yy], R[yy]):
                    if not np.isnan(x):
                        cizim[y0 + yy, int(x)] = (0, 255, 0)
            x0, ky = max(cx - 90, 0), max(y0 - 20, 0)
            orta = (y1 - y0) // 2
            m["goruntu"] = np.ascontiguousarray(cizim[ky:y1 + 20, x0:cx + 90])
            m["ofs"] = (x0, ky)
            m["olcum_cizgi"] = (float(np.nan_to_num(L[orta], nan=cx - 15)) - x0,
                                float(np.nan_to_num(R[orta], nan=cx + 15)) - x0, orta + y0 - ky)
        return m

    def foto_kaydet(self, istek):
        """Takip servisi 'bu hatanın fotoğrafını kaydet' dedi: o karenin görüntüsünü bulup kaydeder."""
        if not self.foto:
            return
        for t, ham, kare, cx in reversed(self.son_kareler):
            if abs(t - istek["t"]) < 1e-6:
                a, b = istek["a"], istek["b"]
                k = istek["kutu"]
                xa, ya = max(cx - 120, 0), max(a - 120, 0)
                parca = kare[ya:b + 120, xa:cx + 120].copy()
                cv2.rectangle(parca, (k[0] - xa, k[1] - ya), (k[2] - xa, k[3] - ya), (0, 0, 255), 2)
                self.foto.ekle(istek["no"], istek["tip"], istek["derin"], t, ham,
                               ham_nokta(self.secim, cx, (a + b) / 2), max(25, int(b - a) + 15),
                               cv2.resize(parca, None, fx=2, fy=2))
                return

    @staticmethod
    def _kucult(veri):
        """Bekleme ekranında tam kamera görüntüsü yerine küçültülmüşü gönderilir (mesaj küçük kalsın)."""
        g = veri.get("goruntu")
        if g is not None and g.shape[1] > 640:
            veri["goruntu"] = cv2.resize(g, None, fx=640 / g.shape[1], fy=640 / g.shape[1])
        return veri


# ======================================================================================
#  HATA TAKİP SERVİSİNİN ÇEKİRDEĞİ
# ======================================================================================
class TakipCekirdek(IslemCekirdek):
    def __init__(self, kal):
        super().__init__(kal, None)
        self.foto_istekleri = []
        self.son_durum = {"durum": "OGRENME", "mesaj": "Görüntü bekleniyor..."}

    def kalibrasyon_yenile(self, kal):
        self._kalibrasyonu_kur(kal)
        self.sifirla_sayim()

    def olcum_isle(self, m):
        """Görüntü servisinin bir ölçümünü işler. Dönüş: ekran verisi (dict)."""
        t = m["t"]
        if m["tip"] == "bekle" or not self.hazir:
            veri = dict(m.get("veri") or {"durum": "OGRENME", "mesaj": "Kalibrasyon bekleniyor..."})
            veri["hata_sayisi"] = self.takip.onayli if self.hazir else 0
            veri["toplam_good"], veri["toplam_not_good"] = self.durum.toplam_good, self.durum.toplam_not_good
            self.durum.guncelle(0, False, False)
            return veri
        if m.get("kesinti"):
            self.kesinti(t)
        self.n += 1
        self.gecerli, self.gecersiz_sayac = m["gecerli"], m["gecersiz_sayac"]
        self.serit = m["serit"]
        cx, y0, y1, _, _ = self.serit

        # 2) hız ve tur süresi
        if self.gecerli and m["oz"] is not None:
            self.oz.append(m["oz"])
            self.oz_z.append(t)
        self._hiz_guncelle(t)
        olcum_aktif = self.gecerli and self.P is not None and self.farkli_sayac == 0 and self.durdu_bas is None
        sayim_aktif = olcum_aktif and self.p_kesin

        # 4) hata takibi: aynı hata bir kez (SÜRÜM 14 ile aynı)
        tespitler = m["tespitler"]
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
        for tsp, kutu in zip(tespitler, m["kutular"]):
            if not sayim_aktif:
                self.bekleyen.append((tsp, ks))
                kutular.append(tuple(kutu) + ("?", (0, 220, 255)))
                continue
            h = self._takip_ekle(tsp, ks, True, None, kutu)
            kutular.append(tuple(kutu) + ((f"H{h['no']}", (0, 0, 255)) if h["no"] else ("?", (0, 220, 255))))
        if len(self.bekleyen) > 400:
            self.bekleyen = self.bekleyen[-400:]

        # 5) GOOD / NOT GOOD (SÜRÜM 14 ile aynı)
        orta = (y0 + y1) // 2
        bant = max(8, int(0.03 * (y1 - y0)))
        if m["genislik_orani"] is not None:
            self.genislikler.append(NOMINAL_MM * m["genislik_orani"])
        genislik_mm = float(np.median(self.genislikler)) if self.genislikler else m["gen_px"] * self.mm_px
        cizgide_hata = any(a - bant <= orta <= b + bant for _, _, a, b, _, _ in tespitler)
        kusurlu = cizgide_hata or not (ALT_SINIR_MM <= genislik_mm <= UST_SINIR_MM)
        durum = self.durum.guncelle(t, olcum_aktif, kusurlu)

        # 6) ekran verisi
        veri = {"durum": "OGRENME" if durum == "BEKLE" else durum,
                "genislik_mm": genislik_mm if self.gecerli else None,
                "toplam_good": self.durum.toplam_good, "toplam_not_good": self.durum.toplam_not_good,
                "hata_sayisi": self.takip.onayli, "mesaj": self._mesaj(sayim_aktif)}
        if self.P:
            veri.update(tur_ms=self.P * 1000, devir_dk=60 / self.P,
                        hiz_ms=(KAYIS_BOY_MM / 1000) / self.P if KAYIS_BOY_MM > 0 else None)
        if "ofs" in m:                              # bu karenin görüntüsü arayüze gitti: kutular onun için
            x0, ky = m["ofs"]
            if "goruntu" in m:
                veri["goruntu"], veri["olcum_cizgi"] = m["goruntu"], m["olcum_cizgi"]
            veri["kutular"] = [(k0 - x0, k1 - ky, k2 - x0, k3 - ky, e, r) for k0, k1, k2, k3, e, r in kutular]
        return veri

    def arama_izni(self):
        """Görüntü servisine: hız değişirken / kayış dururken hata aranmasın (SÜRÜM 14'teki gibi)."""
        return self.farkli_sayac == 0 and self.durdu_bas is None

    def _takip_ekle(self, tsp, ks, ham, cizim, kutu):
        """SÜRÜM 14 ile aynı; fotoğrafı burada değil görüntü servisine istek olarak yollar."""
        h, yeni = self.takip.ekle(tsp, self.P, ks)
        if h["no"] and not h.get("kopya"):
            self.gecmis_tau.setdefault(h["no"], deque(maxlen=80)).append(
                (tsp[0], tsp[0] + (self.takip.y_ref - tsp[1]) / self.v))
        if yeni:
            self.olay.append(f"[{tsp[0]:6.1f} s] YENİ HATA H{h['no']}: {tsp[5]}, derinlik "
                             f"{h['en'][4] * self.mm_px:+.2f} mm ({h['tur']} turda görüldü)")
        if ham is not None and kutu is not None and h["no"] and not h.get("kopya") \
                and abs(tsp[4]) > self.foto_dev.get(h["no"], 0) * 1.05:
            self.foto_dev[h["no"]] = abs(tsp[4])
            _, _, a, b, dev, tip = tsp
            self.foto_istekleri.append({"no": h["no"], "t": tsp[0], "a": a, "b": b, "kutu": tuple(kutu),
                                        "tip": tip, "derin": dev * self.mm_px})
        return h
