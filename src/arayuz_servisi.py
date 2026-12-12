#!/usr/bin/env python3
"""
4) ARAYÜZ SERVİSİ - kamera görüntüsü, sayaç, GOOD / NOT GOOD göstergeleri.

  Dinler  : ekran   (takip)    -> durum, hata sayısı, genişlik, hız, hata kutuları (kare zamanıyla)
            goruntu (işleme)   -> şeridin görüntüsü (en fazla ARAYUZ_FPS kez/s)
            nabiz   (hepsi)    -> bekçi: hangi servis yaşıyor, metrikler
  Yayınlar: komut   -> c kalibrasyon, r sıfırla (işleme + takip), o/l/i/k odak/pozlama (kamera)
            arayuz_kapat -> q / ESC basıldı (baslat.py bütün sistemi kapatır)

  - Sabit hızda (ARAYUZ_FPS) çizer; hiçbir servisi beklemez. Yeni mesaj yoksa son görüntüyü çizer,
    tuşlar her zaman çalışır. Bir servis susarsa ekranda uyarı çıkar (donma yok).
  - Görüntünün üzerindeki kutular, AYNI karenin takip sonucundan alınır (kare zamanı ile eşlenir).
  - Her 2 saniyede metrik.csv: kamera / işlem hızı, işlem süresi, gecikme, atlanan kare, CPU, RAM, sıcaklık.
"""
import os
import signal
import time

import cv2
from collections import OrderedDict

import ekran as ekran_modulu
from ayarlar import (ARAYUZ_FPS, KAMERA_ZAMAN_ASIMI_S, ISLEM_ZAMAN_ASIMI_S, METRIK_DOSYASI, ALT_SINIR_MM,
                     UST_SINIR_MM)
from mesaj_yolu import Baglanti


class SurecIzleyici:
    """/proc'tan servislerin CPU (%) ve RAM (MB) kullanımı."""

    def __init__(self):
        self.onceki = {}
        self.sayfa = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
        self.hz = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100

    def olc(self, pid):
        try:
            with open(f"/proc/{pid}/stat") as f:
                alan = f.read().rsplit(")", 1)[1].split()
            cpu = (int(alan[11]) + int(alan[12])) / self.hz
            with open(f"/proc/{pid}/statm") as f:
                rss = int(f.read().split()[1]) * self.sayfa / 1e6
        except (OSError, IndexError, ValueError):
            return None, None
        t = time.monotonic()
        o = self.onceki.get(pid)
        self.onceki[pid] = (t, cpu)
        yuzde = 100 * (cpu - o[1]) / (t - o[0]) if o and t > o[0] else None
        return yuzde, rss


def sicaklik():
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return int(f.read()) / 1000
    except (OSError, ValueError):
        return None


def main():
    # Pi: 5 servis 4 çekirdeği paylaşıyor; OpenCV her servise 4 iş parçacığı açarsa birbirini boğar
    cv2.setNumThreads(1)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    bag = Baglanti("arayuz", ["ekran", "goruntu", "nabiz"])
    ekran_modulu.AYRI_ISLEM = False             # bu servis zaten sadece arayüz
    ekran = ekran_modulu.Ekran(alt_sinir=ALT_SINIR_MM, ust_sinir=UST_SINIR_MM)
    izleyici = SurecIzleyici()
    veri = {"durum": "OGRENME", "mesaj": "Servisler bekleniyor..."}
    son_goruntu = {}
    kutu_gecmisi = OrderedDict()                # kare zamanı -> o karenin hata kutuları
    nabiz = {}                                  # servis adı -> (son zaman, mesaj)
    basla = time.monotonic()
    son_metrik = 0.0
    baslik = ("zaman,durum,hata_sayisi,kamera_fps,islem_fps,islem_ms,islem_ms_95,gecikme_ms,atlanan_oran,"
              "takip_ms,cpu_kamera,cpu_isleme,cpu_takip,cpu_arayuz,cpu_araci,ram_mb_toplam,sicaklik_c\n")
    try:
        with open(METRIK_DOSYASI) as f:
            eski_baslik = f.readline()
    except OSError:
        eski_baslik = None
    if eski_baslik is not None and eski_baslik != baslik:      # eski sürümün dosyası: kenara al
        os.replace(METRIK_DOSYASI, METRIK_DOSYASI.replace(".csv", "_eski.csv"))
        eski_baslik = None
    metrik_f = open(METRIK_DOSYASI, "a", buffering=1)
    if eski_baslik is None:
        metrik_f.write(baslik)
    metrik_f.write(f"# --- yeni çalıştırma {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
    print("[arayüz] Başladı. Tuşlar: q çıkış | c kalibrasyon | r sıfırla | o/l odak | i/k pozlama", flush=True)
    araci_pid = int(os.environ.get("SERIT_ARACI_PID", "0")) or None
    calisiyor = True
    while calisiyor:
        dongu_bas = time.monotonic()
        # 1) gelen mesajlar (hepsi hemen; en yenisi geçerli)
        for konu, m in bag.hepsini_al():
            if konu == "kapat":
                calisiyor = False
            elif konu == "nabiz":
                nabiz[m["ad"]] = (time.monotonic(), m)
            elif konu == "ekran":
                veri = m
                if "kutular" in m:
                    kutu_gecmisi[m["t"]] = m["kutular"]
                    while len(kutu_gecmisi) > 30:
                        kutu_gecmisi.popitem(last=False)
            elif konu == "goruntu":
                son_goruntu = m
        if not calisiyor:
            break
        goster = {k: v for k, v in veri.items() if v is not None and k != "kutular"}
        if son_goruntu.get("goruntu") is not None:
            goster["goruntu"] = son_goruntu["goruntu"]
            if son_goruntu.get("olcum_cizgi") is not None:
                goster["olcum_cizgi"] = son_goruntu["olcum_cizgi"]
            goster["kutular"] = kutu_gecmisi.get(son_goruntu.get("t"), [])
        im = nabiz.get("isleme", (0, {}))[1].get("metrik", {})
        goster["fps"] = im.get("kare_hizi", 0.0)

        # 2) bekçi: servisler yaşıyor mu? (baslat.py ölen servisi yeniden başlatır)
        simdi = time.monotonic()
        ilk = simdi - basla < 5
        def sustu(ad, sure):
            return simdi - nabiz.get(ad, (basla, None))[0] > sure
        if sustu("kamera", KAMERA_ZAMAN_ASIMI_S + (5 if ilk else 0)):
            goster.update(durum="OGRENME", mesaj="KAMERA SERVİSİ YANIT VERMİYOR - bağlantıyı kontrol et")
        elif sustu("isleme", ISLEM_ZAMAN_ASIMI_S + (5 if ilk else 0)):
            goster.update(durum="OGRENME", mesaj="GÖRÜNTÜ İŞLEME SERVİSİ YANIT VERMİYOR - yeniden başlatılıyor")
        elif sustu("takip", ISLEM_ZAMAN_ASIMI_S + (5 if ilk else 0)):
            goster.update(durum="OGRENME", mesaj="HATA TAKİP SERVİSİ YANIT VERMİYOR - yeniden başlatılıyor")

        # 3) çiz ve tuş
        try:
            tus = ekran.guncelle(goster)
        except Exception as e:                      # çizim hatası arayüzü durdurmasın
            print(f"[arayüz] Çizim hatası (bu kare atlandı): {e}", flush=True)
            tus = -1
        if tus != -1:
            ch = chr(tus & 0xFF).lower() if 0 <= (tus & 0xFF) < 128 else ""
            if tus == 27 or ch == "q":
                bag.yayinla("arayuz_kapat", {})
            elif ch in ("c", "r", "o", "l", "i", "k"):
                bag.yayinla("komut", {"tus": ch})

        # 4) metrikler (2 s'de bir)
        if simdi - son_metrik >= 2.0:
            km = nabiz.get("kamera", (0, {}))[1]
            cpu, ram = [], 0.0
            pidler = [nabiz.get(a, (0, {}))[1].get("pid") for a in ("kamera", "isleme", "takip")]
            for pid in pidler + [os.getpid(), araci_pid]:
                y, r = izleyici.olc(pid) if pid else (None, None)
                cpu.append("" if y is None else f"{y:.0f}")
                ram += r or 0
            sc = sicaklik()
            metrik_f.write(f"{time.strftime('%H:%M:%S')},{veri.get('durum')},{veri.get('hata_sayisi')},"
                           f"{km.get('fps', 0):.1f},{im.get('kare_hizi', 0):.1f},{im.get('islem_ms', 0):.1f},"
                           f"{im.get('islem_ms_95', 0):.1f},{im.get('gecikme_ms', 0):.0f},"
                           f"{im.get('atlanan_oran', 0):.2f},"
                           f"{nabiz.get('takip', (0, {}))[1].get('islem_ms', 0):.1f},{','.join(cpu)},{ram:.0f},"
                           f"{'' if sc is None else f'{sc:.0f}'}\n")
            son_metrik = simdi

        # 5) arayüz hızı sabit
        kalan = 1.0 / ARAYUZ_FPS - (time.monotonic() - dongu_bas)
        if kalan > 0:
            time.sleep(kalan)
    ekran.kapat()
    metrik_f.close()
    bag.kapat()
    print(f"[arayüz] Kapandı. Metrikler: {METRIK_DOSYASI}", flush=True)


if __name__ == "__main__":
    main()
