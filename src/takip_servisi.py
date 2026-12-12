#!/usr/bin/env python3
"""
3) HATA TAKİP SERVİSİ - aynı fiziksel hatayı BİR KEZ sayar, GOOD / NOT GOOD kararını verir.

  Dinler  : olcum            (görüntü işleme)  -> her karenin ölçümü ve hata adayları
            kalibrasyon_yeni (görüntü işleme)  -> 'c' ile yeni kalibrasyon yapıldı
            komut            (arayüz)          -> r: sayaçları sıfırla
  Yayınlar: ekran       -> arayüz: durum (GOOD / NOT GOOD / bekle), hata sayısı, genişlik, hız, hata kutuları
            takip_durum -> görüntü işleme: {arama_izni} (hız değişirken / kayış dururken hata arama)
            foto_iste   -> görüntü işleme: bu hatanın fotoğrafını kaydet (en derin göründüğü an)
            nabiz       -> arayüz (bekçi)

  Sayım mantığı SÜRÜM 14 ile aynıdır (cekirdek.py): hız / tur süresi kalibrasyondan, aynı hata
  kayışla birlikte kayarken ve sonraki turlarda tur süresinin katı kadar sonra aynı yerde görülürse
  aynı hatadır; hız değişince / kayış durunca sayı korunur, hatalar yeni turla hizalanır.
  Görüntü işleme servisi çökse ve yeniden başlasa bile bu servis çalıştığı için SAYIM KAYBOLMAZ.
"""
import os
import signal
import time
from collections import deque

import cv2
import numpy as np

import cekirdek
from cekirdek_ms import TakipCekirdek
from ayarlar import KALIBRASYON_DOSYASI
from mesaj_yolu import Baglanti


def main():
    # Pi: 5 servis 4 çekirdeği paylaşıyor; OpenCV her servise 4 iş parçacığı açarsa birbirini boğar
    cv2.setNumThreads(1)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    bag = Baglanti("takip", ["olcum", "kalibrasyon_yeni", "komut"])
    kal = cekirdek.kalibrasyon_yukle(KALIBRASYON_DOSYASI)
    c = TakipCekirdek(kal)
    print("[takip] Hazır, ölçümler bekleniyor...", flush=True)
    izin, son_nabiz, son_t = None, 0.0, None
    sureler = deque(maxlen=200)
    calisiyor = True
    while calisiyor:
        konu, veri = bag.al(0.5)
        mesajlar = ([(konu, veri)] if konu else []) + bag.hepsini_al()
        for konu, veri in mesajlar:
            if konu == "kapat":
                calisiyor = False
            elif konu == "kalibrasyon_yeni":
                c.kalibrasyon_yenile(veri)
                print("[takip] Yeni kalibrasyon alındı: sayım baştan.", flush=True)
            elif konu == "komut" and veri.get("tus") == "r":
                c.sifirla_sayim()
                print("[takip] Sayaçlar sıfırlandı.", flush=True)
            elif konu == "olcum":
                if son_t is not None and veri["t"] < son_t - 1e-6:   # (olmamalı) sıra bozulduysa atla
                    continue
                son_t = veri["t"]
                b = time.perf_counter()
                ekran = c.olcum_isle(veri)
                sureler.append(time.perf_counter() - b)
                ekran["t"] = veri["t"]
                ekran.pop("goruntu", None)
                bag.yayinla("ekran", ekran)
                for istek in c.foto_istekleri:
                    bag.yayinla("foto_iste", istek)
                c.foto_istekleri = []
                yeni_izin = c.arama_izni()
                if yeni_izin != izin:
                    izin = yeni_izin
                    bag.yayinla("takip_durum", {"arama_izni": izin})
                while c.olay:
                    print("[takip]", c.olay.popleft(), flush=True)
        simdi = time.monotonic()
        if simdi - son_nabiz >= 0.5:
            bag.yayinla("nabiz", {"ad": "takip", "pid": os.getpid(),
                                  "islem_ms": 1000 * float(np.mean(sureler)) if sureler else 0.0})
            son_nabiz = simdi
    bag.kapat()
    print("\n" + "=" * 60 + "\n[takip] ÖZET\n" + "\n".join(c.ozet()) + "\n" + "=" * 60, flush=True)


if __name__ == "__main__":
    main()
