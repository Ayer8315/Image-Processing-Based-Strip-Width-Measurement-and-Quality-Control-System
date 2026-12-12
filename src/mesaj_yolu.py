#!/usr/bin/env python3
"""
MESAJ YOLU (aracı / broker) - servislerin birbiriyle haberleştiği merkez.

Mikroservis yapısı:
  - Her servis AYRI bir programdır (ayrı process, ayrı çekirdekte çalışabilir).
  - Servisler birbirini doğrudan çağırmaz; "konu"lu mesajlar yayınlar (publish),
    ilgilendiği konulara abone olur (subscribe). Mesajları bu aracı dağıtır.
  - Büyük görüntüler mesajla taşınmaz: kamera servisi kareleri PAYLAŞILAN BELLEĞE
    yazar, mesajla sadece "şu yuvada yeni kare var" der (hızlı ve hafif).

Tek başına çalıştırma (aracıyı başlatır):  python3 mesaj_yolu.py
Diğer servisler bu dosyadaki Baglanti ve KareAlani sınıflarını kullanır.
"""
import pickle
import queue
import sys
import threading
import time
from multiprocessing import shared_memory
from multiprocessing.connection import Client, Listener

import numpy as np

from ayarlar import ARACI_ADRES, ARACI_ANAHTAR, KARE_YUVA

KARE_BELLEK_ADI = "serit_kareler_" + str(ARACI_ADRES[1])


# ------------------------- ARACI (broker) -------------------------
def araci_calistir():
    """Bağlanan servislerin mesajlarını, o konuya abone olan servislere iletir."""
    try:
        dinleyici = Listener(ARACI_ADRES, authkey=ARACI_ANAHTAR)
    except OSError:
        sys.exit(f"Aracı başlatılamadı: {ARACI_ADRES} adresi kullanımda (aracı zaten çalışıyor olabilir).")
    istemciler = []
    kilit = threading.Lock()
    print(f"[aracı] Mesaj yolu hazır: {ARACI_ADRES[0]}:{ARACI_ADRES[1]}", flush=True)

    def gonderici(ist):
        while True:
            m = ist["kuyruk"].get()
            if m is None:
                break
            try:
                ist["conn"].send_bytes(m)
            except (OSError, EOFError):
                break

    def okuyucu(ist):
        try:
            while True:
                ham = ist["conn"].recv_bytes()
                konu = ham[:ham.index(b"\0")].decode()
                if konu == "_abone":
                    bilgi = pickle.loads(ham[len(konu) + 1:])
                    ist["ad"], ist["konular"] = bilgi["ad"], set(bilgi["konular"])
                    print(f"[aracı] '{ist['ad']}' bağlandı, dinlediği konular: "
                          f"{', '.join(sorted(ist['konular']))}", flush=True)
                    continue
                with kilit:
                    hedefler = [i for i in istemciler
                                if i is not ist and (konu in i["konular"] or "*" in i["konular"])]
                for h in hedefler:
                    try:
                        h["kuyruk"].put_nowait(ham)
                    except queue.Full:          # yavaş servis: eski mesajı at, yenisini koy
                        h["atilan"] += 1
        except (OSError, EOFError):
            pass
        finally:
            with kilit:
                if ist in istemciler:
                    istemciler.remove(ist)
            ist["kuyruk"].put(None)
            if ist["ad"]:
                print(f"[aracı] '{ist['ad']}' ayrıldı.", flush=True)

    while True:
        try:
            conn = dinleyici.accept()
        except (OSError, EOFError):
            continue
        ist = {"conn": conn, "ad": "", "konular": set(), "kuyruk": queue.Queue(maxsize=400), "atilan": 0}
        with kilit:
            istemciler.append(ist)
        threading.Thread(target=gonderici, args=(ist,), daemon=True).start()
        threading.Thread(target=okuyucu, args=(ist,), daemon=True).start()


# ------------------------- SERVİSLERİN KULLANDIĞI BAĞLANTI -------------------------
class Baglanti:
    """Bir servisin mesaj yoluna bağlantısı.
    yayinla(konu, veri) : mesaj gönderir
    al(zaman_asimi)     : sıradaki mesajı (konu, veri) döndürür, yoksa (None, None)
    hepsini_al()        : bekleyen tüm mesajları liste olarak döndürür
    Her servis otomatik olarak 'kapat' konusunu da dinler."""

    def __init__(self, ad, konular, bekle_sn=20):
        self.ad = ad
        bas = time.time()
        while True:
            try:
                self.conn = Client(ARACI_ADRES, authkey=ARACI_ANAHTAR)
                break
            except (ConnectionRefusedError, OSError):
                if time.time() - bas > bekle_sn:
                    sys.exit(f"[{ad}] Mesaj yoluna bağlanılamadı. Önce 'python3 mesaj_yolu.py' çalıştır "
                             f"(veya hepsini 'python3 baslat.py' ile başlat).")
                time.sleep(0.3)
        self.kilit = threading.Lock()
        self.gelen = queue.Queue()
        self.acik = True
        self._gonder("_abone", {"ad": ad, "konular": list(konular) + ["kapat"]})
        threading.Thread(target=self._oku, daemon=True).start()

    def _gonder(self, konu, veri):
        ham = konu.encode() + b"\0" + pickle.dumps(veri, protocol=pickle.HIGHEST_PROTOCOL)
        with self.kilit:
            self.conn.send_bytes(ham)

    def yayinla(self, konu, veri=None):
        if not self.acik:
            return
        try:
            self._gonder(konu, veri)
        except (OSError, EOFError, BrokenPipeError):
            self.acik = False

    def _oku(self):
        try:
            while True:
                ham = self.conn.recv_bytes()
                i = ham.index(b"\0")
                self.gelen.put((ham[:i].decode(), pickle.loads(ham[i + 1:])))
        except (OSError, EOFError):
            self.acik = False
            self.gelen.put(("kapat", {"neden": "mesaj yolu kapandı"}))

    def al(self, zaman_asimi=None):
        try:
            return self.gelen.get(timeout=zaman_asimi)
        except queue.Empty:
            return None, None

    def hepsini_al(self):
        liste = []
        while True:
            try:
                liste.append(self.gelen.get_nowait())
            except queue.Empty:
                return liste

    def kapat(self):
        self.acik = False
        try:
            self.conn.close()
        except OSError:
            pass


# ------------------------- PAYLAŞILAN BELLEK (kareler) -------------------------
class KareAlani:
    """Kameradan gelen kareler için halka tampon (KARE_YUVA kadar yuva), paylaşılan bellekte.
    Kamera servisi oluşturur ve yazar, görüntü işleme servisi bağlanır ve okur.
    Her yuvanın başında kare numarası tutulur (seqlock): okuma sırasında kamera aynı yuvaya
    yazdıysa okuyan bunu anlar ve o kareyi atar (yarım/karışık kare asla işlenmez)."""

    def __init__(self, sekil, olustur=False):
        self.sekil = (KARE_YUVA,) + tuple(sekil)
        bas = 8 * KARE_YUVA
        boyut = bas + int(np.prod(self.sekil))
        self.olusturan = olustur
        if olustur:
            try:                                   # önceki çalıştırmadan kalan alanı temizle
                eski = shared_memory.SharedMemory(name=KARE_BELLEK_ADI)
                eski.close()
                eski.unlink()
            except FileNotFoundError:
                pass
            self.shm = shared_memory.SharedMemory(name=KARE_BELLEK_ADI, create=True, size=boyut)
        else:
            try:
                self.shm = shared_memory.SharedMemory(name=KARE_BELLEK_ADI, track=False)   # Python 3.13+
            except TypeError:
                self.shm = shared_memory.SharedMemory(name=KARE_BELLEK_ADI)
                try:   # okuyan servis kapanınca alanı silmesin (Python 3.12 ve öncesi)
                    from multiprocessing import resource_tracker
                    resource_tracker.unregister(self.shm._name, "shared_memory")
                except Exception:
                    pass
        self.no = np.ndarray((KARE_YUVA,), dtype=np.int64, buffer=self.shm.buf)
        self.dizi = np.ndarray(self.sekil, dtype=np.uint8, buffer=self.shm.buf, offset=bas)
        if olustur:
            self.no[:] = 0

    def yaz(self, yuva, kare, no):
        self.no[yuva] = -1                         # yazılıyor
        np.copyto(self.dizi[yuva], kare)
        self.no[yuva] = no

    def oku(self, yuva, no):
        """no numaralı kareyi kopyalar; kamera o yuvaya yenisini yazdıysa None."""
        if int(self.no[yuva]) != no:
            return None
        kare = self.dizi[yuva].copy()
        return kare if int(self.no[yuva]) == no else None

    def kapat(self):
        del self.dizi, self.no
        self.shm.close()
        if self.olusturan:
            try:
                self.shm.unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    try:
        araci_calistir()
    except KeyboardInterrupt:
        print("[aracı] kapatıldı.")
