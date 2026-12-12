#!/usr/bin/env python3
"""
BAŞLAT - mikroservis sistemini çalıştırır (SÜRÜM 14 MS).

  Mesaj yolu (aracı) + 4 bağımsız servis, her biri AYRI bir program (ayrı süreç, ayrı çekirdek):

     kamera_servisi --kare (no/yuva)--> isleme_servisi --olcum--> takip_servisi --ekran--> arayuz_servisi
          |   (kare görüntüsü PAYLAŞILAN BELLEKTE)  |  <--takip_durum / foto_iste--      |
          |                                         +-----------goruntu---------------->|
          +<-------------------------------- komut (tuşlar) ----------------------------+

  - Servisler birbirini doğrudan çağırmaz; konulu mesajlarla haberleşir (mesaj_yolu.py).
    Büyük veri (kamera karesi) mesajla değil paylaşılan bellekle taşınır.
  - Bir servis çökerse bu program onu YENİDEN BAŞLATIR; diğerleri çalışmaya devam eder
    (ör. görüntü işleme çökse sayım takip servisinde korunur).
  - q / ESC (arayüz) ya da Ctrl+C: bütün servislere "kapat" gönderilir, takip servisi özeti yazar.

Kullanım (Pi'de):  python3 baslat.py        (ya da: bash calistir.sh)
Tek tek de çalıştırılabilir (her biri ayrı terminalde):
  python3 mesaj_yolu.py ; python3 kamera_servisi.py ; python3 isleme_servisi.py ;
  python3 takip_servisi.py ; python3 arayuz_servisi.py
"""
import os
import signal
import subprocess
import sys
import time

KLASOR = os.path.dirname(os.path.abspath(__file__))
SERVISLER = ["takip_servisi.py", "isleme_servisi.py", "arayuz_servisi.py", "kamera_servisi.py"]


def baslat(dosya, env=None):
    # start_new_session: terminaldeki Ctrl+C servislere doğrudan gitmez; kapanışı bu program yönetir
    return subprocess.Popen([sys.executable, os.path.join(KLASOR, dosya)], cwd=KLASOR, env=env,
                            start_new_session=True)


def main():
    signal.signal(signal.SIGINT, signal.SIG_IGN)       # Ctrl+C'yi aşağıda kendimiz yakalıyoruz
    araci = baslat("mesaj_yolu.py")
    time.sleep(0.5)
    if araci.poll() is not None:
        sys.exit("Mesaj yolu başlatılamadı (port kullanımda olabilir).")
    from mesaj_yolu import Baglanti
    bag = Baglanti("baslat", ["arayuz_kapat", "video_bitti"])
    env = dict(os.environ, SERIT_ARACI_PID=str(araci.pid),
               OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")   # numpy de çekirdekleri kapışmasın
    surecler = {}
    for s in SERVISLER:
        surecler[s] = baslat(s, env)
        time.sleep(0.2)
    print("[baslat] Sistem çalışıyor. Çıkış: arayüzde q / ESC ya da Ctrl+C", flush=True)

    kapat_neden = None
    signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        while kapat_neden is None:
            konu, _ = bag.al(0.5)
            if konu == "arayuz_kapat":
                kapat_neden = "arayüzden çıkış"
            elif konu == "video_bitti":
                time.sleep(1.5)                     # son ölçümler takip servisine ulaşsın
                kapat_neden = "video bitti"
            elif konu == "kapat":
                kapat_neden = "mesaj yolu kapandı"
            for s, p in surecler.items():           # bekçi: ölen servisi yeniden başlat
                if p.poll() is not None and kapat_neden is None:
                    if s == "kamera_servisi.py" and p.returncode == 0:
                        continue                    # video bitti, video_bitti mesajı gelecek
                    print(f"[baslat] {s} durdu (kod {p.returncode}): yeniden başlatılıyor.", flush=True)
                    surecler[s] = baslat(s, env)
    except KeyboardInterrupt:
        kapat_neden = "Ctrl+C"
    signal.signal(signal.SIGINT, signal.SIG_IGN)        # kapanış yarıda kesilmesin
    print(f"[baslat] Kapanıyor ({kapat_neden})...", flush=True)
    bag.yayinla("kapat", {"neden": kapat_neden})
    for s, p in surecler.items():
        try:
            p.wait(timeout=8)
        except subprocess.TimeoutExpired:
            p.terminate()
    bag.kapat()
    araci.terminate()
    araci.wait(timeout=3)
    print("[baslat] Kapandı.", flush=True)


if __name__ == "__main__":
    main()
