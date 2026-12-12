#!/usr/bin/env python3
"""
2) GÖRÜNTÜ İŞLEME SERVİSİ - kareyi ölçer, hata (çentik / çapak) adaylarını bulur.

  Dinler  : kare          (kamera)   -> en YENİ kareyi alır, yetişemediği eskileri atlar
            takip_durum   (takip)    -> {arama_izni}: hız değişirken / kayış dururken hata aranmaz
            foto_iste     (takip)    -> yeni / daha derin görülen hatanın fotoğrafını kaydet
            komut         (arayüz)   -> c: kalibrasyon, r: sıfırla
  Yayınlar: olcum         -> takip servisi (küçük paket: genişlik, profil, hata adayları; görüntü YOK)
            goruntu       -> arayüz (en fazla ARAYUZ_FPS kez/s, şeridin kırpılmış görüntüsü)
            kalibrasyon_yeni -> takip servisi ('c' ile yeni kalibrasyon yapılınca)
            nabiz         -> arayüz (bekçi + metrikler)

  - Kare paylaşılan bellekten okunur (kopya mesajla gelmez). Kamera aynı yuvaya yenisini yazdıysa kare
    atılır; yarım kare asla işlenmez.
  - Bir karede beklenmeyen bir hata olursa servis ölmez: hata yazılır, sonraki kareye geçilir.
  - Kamera yeniden başlarsa zaman sürekli tutulur ve takip servisine "kesinti" bildirilir.
"""
import os
import signal
import time

import cv2
import traceback
from collections import deque

import numpy as np

import cekirdek
from cekirdek_ms import GoruntuCekirdek
from ayarlar import (KALIBRASYON_DOSYASI, ARAYUZ_FPS, FOTO_KAYDET, KLASOR, KAMERA_GENISLIK,
                     KAMERA_YUKSEKLIK)
from mesaj_yolu import Baglanti, KareAlani

SEKIL = (KAMERA_YUKSEKLIK, KAMERA_GENISLIK, 3)


def alana_baglan():
    """Kamera servisinin paylaşılan belleğine bağlan (kamera henüz açmadıysa bekle)."""
    for _ in range(100):
        try:
            return KareAlani(SEKIL)
        except FileNotFoundError:
            time.sleep(0.1)
    return None


def main():
    # Pi: 5 servis 4 çekirdeği paylaşıyor; OpenCV her servise 4 iş parçacığı açarsa birbirini boğar
    cv2.setNumThreads(2)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    bag = Baglanti("isleme", ["kare", "takip_durum", "foto_iste", "komut"])
    kal = cekirdek.kalibrasyon_yukle(KALIBRASYON_DOSYASI)
    foto = os.path.join(KLASOR, "hata_fotograflari", time.strftime("%Y-%m-%d_%H-%M-%S")) if FOTO_KAYDET else None
    c = GoruntuCekirdek(kal, foto)
    print("[işleme] Kalibrasyon yüklendi (" + kal["tarih"] + "): ölçüm ilk kareden başlıyor." if kal else
          "[işleme] KALİBRASYON YOK: kayış dönerken arayüzde 'c' tuşuna bas.", flush=True)
    if foto:
        print(f"[işleme] Hata fotoğrafları: {foto}", flush=True)
    alan, oturum = None, None
    son_no, son_gonderim, son_nabiz = 0, 0.0, 0.0
    sureler, gecikmeler = deque(maxlen=100), deque(maxlen=100)
    kare_sayisi, atlanan, olcum_bas = 0, 0, time.monotonic()
    zaman_ofset, son_t, son_t_al = 0.0, None, None
    calisiyor = True
    while calisiyor:
        konu, veri = bag.al(0.5)
        mesajlar = ([(konu, veri)] if konu else []) + bag.hepsini_al()
        en_yeni = None
        for konu, veri in mesajlar:
            if konu == "kapat":
                calisiyor = False
            elif konu == "kare":
                if en_yeni is not None:
                    atlanan += 1                    # yetişilemeyen kare: atla (gecikme birikmez)
                en_yeni = veri
            elif konu == "takip_durum":
                c.arama_izni = veri["arama_izni"]
            elif konu == "foto_iste":
                c.foto_kaydet(veri)
            elif konu == "komut":
                if veri.get("tus") == "c":
                    c.kalibrasyon_baslat()
                    print("[işleme] Kalibrasyon başladı: kayış sabit hızda dönsün, ışık ölçümdeki gibi olsun.",
                          flush=True)
                elif veri.get("tus") == "r":
                    c.sifirla_sayim()
        simdi = time.monotonic()
        if simdi - son_nabiz >= 0.5:
            gecen = max(simdi - olcum_bas, 1e-3)
            bag.yayinla("nabiz", {"ad": "isleme", "pid": os.getpid(), "metrik": {
                "islem_ms": 1000 * float(np.mean(sureler)) if sureler else 0.0,
                "islem_ms_95": 1000 * float(np.percentile(sureler, 95)) if sureler else 0.0,
                "gecikme_ms": 1000 * float(np.mean(gecikmeler)) if gecikmeler else 0.0,
                "kare_hizi": kare_sayisi / gecen, "atlanan_oran": atlanan / max(atlanan + kare_sayisi, 1)}})
            son_nabiz = simdi
            if simdi - olcum_bas > 10:              # metrik penceresi 10 s
                kare_sayisi, atlanan, olcum_bas = 0, 0, simdi
        if not calisiyor or en_yeni is None:
            continue

        # 1) kareyi paylaşılan bellekten al
        if en_yeni.get("oturum") != oturum:         # kamera servisi (yeniden) başladı: belleğe yeniden bağlan
            if alan is not None:
                alan.kapat()
            alan, oturum, son_no = alana_baglan(), en_yeni.get("oturum"), 0
            if alan is None:
                continue
        kare = alan.oku(en_yeni["yuva"], en_yeni["no"])
        if kare is None:
            atlanan += 1
            continue
        son_no = en_yeni["no"]
        t_kare, t_al = en_yeni["t"] + zaman_ofset, en_yeni["t_al"]
        kesinti = False
        if son_t is not None and t_kare <= son_t:   # kamera yeniden başladı: zamanı kesintisiz tut
            adim = max(t_al - son_t_al, 1 / 30)
            zaman_ofset += son_t + adim - t_kare
            t_kare = son_t + adim
            kesinti = True
            print("[işleme] Kamera yeniden bağlandı: sayılmış hatalar yeni turdakilerle hizalanacak.", flush=True)
        son_t, son_t_al = t_kare, t_al
        kare_sayisi += 1

        # 2) ölç
        b = time.monotonic()
        goruntu = b - son_gonderim >= 1.0 / ARAYUZ_FPS
        try:
            m = c.olc(kare, t_kare, goruntu_iste=goruntu)
        except Exception:
            print("[işleme] HATA (bu kare atlandı):\n" + traceback.format_exc(), flush=True)
            continue
        if kesinti:
            m["kesinti"] = True
        bitis = time.monotonic()
        sureler.append(bitis - b)
        gecikmeler.append(bitis - t_al)

        # 3) yayınla: ölçüm takip servisine, görüntü doğrudan arayüze (görüntü iki kez taşınmasın)
        g = None
        if m["tip"] == "bekle":
            g = {"t": t_kare, "goruntu": m["veri"].pop("goruntu", None)}
            if not goruntu:
                g = None
        elif "goruntu" in m:
            g = {"t": t_kare, "goruntu": m.pop("goruntu"), "olcum_cizgi": m.pop("olcum_cizgi")}
        bag.yayinla("olcum", m)
        if g is not None and g["goruntu"] is not None:
            bag.yayinla("goruntu", g)
            son_gonderim = bitis
        if getattr(c, "yeni_kalibrasyon", None):
            cekirdek.kalibrasyon_kaydet(KALIBRASYON_DOSYASI, c.yeni_kalibrasyon, kare.shape)
            print(f"[işleme] Kalibrasyon kaydedildi: {KALIBRASYON_DOSYASI}", flush=True)
            bag.yayinla("kalibrasyon_yeni", cekirdek.kalibrasyon_yukle(KALIBRASYON_DOSYASI))
            c.yeni_kalibrasyon = None
        while c.olay:
            print("[işleme]", c.olay.popleft(), flush=True)

    time.sleep(0.5)                                 # son fotoğraflar yazılsın
    bag.kapat()
    if alan is not None:
        alan.kapat()
    if foto:
        print(f"[işleme] Kapandı. Hata fotoğrafları: {foto}", flush=True)


if __name__ == "__main__":
    main()
