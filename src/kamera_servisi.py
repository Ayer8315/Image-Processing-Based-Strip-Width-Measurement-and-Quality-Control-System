#!/usr/bin/env python3
"""
1) KAMERA SERVİSİ - kameradan sürekli kare alır.

  Yayınlar: kare  {no, yuva, t (çekim anı), t_al (alınma anı)}   -> görüntü işleme servisi
            nabiz {ad, pid, fps}                                  -> arayüz (bekçi)
            video_bitti                                           -> baslat (video ile denemede)
  Dinler  : komut (o / l odak, i / k pozlama)

  - Kare mesajla TAŞINMAZ: paylaşılan bellekteki halka tampona (KARE_YUVA yuva) yazılır, mesajda
    sadece "şu yuvada şu numaralı kare var" denir. Kopyalama yok, ağ yükü yok.
  - Kameranın kendi zaman damgası (V4L2) kullanılır; Pi yavaşlasa da zamanlar kaymaz.
  - Kamera koparsa kendini yeniden açmayı dener (1 s aralıkla); diğer servisler çalışmaya devam eder.
"""
import json
import os
import signal
import time

import cv2
import numpy as np

import serit_lib as lib
from ayarlar import (KAYNAK, KAMERA_GENISLIK, KAMERA_YUKSEKLIK, KAMERA_FPS, ODAK, POZLAMA, KLASOR,
                     ODAK_ADIM, POZLAMA_ADIM, KARE_YUVA, VIDEO_FPS)
from mesaj_yolu import Baglanti, KareAlani

SEKIL = (KAMERA_YUKSEKLIK, KAMERA_GENISLIK, 3)
AYAR_DOSYASI = os.path.join(KLASOR, "kamera_ayar.json")   # o/l/i/k ile yapılan son ayar (açılışta yüklenir)


def ayar_yukle():
    try:
        with open(AYAR_DOSYASI) as f:
            a = json.load(f)
        return int(a["odak"]), int(a["pozlama"])
    except (OSError, ValueError, KeyError):
        return ODAK, POZLAMA


def ayar_kaydet(odak, pozlama):
    try:
        with open(AYAR_DOSYASI, "w") as f:
            json.dump({"odak": odak, "pozlama": pozlama}, f)
    except OSError:
        pass


def _ac(kaynak):
    if isinstance(kaynak, int):
        cap = cv2.VideoCapture(kaynak, cv2.CAP_V4L2)
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))   # 1280x720@30 için MJPG şart
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, KAMERA_GENISLIK)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, KAMERA_YUKSEKLIK)
        cap.set(cv2.CAP_PROP_FPS, KAMERA_FPS)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    else:
        yol = kaynak if os.path.isabs(kaynak) else os.path.join(KLASOR, kaynak)
        cap = cv2.VideoCapture(yol)
    return cap if cap.isOpened() else None


def main():
    # Pi: 5 servis 4 çekirdeği paylaşıyor; OpenCV her servise 4 iş parçacığı açarsa birbirini boğar
    cv2.setNumThreads(1)
    signal.signal(signal.SIGINT, signal.SIG_IGN)     # Ctrl+C'yi baslat.py yönetir ("kapat" mesajı gelir)
    bag = Baglanti("kamera", ["komut"])
    alan = KareAlani(SEKIL, olustur=True)
    kaynak = KAYNAK
    canli = isinstance(kaynak, int)
    cihaz = f"/dev/video{kaynak}" if canli else None
    odak, pozlama = ayar_yukle()       # son kullanılan odak / pozlama (kalibrasyon bu ayarla yapıldı)
    cap, no, hata_sayac = None, 0, 0
    donanim, damgalar = None, []
    video_fps, video_bas, video_n = 30.0, None, 0
    son_nabiz, nabiz_no = 0.0, 0
    print(f"[kamera] Başladı ({'kamera ' + cihaz if canli else 'video ' + str(kaynak)})", flush=True)
    calisiyor = True
    while calisiyor:
        simdi = time.monotonic()
        if simdi - son_nabiz >= 0.5:
            bag.yayinla("nabiz", {"ad": "kamera", "pid": os.getpid(),
                                  "fps": (no - nabiz_no) / (simdi - son_nabiz) if son_nabiz else 0.0})
            son_nabiz, nabiz_no = simdi, no
        for konu, veri in bag.hepsini_al():
            if konu == "kapat":
                calisiyor = False
            elif konu == "komut" and canli:
                tus = veri.get("tus")
                if tus in ("o", "l"):
                    odak = int(np.clip(odak + (ODAK_ADIM if tus == "o" else -ODAK_ADIM), 0, 250))
                    lib.v4l2(cihaz, f"focus_absolute={odak}")
                    print(f"[kamera] Odak {odak}", flush=True)
                    ayar_kaydet(odak, pozlama)
                elif tus in ("i", "k"):
                    pozlama = int(np.clip(pozlama + (POZLAMA_ADIM if tus == "i" else -POZLAMA_ADIM), 3, 2047))
                    print(f"[kamera] Pozlama {pozlama} (kamerada: {lib.pozlama_ayarla(cihaz, pozlama)}) "
                          f"- değiştirdiysen 'c' ile yeniden kalibre et", flush=True)
                    ayar_kaydet(odak, pozlama)
        if not calisiyor or not bag.acik:
            break
        if cap is None:
            cap = _ac(kaynak)
            if cap is None:
                print("[kamera] Kamera açılamadı, 1 s sonra tekrar denenecek...", flush=True)
                time.sleep(1.0)
                continue
            if canli:
                lib.kamera_ayarla(cihaz, odak, pozlama)
            else:
                video_fps = VIDEO_FPS or cap.get(cv2.CAP_PROP_FPS) or 30.0
                video_bas, video_n = time.monotonic(), 0
            hata_sayac = 0
        ok, kare = cap.read()
        t_al = time.monotonic()
        if not ok:
            if not canli:
                print("[kamera] Video bitti.", flush=True)
                bag.yayinla("video_bitti", {"kare": no})
                break
            hata_sayac += 1
            if hata_sayac >= 10:                  # kamera koptu: kapat, yeniden açmayı dene
                print("[kamera] Kare alınamıyor: kamera yeniden açılıyor...", flush=True)
                cap.release()
                cap = None
                time.sleep(1.0)
            continue
        hata_sayac = 0
        if canli:                                   # kameranın kendi zaman damgası (varsa)
            damga = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
            if donanim is None:
                damgalar.append(damga)
                if len(damgalar) >= 10:
                    f = np.diff(damgalar)
                    donanim = bool(np.all(np.array(damgalar) > 0) and np.all(f > 0.005) and np.median(f) < 0.2)
                    print("[kamera] Zaman: " + ("kameranın kendi zaman damgası" if donanim else "Pi saati"),
                          flush=True)
            t_kare = damga if donanim else t_al
        else:                                       # video: gerçek hızında oynat
            video_n += 1
            t_kare = video_n / video_fps
            bekle = video_bas + video_n / video_fps - time.monotonic()
            if bekle > 0:
                time.sleep(bekle)
        if kare.shape != SEKIL:
            kare = cv2.resize(kare, (SEKIL[1], SEKIL[0]))
        no += 1
        yuva = no % KARE_YUVA
        alan.yaz(yuva, kare, no)
        bag.yayinla("kare", {"no": no, "yuva": yuva, "t": t_kare, "t_al": t_al, "oturum": os.getpid()})
    if cap is not None:
        cap.release()
    bag.kapat()
    time.sleep(0.5)                                 # okuyan servis son kareyi bitirsin
    alan.kapat()
    print("[kamera] Kapandı.", flush=True)


if __name__ == "__main__":
    main()
