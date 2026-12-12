#!/usr/bin/env python3
"""
SERİT_LIB - görüntü işleme fonksiyonları (canli_hata_tespit8.py SÜRÜM 8 ile birebir aynı; hata bulma yöntemi değiştirilmedi).
Servisler bu dosyadaki fonksiyonları kullanır; ayarlar ayarlar.py'den okunur.
"""
import subprocess
import threading
import time
import warnings
from collections import deque

import cv2
import numpy as np

from ayarlar import *          # noqa: F401,F403  (bütün ayarlar tek yerden)

warnings.simplefilter("ignore")




# ------------------------- KAMERA AYARI (v4l2-ctl) -------------------------
def v4l2(cihaz, *ayarlar):
    """Terminaldeki v4l2-ctl komutunu programın içinden çalıştırır."""
    for ayar in ayarlar:
        try:
            r = subprocess.run(["v4l2-ctl", "-d", cihaz, "-c", ayar], capture_output=True, text=True)
            if r.returncode != 0:
                print(f"Uyarı: '{ayar}' ayarlanamadı: {r.stderr.strip()}")
        except FileNotFoundError:
            print("Uyarı: v4l2-ctl bulunamadı (sudo apt install v4l-utils).")
            return


def v4l2_oku(cihaz, ad):
    """Kameradaki bir ayarın GERÇEK değerini okur (ayarlandı mı diye kontrol için)."""
    try:
        r = subprocess.run(["v4l2-ctl", "-d", cihaz, "-C", ad], capture_output=True, text=True)
        return int(r.stdout.split(":")[1].split()[0])
    except Exception:
        return None


def pozlama_ayarla(cihaz, pozlama):
    """Pozlamayı ayarlar. Bu C920 pozlama süresini ancak 'manuel mod' ile AYNI komutta
    gönderilirse kabul ediyor (ayrı gönderilince 'Permission denied' veriyordu)."""
    v4l2(cihaz, f"auto_exposure=1,exposure_time_absolute={pozlama}")
    gercek = v4l2_oku(cihaz, "exposure_time_absolute")
    if gercek is not None and gercek != pozlama:
        print(f"UYARI: pozlama {pozlama} istendi ama kamerada {gercek}!")
    return gercek


def kamera_ayarla(cihaz, odak, pozlama):
    """Otomatik ayarları kapatır, sabit odak ve pozlama verir."""
    v4l2(cihaz, "focus_automatic_continuous=0", "white_balance_automatic=0",
         "exposure_dynamic_framerate=0", "power_line_frequency=1")
    v4l2(cihaz, "white_balance_temperature=5000", "gain=0")
    v4l2(cihaz, f"focus_automatic_continuous=0,focus_absolute={odak}")
    gercek = pozlama_ayarla(cihaz, pozlama)
    print(f"Kamera ayarlandı: odak={odak}, pozlama={pozlama} (kamerada okunan pozlama: {gercek})")


# ------------------------- ÖLÇÜM FONKSİYONLARI -------------------------
def kayan_medyan(a, n):
    if n < 3:
        return a
    y = n // 2
    p = np.pad(np.asarray(a, dtype=float), y, mode="edge")
    w = np.lib.stride_tricks.sliding_window_view(p, n)
    bos = np.isnan(p)
    if not bos.any():                      # (çoğu kare) NaN yok: düz medyan, ~5 kat hızlı
        return np.median(w, axis=1)
    # np.nanmedian ile AYNI sonuç, ama yavaş maskeli dizi kullanmadan (Pi'de kare başına ~10 ms kazanç)
    s = np.sort(w, axis=1)                 # NaN'lar sona gider
    k = n - np.lib.stride_tricks.sliding_window_view(bos, n).sum(axis=1)
    i = np.arange(len(s))
    ust, alt = np.maximum(k // 2, 0), np.maximum((k - 1) // 2, 0)
    m = 0.5 * (s[i, np.minimum(alt, n - 1)] + s[i, np.minimum(ust, n - 1)])
    m[k == 0] = np.nan
    return m


def gri(kare, c):
    return (kare[:, :, c] if c < 3 else cv2.cvtColor(kare, cv2.COLOR_BGR2GRAY)).astype(np.float32)


def kanal(kare):
    g = cv2.GaussianBlur(gri(kare, KANAL), (3, 3), 0)
    return 255 - g if TERS else g


def alt_piksel(d, i):
    i = np.clip(i, 1, d.shape[1] - 2)
    r = np.arange(len(i))
    a, b, c = d[r, i - 1], d[r, i], d[r, i + 1]
    pay = a - 2 * b + c
    off = np.where(np.abs(pay) > 1e-6, 0.5 * (a - c) / np.where(pay == 0, 1, pay), 0)
    return i + np.clip(off, -1, 1) + 0.5


def genis_kenar(g, cx, y0, y1):
    w = g.shape[1]
    cx = int(np.clip(cx, 8, w - 9))
    ara = max(min(KENAR_ARAMA_PX, cx - 3, w - cx - 4), 4)   # görüntü kenarını taşmasın
    lo = cx - ara - 2
    p = g[y0:y1, lo:cx + ara + 2]
    d = np.diff(p, axis=1)
    m = cx - lo
    li = np.argmin(d[:, m - ara:m], axis=1) + m - ara
    ri = np.argmax(d[:, m:m + ara], axis=1) + m
    return alt_piksel(d, li) + lo, alt_piksel(d, ri) + lo


def merkez_bul(g, cx, y0, y1):
    """Şeridin merkezini, şerit genişliğindeki en koyu bandı arayarak bulur."""
    a = max(cx - 2 * KENAR_ARAMA_PX, 0)
    bant = g[y0:y1, a:cx + 2 * KENAR_ARAMA_PX].mean(axis=0)
    n = max(5, int(SERIT_GEN_PX * 0.8))
    sm = np.convolve(bant, np.ones(n) / n, "valid")
    return a + int(np.argmin(sm)) + n // 2


# ------------------------- ŞERİDİ OTOMATİK BULMA -------------------------
def otomatik_bul(kareler):
    """Şeridi hata_say.py'deki gibi bulur: Otsu eşiğiyle koyu bölgeler çıkarılır, görüntünün
    ortasını boydan boya geçen, kalınlığı düzgün koyu bant şerit kabul edilir.
    Şeridin kavisini/eğikliğini izleyip onu düzleştirecek bir dönüşüm (map) hazırlar.
    Döndürür: (secim, mesaj). Bulamazsa secim = None."""
    med = np.median(np.stack([cv2.cvtColor(k, cv2.COLOR_BGR2GRAY) for k in kareler]), axis=0)
    med = cv2.GaussianBlur(med.astype(np.uint8), (5, 5), 0)
    _, koyu = cv2.threshold(med, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    koyu = cv2.morphologyEx(koyu, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    en_iyi = None
    for yatay in (True, False):                     # şerit yatay mı dikey mi: ikisini de dene
        m_tum = koyu if yatay else koyu.T           # satırlar: şeridin enine, sütunlar: boyuna
        H, W = m_tum.shape
        xa, xb = int(W * KENAR_ORAN), int(W * (1 - KENAR_ORAN))
        n, etiket, ist, _ = cv2.connectedComponentsWithStats(m_tum)
        for i in range(1, n):
            if ist[i, cv2.CC_STAT_WIDTH] < 0.4 * (xb - xa):
                continue
            m = etiket[:, xa:xb] == i
            var = m.any(axis=0)
            if var.mean() < 0.4:
                continue
            xs = np.where(var)[0]
            ust = np.argmax(m[:, xs], axis=0)
            alt = H - 1 - np.argmax(m[::-1, xs], axis=0)
            kalinlik = alt - ust + 1
            gen = float(np.median(kalinlik))
            if gen < 6 or gen > H / 3:
                continue
            duzgun = np.abs(kalinlik - gen) < 0.25 * gen + 2
            if duzgun.sum() < 30:
                continue
            # şerit gergin olduğu için düze yakın durur: çok kıvrımlı bantlar (masadaki kayış vb.) elenir
            mx, mm_ = xs[duzgun], ((ust + alt) / 2)[duzgun]
            sapma = np.abs(mm_ - np.polyval(np.polyfit(mx, mm_, 1), mx)).max()
            duzluk = max(0.0, 1 - sapma / (2 * gen + 20))
            skor = var.mean() * duzgun.mean() * duzluk
            if en_iyi is None or skor > en_iyi[0]:
                en_iyi = (skor, yatay, xs[duzgun] + xa, ((ust + alt) / 2)[duzgun], gen, H, W)
    if en_iyi is None or en_iyi[0] < 0.3:
        return None, ("Şerit bulunamadı: arkadan ışıklı zeminde koyu, görüntüyü boydan boya "
                      "geçen bir bant görünmeli (ışık / odak / pozlama kontrol et).")
    skor, yatay, xs, merkez, gen, H, W = en_iyi
    # en uzun kesintisiz düz parça
    parcalar = np.split(np.arange(len(xs)), np.where(np.diff(xs) > 5)[0] + 1)
    p = max(parcalar, key=len)
    xs, merkez = xs[p], merkez[p]
    if len(xs) < 60:
        return None, "Şeridin düz görünen kısmı çok kısa: kamerayı şeride dik ve yakın tut."
    # şeridin orta çizgisine yumuşak bir eğri uydur (kavis / eğiklik)
    katsayi = np.polyfit(xs, merkez, 2 if len(xs) > 200 else 1)
    x0, x1 = int(xs[0]), int(xs[-1])
    xx = np.arange(x0, x1 + 1)
    orta = np.polyval(katsayi, xx)
    yarim = int(1.5 * gen + 34)                    # şeridin iki yanında ölçüm için zemin
    r = np.arange(-yarim, yarim + 1, dtype=np.float32)
    boy = (orta[None, :] + r[:, None]).astype(np.float32)        # enine koordinat
    en = np.repeat(xx[None, :].astype(np.float32), len(r), 0)    # boyuna koordinat
    map_x, map_y = (en, boy) if yatay else (boy, en)
    secim = {"map_x": map_x, "map_y": map_y, "yatay": yatay, "pad": 0}
    egim = float(orta.max() - orta.min())
    return secim, (f"Şerit otomatik bulundu: {'yatay' if yatay else 'dikey'}, kalınlık ≈{gen:.0f} piksel, "
                   f"ölçülen uzunluk {x1 - x0} piksel, kavis/eğiklik {egim:.0f} piksel (düzeltildi)")


def kirp(kare, secim):
    """Şeridi düzleştirip keser ve dikey hale getirir (ölçüm fonksiyonları dikey şerit bekler)."""
    # Hız (Pi): döndürme haritanın içine katılır (ayrı cv2.rotate yok) ve harita bir kez sabit noktalı
    # biçime çevrilir (cv2.remap ~2-3 kat hızlı, hassasiyet 1/32 piksel). İlk karede hazırlanır, saklanır.
    hizli = secim.get("_hizli")
    if hizli is None or hizli[2] is not secim["map_x"]:
        mx = np.ascontiguousarray(secim["map_x"].T[:, ::-1], dtype=np.float32)   # = 90° saat yönü
        my = np.ascontiguousarray(secim["map_y"].T[:, ::-1], dtype=np.float32)
        m1, m2 = cv2.convertMaps(mx, my, cv2.CV_16SC2)
        hizli = secim["_hizli"] = (m1, m2, secim["map_x"])
    k = cv2.remap(kare, hizli[0], hizli[1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    if secim.get("pad", 0):
        k = cv2.copyMakeBorder(k, 0, 0, secim["pad"], secim["pad"], cv2.BORDER_REPLICATE)
    return k


def _bant_bul(p):
    """Profilde en koyu bandı bulur; bandın iki yanındaki zeminden ne kadar koyu olduğunu döndürür."""
    w = len(p)
    yan = max(int(w * 0.06), 2)
    sm = np.convolve(p, np.ones(5) / 5, "same")
    koyu_i = int(np.argmin(sm[yan:w - yan])) + yan
    koyu, acik = float(sm[koyu_i]), float(np.percentile(p, 90))
    esik = (koyu + acik) / 2
    l = koyu_i
    while l > 0 and p[l] < esik:
        l -= 1
    r = koyu_i
    while r < w - 1 and p[r] < esik:
        r += 1
    sol_zemin = p[max(l - 10, 0):max(l - 1, 0)]
    sag_zemin = p[r + 2:r + 11]
    if len(sol_zemin) == 0 or len(sag_zemin) == 0:
        return 0.0, l, r
    return min(float(np.median(sol_zemin)), float(np.median(sag_zemin))) - koyu, l, r


def serit_analiz(k):
    """Kesilmiş (şerit dikey) görüntüde şeridi arar: en iyi renk kanalı, koyu/açık olması,
    kontrast, sol/sağ kenar ve netlik. Ayar penceresi bunu her karede gösterir."""
    w = k.shape[1]
    en_iyi = None
    for c in range(4):                       # mavi, yeşil, kırmızı, gri
        p0 = gri(k, c).mean(axis=0)
        for ters in (False, True):           # şerit koyu mu, açık mı
            p = 255 - p0 if ters else p0
            kontrast, l, r = _bant_bul(p)
            if en_iyi is None or kontrast > en_iyi[0]:
                en_iyi = (kontrast, l, r, c, ters)
    kontrast, l, r, c, ters = en_iyi
    netlik = float(cv2.Laplacian(gri(k, 3), cv2.CV_32F).var())
    return {"kanal": c, "ters": ters, "kontrast": kontrast, "sol": l, "sag": r,
            "gen": r - l, "netlik": netlik, "genislik_alan": w}


def secimi_hazirla(kare, secim):
    """Seçimden ölçüm parametrelerini çıkarır (kanal, kontrast, arama penceresi, boşluk)."""
    global KANAL, TERS, MIN_KONTRAST, SERIT_GEN_PX, KENAR_ARAMA_PX
    secim = dict(secim, pad=0)
    a = serit_analiz(kirp(kare, secim))
    KANAL, TERS = a["kanal"], a["ters"]
    MIN_KONTRAST = max(8.0, 0.3 * a["kontrast"])
    SERIT_GEN_PX = max(a["gen"], 6)
    KENAR_ARAMA_PX = max(10, int(SERIT_GEN_PX * 0.5 + 10))
    gerekli = SERIT_GEN_PX + 2 * (2 * KENAR_ARAMA_PX + 12)
    secim["pad"] = max(0, (gerekli - a["genislik_alan"]) // 2 + 1)
    secim["cx"] = (a["sol"] + a["sag"]) // 2 + secim["pad"]
    return secim


def serit_bul(kareler, cx):
    """Seçilen alandaki karelerden ölçülecek satırları ve normal kenar konumlarını bulur."""
    gler = [kanal(k) for k in kareler]
    med = np.median(np.stack(gler), axis=0)
    h, w = med.shape
    cx = merkez_bul(med, cx, 0, h)
    L, R = genis_kenar(med, cx, 0, h)
    W = R - L
    r = np.arange(h)
    ic = med[r, cx]
    sol = med[r, np.clip(np.round(L).astype(int) - 6, 0, w - 1)]
    sag = med[r, np.clip(np.round(R).astype(int) + 6, 0, w - 1)]
    orta_w = np.median(W)
    iyi = ((np.minimum(sol, sag) - ic) > MIN_KONTRAST) & (np.abs(W - orta_w) < 0.12 * orta_w)
    iyi = kayan_medyan(iyi.astype(float), 15) > 0.5
    idx = np.where(iyi)[0]
    if len(idx) == 0:
        return None
    parca = max(np.split(idx, np.where(np.diff(idx) > 1)[0] + 1), key=len)
    pay = int((parca[-1] - parca[0]) * MAKARA_PAYI_ORAN)
    y0, y1 = int(parca[0]) + pay, int(parca[-1]) - pay
    if y1 - y0 < 30:
        return None
    Ls, Rs = [], []
    for g in gler:
        c = merkez_bul(g, cx, y0, y1)
        l, rr = genis_kenar(g, c, y0, y1)
        Ls.append(l - c)
        Rs.append(rr - c)
    return cx, y0, y1, kayan_medyan(np.median(Ls, axis=0), 9), kayan_medyan(np.median(Rs, axis=0), 9)


def kare_olc(kare, cx, y0, y1, L_off, R_off):
    g = kanal(kare)
    c = merkez_bul(g, cx, y0, y1)
    lg, rg = genis_kenar(g, c, y0, y1)
    kay = float(np.median(((lg - c) - L_off + (rg - c) - R_off) / 2))
    r = np.arange(y1 - y0)
    ic_seviye = float(np.median(g[y0:y1, max(c - 3, 0):c + 4]))     # kayışın iç parlaklığı
    sonuc, beklenen, ic_oran = [], [], []
    for off, isaret in ((L_off, -1), (R_off, 1)):
        bek = c + off + kay
        geri = KENAR_TOLERANS_PX if isaret < 0 else KENAR_IC_PX     # sol kenarda içerisi sağda
        bas = np.round(bek).astype(int) - geri - 1
        genis = KENAR_TOLERANS_PX + KENAR_IC_PX + 3
        sutunlar = bas[:, None] + np.arange(genis)[None, :]
        p = g[(y0 + r)[:, None], np.clip(sutunlar, 0, g.shape[1] - 1)]
        if isaret > 0:
            p = p[:, ::-1]                       # her iki kenarda da: dışarıdan (zemin) içeriye
        # SÜRÜM 3: kenar = dışarıdan içeri giderken parlaklığın zemin ile kayış arasındaki
        # orta değerin altına İLK düştüğü yer. Kayışın üzerindeki yazı/baskı kenardan
        # sonra (içeride) kaldığı için artık kenar sanılmaz.
        zemin = p[:, :3].max(axis=1)
        esik = ic_seviye + KENAR_ESIK_ORAN * (zemin - ic_seviye)
        koyu = p < esik[:, None]
        j = np.where(koyu.any(axis=1), np.argmax(koyu, axis=1), genis - 1)   # yoksa: pencere sonu
        j = np.maximum(j, 1)
        a_, b_ = p[r, j - 1], p[r, j]
        konum = j - 1 + np.clip((a_ - esik) / np.maximum(a_ - b_, 1e-6), 0, 1)
        x = bas + (konum if isaret < 0 else genis - 1 - konum)
        sonuc.append(np.where(zemin - ic_seviye > MIN_KONTRAST / 2, x, np.nan))
        beklenen.append(bek)
        # SÜRÜM 8: beklenen kenar ile bulunan kenar arasındaki bölge (çentiğin "içi") ne kadar parlak?
        # Gerçek çentiğin içi dışarıdaki zeminin kendisidir; zeminden belirgin PARLAK olamaz.
        # Önden ışıkta kayışın yazısı gölgedeki zeminden parlak görünür -> sahte çentiği ayırır.
        sut = np.arange(genis)[None, :]
        bolge = (sut >= KENAR_TOLERANS_PX + 1) & (sut < j[:, None])
        say = bolge.sum(axis=1)
        ort = (p * bolge).sum(axis=1) / np.maximum(say, 1)
        ic_oran.append(np.where(say > 0, (ort - ic_seviye) / np.maximum(zemin - ic_seviye, 1), np.nan))
    global CENTIK_IC_ORAN
    CENTIK_IC_ORAN = ic_oran
    return sonuc[0], sonuc[1], beklenen[0], beklenen[1], c


def ozellik_cikar(kare, L, R, cx, y0, y1):
    orta = np.clip(np.nan_to_num((L + R) / 2, nan=cx).astype(int), 6, kare.shape[1] - 7)
    ic = kare[np.arange(y0, y1)[:, None], orta[:, None] + np.arange(-6, 7)[None, :]].astype(np.float32)
    return np.concatenate([ic.mean(axis=1).ravel(), np.nan_to_num(R - L, nan=0)])


def periyot_bul(ozellik):
    """Kayış tur atıyorsa kaç karede bir aynı görüntünün geldiğini bulur (kesirli).
    Önce her özelliğin zaman içindeki ortalaması çıkarılır: böylece sadece kayışla
    birlikte hareket eden (değişen) kısımlar karşılaştırılır."""
    x = ozellik - ozellik.mean(axis=0, keepdims=True)
    x /= np.linalg.norm(x, axis=1, keepdims=True) + 1e-9
    T = len(x)
    maks = T // 2
    if maks < 6:
        return None
    ac = np.array([np.mean(np.sum(x[:T - k] * x[k:], axis=1)) for k in range(maks)])
    # belirgin tepeler: komşularından yüksek, 0.5'ten büyük ve öncesindeki çukurdan en az 0.15 yüksek
    tepeler = [k for k in range(4, maks - 1)
               if ac[k] >= ac[k - 1] and ac[k] >= ac[k + 1] and ac[k] > 0.3
               and ac[k] - ac[3:k].min() >= 0.15]
    if not tepeler:
        return None
    en_yuksek = max(ac[k] for k in tepeler)
    ilk = min(k for k in tepeler if ac[k] >= 0.85 * en_yuksek)   # en kısa gerçek tur
    en_iyi, n = float(ilk), 1
    while (n + 1) * ilk + 2 < maks:
        k0 = int(round((n + 1) * en_iyi / n))
        a = max(k0 - 2, 1)
        k = a + int(np.argmax(ac[a:k0 + 3]))
        if ac[k] < 0.3:
            break
        n += 1
        en_iyi = float(k)
        if 0 < k < maks - 1:
            pay = ac[k - 1] - 2 * ac[k] + ac[k + 1]
            if pay != 0:
                en_iyi = k + 0.5 * (ac[k - 1] - ac[k + 1]) / pay
    return en_iyi / n


def _kaydirmali_kor(F, var, k, M):
    """k kare arayla alınan profillerin, satır kaydırmasına (s) göre ortalama benzerliği."""
    T = F.shape[0]
    carp = (np.conj(F[:T - k]) * F[k:]).sum(axis=(0, 1))
    c = np.fft.irfft(carp, n=M)
    return c / max(int((var[:T - k] & var[k:]).sum()), 1)


def _tepe(c, merkez, yaricap, M, N):
    """c dizisinde merkez±yaricap aralığındaki en yüksek nokta (kesirli) ve değeri."""
    s_ler = np.arange(int(np.floor(merkez - yaricap)), int(np.ceil(merkez + yaricap)) + 1)
    s_ler = s_ler[np.abs(s_ler) < N // 2]
    if len(s_ler) == 0:
        return None, -1.0
    deg = c[s_ler % M] / ((N - np.abs(s_ler)) / N)
    i = int(np.argmax(deg))
    s0 = float(s_ler[i])
    if 0 < i < len(s_ler) - 1:
        a_, b_, c_ = deg[i - 1], deg[i], deg[i + 1]
        pay = a_ - 2 * b_ + c_
        if pay < 0:
            s0 += 0.5 * (a_ - c_) / pay
    return s0, float(deg[i])


def _kare_araligi(z):
    """Kameranın kare aralığı. (Eskiden farkların ortancasıydı: Pi karelerin yarısını atlarsa ortanca
    2 kare olur ve hız / tur süresi yanlış çıkardı. Kısa farkların %10'luk dilimi kare aralığıdır.)"""
    d = np.diff(z)
    d = d[d > 1e-4]
    return float(np.percentile(d, 10)) if len(d) else 0.0


def hiz_olc(ozellik, zaman):
    """Son birkaç kareden şeridin görüntüdeki kayma hızını (satır/s) ölçer. Çok hızlı:
    kayışın hızı değişirse (ör. 3 V -> 6 V) bunu hemen fark etmek için kullanılır."""
    z = np.asarray(zaman, dtype=float)
    if len(z) < 6:
        return None
    dt = _kare_araligi(z)
    if dt <= 0:
        return None
    idx = np.round((z - z[0]) / dt).astype(int)
    N = ozellik.shape[1] // 4
    X = np.zeros((int(idx[-1]) + 1, 1, N))
    var = np.zeros(len(X), bool)
    X[idx, 0], var[idx] = np.asarray(ozellik, dtype=np.float64)[:, 3 * N:4 * N], True
    X[var] -= X[var].mean(axis=0)
    X[var] /= np.sqrt((X[var] ** 2).sum(axis=(1, 2), keepdims=True)) + 1e-9
    M = 1 << int(np.ceil(np.log2(2 * N)))
    c = _kaydirmali_kor(np.fft.rfft(X, n=M, axis=2), var, 1, M)
    c[np.r_[0:3, M - 2:M]] = -1
    v, deg = _tepe(c, 0, N // 2 - 1, M, N)
    if deg < 0.3 or v is None:
        return None
    return v / dt


def hareket_olc(ozellik):
    """Ardışık kareler arasındaki değişim miktarı. Kayış durursa ya da çok yavaşlarsa küçülür."""
    a = np.asarray(ozellik, dtype=np.float64)
    if len(a) < 3:
        return None
    return float(np.median(np.abs(np.diff(a, axis=0)).mean(axis=1)))


def periyot_bul_saniye(ozellik, zaman, P_onceki=None):
    """Kayışın tur süresini SANİYE olarak bulur.
    - Kareler eşit aralıklı gelmeyebilir (Pi bazen kare atlar): her kare gerçek zamanına göre
      yerleştirilir, atlanan kareler boş bırakılır.
    - Hızlı kayışta tur süresi iki kare arasına düşer (ör. 30.5 kare). Bir tur sonraki görüntü
      birkaç satır kaymış olur; bu kayma da hesaba katılarak kesirli tur süresi bulunur."""
    z = np.asarray(zaman, dtype=float)
    if len(z) < 20:
        return None
    dt = _kare_araligi(z)
    if dt <= 0:
        return None
    idx = np.round((z - z[0]) / dt).astype(int)
    T = int(idx[-1]) + 1
    N = ozellik.shape[1] // 4
    oz = np.asarray(ozellik, dtype=np.float64)
    # sadece genişlik profili: hatalar burada görünür, şeridin titremesinden etkilenmez
    kanallar = oz[:, 3 * N:4 * N][:, None, :]                                 # (kare, 1, satır)
    X = np.zeros((T, 1, N))
    var = np.zeros(T, bool)
    X[idx], var[idx] = kanallar, True
    X[var] -= X[var].mean(axis=0)                  # sabit (hareket etmeyen) kısmı çıkar
    X[var] /= X[var].std(axis=(0, 2), keepdims=True) + 1e-9
    X[var] /= np.sqrt((X[var] ** 2).sum(axis=(1, 2), keepdims=True)) + 1e-9
    M = 1 << int(np.ceil(np.log2(2 * N)))
    F = np.fft.rfft(X, n=M, axis=2)
    # 1) şerit görüntüde kare başına kaç satır kayıyor (v)
    c1_dizi = _kaydirmali_kor(F, var, 1, M)
    c1_dizi[np.r_[0:3, M - 2:M]] = -1              # kaymasız (sabit) benzerliği sayma
    v, c1 = _tepe(c1_dizi, 0, N // 2 - 1, M, N)
    if c1 < 0.3 or abs(v) < 2:
        Pf = periyot_bul(np.asarray(ozellik))      # şerit çok yavaş: eski yöntem
        return (Pf * dt, None) if Pf else None
    # 2) her k için, kaymayı (en fazla yarım kare kadar) telafi ederek benzerlik
    maks = T // 2
    ac = np.full(maks, -1.0)
    Pk = np.zeros(maks)
    if P_onceki:          # tur süresi biliniyor: sadece onun ve katlarının çevresine bak (~6 kat hızlı)
        Pp = P_onceki / dt
        kler = sorted({kk for n in range(1, max(int((maks - 3) // Pp), 1) + 1)
                       for kk in range(int(n * Pp) - 2, int(n * Pp) + 4) if 2 <= kk < maks})
    else:
        kler = range(2, maks)
    for k in kler:
        s0, deg = _tepe(_kaydirmali_kor(F, var, k, M), 0, abs(v) / 2 + 2, M, N)
        if s0 is not None:
            ac[k], Pk[k] = deg, k - s0 / v
    kb = int(np.argmax(ac))
    if ac[kb] < 0.3:
        return None
    P = Pk[kb]
    v_s = v / dt                                   # şeridin görüntüdeki hızı (satır/s)
    # 3) daha kısa bir gerçek tur var mı (bulunan, gerçek turun katı olabilir)
    for m in range(6, 1, -1):
        Pm = P / m
        if Pm < 2:
            continue
        aday = [kk for kk in range(int(Pm) - 1, int(Pm) + 3) if 2 <= kk < maks]
        iyi = [kk for kk in aday if ac[kk] >= 0.8 * ac[kb] and abs(Pk[kk] - Pm) < 0.1 * Pm]
        if iyi:
            P = Pk[max(iyi, key=lambda kk: ac[kk])]
            break
    # 4) hassaslaştır: gözlenen en uzun kat üzerinden ortala
    n = int((maks - 2) // P)
    while n > 1:
        aday = [kk for kk in range(int(n * P) - 1, int(n * P) + 3) if 2 <= kk < maks]
        aday = [kk for kk in aday if ac[kk] >= 0.7 * ac[kb] and abs(Pk[kk] - n * P) < 0.5 + 0.02 * n * P]
        if aday:
            P = Pk[max(aday, key=lambda kk: ac[kk])] / n
            break
        n -= 1
    return P * dt, v_s


def hatalari_bul(t, L, R, bekL, bekR, W_nom, esik_px, sabit, y0, bosluk_px=3):
    N = len(L)
    sapma = kayan_medyan((R - L) - W_nom, 5)
    sol_s = kayan_medyan(L - bekL, 5)
    sag_s = kayan_medyan(R - bekR, 5)
    hatali = np.abs(np.nan_to_num(sapma)) > esik_px
    ham = hatali.copy()
    hatali[sabit] = False
    sonuc = []
    idx = np.where(hatali)[0]
    if len(idx):
        for g in np.split(idx, np.where(np.diff(idx) > bosluk_px)[0] + 1):
            if len(g) < MIN_HATA_UZUNLUK_PX or g[0] < 3 or g[-1] > N - 4:
                continue
            en = g[np.argmax(np.abs(np.nan_to_num(sapma[g])))]
            dev = float(sapma[en])
            if dev < 0:
                taraf = "SAĞ" if np.nanmin(sag_s[g]) < -np.nanmax(sol_s[g]) else "SOL"
                tip = f"ÇENTİK ({taraf} kenar)"
            else:
                taraf = "SAĞ" if np.nanmax(sag_s[g]) > -np.nanmin(sol_s[g]) else "SOL"
                tip = f"ÇAPAK/TAŞMA ({taraf} kenar)"
            sonuc.append((t, float(g.mean()) + y0, int(g[0]) + y0, int(g[-1]) + y0, dev, tip))
    return sonuc, ham


class HataTakip:
    """Tespitleri fiziksel hatalara bağlar (zamanlar SANİYE).
    - Aynı geçiş: hata görüntüde kayışla birlikte kayar; birkaç kare boyunca beklenen yerde
      görünmeye devam ediyorsa aynı hatadır.
    - Hatanın 'referans çizgisinden geçiş anı' (tau) hesaplanır: tau = t + (y_ref - y) / hız.
      Böylece hatayı hangi satırda gördüğümüzün önemi kalmaz.
    - Yeni tur: aynı hatanın tau'su, önceki geçişin tau'sundan tur süresinin (P) katı kadar sonra
      gelir. Tur süresinin %3'ü kadar sapmaya izin verilir.
    ONAY_TUR kadar turda görülen hata sayılır."""

    def __init__(self, y_ref=0.0):
        self.adaylar = []
        self.onayli = 0
        self.y_ref = y_ref
        self.hizlar = deque(maxlen=60)      # şeridin görüntüdeki hızı (satır/s, işaretli)
        self.v_olculen = None               # tur süresi bulunurken tüm şeritten ölçülen hız

    def hiz(self):
        if self.v_olculen:
            return self.v_olculen
        if len(self.hizlar) < 5:
            return None
        return float(np.median(self.hizlar))

    def _gecis_tau(self, gorulmeler, v):
        return float(np.mean([t + (self.y_ref - y) / v for t, y in gorulmeler]))

    def _ayni_yerde(self, h, P, v):
        """Kayış üzerinde h ile AYNI YERDE (tur içindeki konumu aynı) onaylanmış bir hata varsa onu
        döndürür. Aynı hata bazen öbür kenarda görünür ya da iki parçaya bölünür; tekrar sayılmasın."""
        if not P or v is None:
            return None
        tau = self._gecis_tau(h["gecis"], v)
        for c in self.adaylar:
            if c is h or c["no"] is None or c.get("kopya") or c["isaret"] != h["isaret"]:
                continue
            fark = tau - self._gecis_tau(c["gecis"], v)
            k = abs(int(round(fark / P)))
            tol = max(FAZ_TOLERANS_MIN_S, FAZ_TOLERANS_ORAN * P) + 0.01 * P * max(k - 1, 0)
            if abs(fark - round(fark / P) * P) <= tol:
                return c
        return None

    def ekle(self, tsp, P, kare_suresi):
        t, y, a, b, dev, tip = tsp
        v = self.hiz()
        if v is not None and abs(v) < 1e-6:
            v = None
        isaret = dev < 0
        en_iyi, en_r, en_k = None, 1e9, 0
        for h in self.adaylar:
            if h["isaret"] != isaret:
                continue
            dt = t - h["son_t"]
            # 1) aynı geçiş: çok kısa süre önce görüldü ve beklenen satırda
            if 0 <= dt <= 3.5 * kare_suresi:
                if v is None:
                    yakin = abs(y - h["son_y"]) < 400
                else:
                    yakin = abs((y - h["son_y"]) - v * dt) < 0.6 * abs(v) * kare_suresi + 30
                if yakin:
                    r = abs(y - h["son_y"] - (v * dt if v else 0)) * 1e-3
                    if r < en_r:
                        en_iyi, en_r, en_k = h, r, 0
                    continue
            # 2) sonraki turlar: referans geçiş anı tur süresinin katı kadar sonra
            if P and v is not None and dt > 3.5 * kare_suresi:
                tau = t + (self.y_ref - y) / v
                fark = tau - self._gecis_tau(h["gecis"], v)
                k = int(round(fark / P))
                if k >= 0:                  # k = 0: aynı geçiş (arada birkaç kare görülmemiş)
                    tol = max(FAZ_TOLERANS_MIN_S, FAZ_TOLERANS_ORAN * P) + 0.01 * P * max(k - 1, 0)
                    r = abs(fark - k * P)
                    if r <= tol and 1 + r < en_r:
                        en_iyi, en_r, en_k = h, 1 + r, k
        if en_iyi is None:
            en_iyi = {"isaret": isaret, "tip": tip, "son_t": t, "son_y": y, "tur": 1, "no": None,
                      "en": tsp, "gecis": [(t, y)]}
            self.adaylar.append(en_iyi)
        else:
            dt = t - en_iyi["son_t"]
            if en_k == 0:
                if 0 < dt <= 3.5 * kare_suresi and y != en_iyi["son_y"]:
                    self.hizlar.append((y - en_iyi["son_y"]) / dt)
                en_iyi["gecis"].append((t, y))
            else:
                en_iyi["tur"] += 1          # yeni bir turda tekrar görüldü
                en_iyi["gecis"] = [(t, y)]
            en_iyi["son_t"], en_iyi["son_y"] = t, y
            if abs(dev) > abs(en_iyi["en"][4]):
                en_iyi["en"], en_iyi["tip"] = tsp, tip
        yeni = False
        if en_iyi["no"] is None and en_iyi["tur"] >= (ONAY_TUR if P else 1):
            ayni = self._ayni_yerde(en_iyi, P, v)
            if ayni is not None:               # SÜRÜM 7: kayışta aynı yerde zaten sayılmış bir hata var
                en_iyi["no"], en_iyi["kopya"] = ayni["no"], True
            else:
                self.onayli += 1
                en_iyi["no"] = self.onayli
                yeni = True
        sinir = 6 * P if P else 10.0
        self.adaylar = [h for h in self.adaylar if h["no"] is not None or t - h["son_t"] < sinir]
        return en_iyi, yeni


class TurHesaplayici:
    """Tur süresi hesabını ARKA PLANDA (ayrı iş parçacığında) yapar: hesap sürerken ölçüm
    ve ekran durmaz. (Önceden ana döngüde yapılıyordu, Pi'de ~1 s sürüp ekranı donduruyordu.)"""

    def __init__(self):
        self.kilit = threading.Lock()
        self.calisiyor = False
        self.sonuc = None
        self.nesil = 0                      # 'a' / hız değişimi sonrası eski sonuçları yok say

    def baslat(self, ozellik, zaman, P_onceki, tam_arama):
        if self.calisiyor:
            return
        self.calisiyor = True
        threading.Thread(target=self._calis, args=(ozellik, zaman, None if tam_arama else P_onceki,
                                                   tam_arama, self.nesil), daemon=True).start()

    def _calis(self, ozellik, zaman, P_onceki, tam_arama, nesil):
        try:
            r = periyot_bul_saniye(ozellik, zaman, P_onceki)
        except Exception:
            r = None
        with self.kilit:
            self.sonuc = (r, tam_arama, nesil)
            self.calisiyor = False

    def al(self):
        with self.kilit:
            s, self.sonuc = self.sonuc, None
        if s is not None and s[2] != self.nesil:
            return None
        return s

    def sifirla(self):
        with self.kilit:
            self.nesil += 1
            self.sonuc = None


