#!/usr/bin/env python3
"""
TEST (MİKROSERVİS SÜRÜMÜ) - kayıtlı bir videoda GÖRÜNTÜ İŞLEME ve HATA TAKİP servislerinin çekirdeklerini
servislerdeki gibi AYRI AYRI çalıştırır: aradaki her mesaj, mesaj yolundaki gibi pickle ile paketlenip
açılır; takip servisinin "arama izni" cevabı görüntü servisine 2 kare GECİKMEYLE ulaşır (canlıdaki gibi);
hata fotoğrafı istekleri görüntü servisine gider ve orada kaydedilir.
Böylece mikroservis sürümünün sayım mantığı, mesaj yolunun zamanlamasından bağımsız ve tekrarlanabilir
biçimde ölçülür. (Canlı, mesaj yolu ile uçtan uca deneme: KAYNAK = "video.mp4" yapıp baslat.py)

  python3 test_video.py kayit3v.mp4 --beklenen 6
  python3 test_video.py kayit3v.mp4 --beklenen 6 --dusur 0.1      (karelerin %10'unu atla: Pi gibi)
  python3 test_video.py kayit3v.mp4 --beklenen 6 --tekrar 5       (5 kez, farklı kare atlamalarıyla)

Kalibrasyon: verilmezse videonun ilk ~14 saniyesinden yapılır (kalibrasyon_test.pkl), sonra video
BAŞTAN ve yeni bir çekirdekle ölçülür (canlı sistemde 'k' ile bir kez kalibre edip sonra
açılışlarda öğrenmeden ölçmekle aynı durum).

Çıktı: bulunan hata sayısı, beklenenle farkı, ilk GOOD/NOT GOOD ve ilk sayım anı, kare başına işlem
süresi (ortalama / %95), bu bilgisayarda ulaşılabilecek en yüksek işlem hızı, bellek.
Not: süreler bu bilgisayara aittir; Pi 4'te 3-5 kat daha yavaş olur (Pi'de de çalıştırılabilir).
"""
import argparse
import pickle
from collections import deque
import os
import random
import resource
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cekirdek  # noqa: E402
import cekirdek_ms  # noqa: E402
from ayarlar import KALIBRASYON_SURE_S  # noqa: E402


def kareler_oku(yol, fps):
    cap = cv2.VideoCapture(yol)
    if not cap.isOpened():
        sys.exit(f"Video açılamadı: {yol}")
    i = 0
    while True:
        ok, k = cap.read()
        if not ok:
            break
        yield i / fps, k
        i += 1


def kalibre_et(yol, fps):
    kal = cekirdek.Kalibrator()
    for t, k in kareler_oku(yol, fps):
        kal.ekle(k, t)
        if kal.bitti:
            if kal.sonuc:
                kal.sonuc["kare_boyu"] = tuple(k.shape)
            break
    return kal


def _yol(m):
    """Mesaj yolundaki gibi: paketle / aç (mesaja girmeyen bir nesne kalırsa burada hata verir)."""
    return pickle.loads(pickle.dumps(m, protocol=pickle.HIGHEST_PROTOCOL))


def calistir(yol, kal, fps, dusur, tohum, foto_klasor=None, sessiz=False):
    random.seed(tohum)
    g = cekirdek_ms.GoruntuCekirdek(kal, foto_klasor)       # görüntü işleme servisi
    tk = cekirdek_ms.TakipCekirdek(kal)                      # hata takip servisi
    izin_yolda = deque([True, True])                         # takip -> görüntü mesajı 2 kare gecikmeli
    sureler, ilk_durum, ilk_sayi, n = [], None, None, 0
    for t, k in kareler_oku(yol, fps):
        if random.random() < dusur:
            continue
        n += 1
        b = time.perf_counter()
        g.arama_izni = izin_yolda.popleft()
        m = _yol(g.olc(k, t, goruntu_iste=(n % 2 == 0)))
        veri = tk.olcum_isle(m)
        izin_yolda.append(tk.arama_izni())
        for istek in tk.foto_istekleri:
            g.foto_kaydet(_yol(istek))
        tk.foto_istekleri = []
        sureler.append(time.perf_counter() - b)
        if ilk_durum is None and veri.get("durum") in ("GOOD", "NOT GOOD"):
            ilk_durum = t
        if ilk_sayi is None and veri.get("hata_sayisi"):
            ilk_sayi = t
        for c in (g, tk):
            while c.olay and not sessiz:
                print("   ", c.olay.popleft())
            if sessiz:
                c.olay.clear()
    time.sleep(0.5)                                          # fotoğraf iş parçacığı bitirsin
    return tk, np.array(sureler), ilk_durum, ilk_sayi


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--beklenen", type=int, default=None, help="gözle sayılan hata sayısı")
    ap.add_argument("--dusur", type=float, default=0.1, help="atlanacak kare oranı (Pi'yi taklit)")
    ap.add_argument("--fps", type=float, default=30.0, help="videonun gerçek kare hızı")
    ap.add_argument("--tekrar", type=int, default=1)
    ap.add_argument("--kalibrasyon", default=None, help="hazır kalibrasyon dosyası (.pkl)")
    ap.add_argument("--foto", action="store_true", help="hata fotoğraflarını kaydet")
    a = ap.parse_args()

    if a.kalibrasyon:
        kal = cekirdek.kalibrasyon_yukle(a.kalibrasyon)
        if kal is None:
            sys.exit("Kalibrasyon dosyası okunamadı.")
    else:
        print(f"Kalibrasyon videonun başından yapılıyor (~{KALIBRASYON_SURE_S + 2} s video)...")
        k = kalibre_et(a.video, a.fps)
        if not k.sonuc:
            sys.exit(f"Kalibrasyon başarısız: {k.hata or k.mesaj}")
        kal = k.sonuc
        print("   ", k.mesaj)

    sonuclar = []
    for i in range(a.tekrar):
        foto = os.path.join(os.path.dirname(os.path.abspath(a.video)), "hata_fotograflari",
                            time.strftime("%Y-%m-%d_%H-%M-%S") + f"_test{i + 1}") if a.foto else None
        print(f"\n--- Çalıştırma {i + 1}/{a.tekrar} (kare atlama %{a.dusur * 100:.0f}) ---")
        c, sure, ilk_durum, ilk_sayi = calistir(a.video, kal, a.fps, a.dusur, 3 + i, foto, sessiz=a.tekrar > 1)
        bulunan = c.takip.onayli if c.hazir else 0
        sonuclar.append(bulunan)
        for s in c.ozet():
            print("   ", s)
        print(f"    İlk GOOD/NOT GOOD : {ilk_durum:.2f} s" if ilk_durum is not None else
              "    İlk GOOD/NOT GOOD : hiç")
        print(f"    İlk sayım         : {ilk_sayi:.2f} s" if ilk_sayi is not None else "    İlk sayım : hiç")
        print(f"    İşlem süresi      : ortalama {sure.mean() * 1000:.1f} ms, %95 {np.percentile(sure, 95) * 1000:.1f} ms"
              f"  -> bu bilgisayarda en fazla {1 / sure.mean():.0f} kare/s")
    print("\n" + "=" * 60)
    print(f"BULUNAN HATA        : {sonuclar}")
    if a.beklenen is not None:
        dogru = sum(1 for s in sonuclar if s == a.beklenen)
        print(f"BEKLENEN            : {a.beklenen}  -> {dogru}/{len(sonuclar)} çalıştırma doğru, "
              f"farklar {[s - a.beklenen for s in sonuclar]}")
    print(f"Bellek (en yüksek)  : {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f} MB")
    print("=" * 60)


if __name__ == "__main__":
    main()
