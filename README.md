<div align="center">

# 🎞️ Real-Time Belt Width Measurement and Quality Control System

**A low-cost machine vision system on a Raspberry Pi 4 and a webcam. It finds notches and burrs on a moving belt, counts each defect once, and gives a GOOD / NOT GOOD decision live.**

<img src="https://img.shields.io/badge/Raspberry%20Pi%204-A22846?style=for-the-badge&logo=raspberrypi&logoColor=white" />
<img src="https://img.shields.io/badge/Python%203-3776AB?style=for-the-badge&logo=python&logoColor=white" />
<img src="https://img.shields.io/badge/OpenCV-5C3EE8?style=for-the-badge&logo=opencv&logoColor=white" />
<img src="https://img.shields.io/badge/NumPy-013243?style=for-the-badge&logo=numpy&logoColor=white" />
<img src="https://img.shields.io/badge/Microservices-FF6F00?style=for-the-badge" />
<img src="https://img.shields.io/badge/Shared%20Memory%20IPC-2E7D32?style=for-the-badge" />
<img src="https://img.shields.io/badge/V4L2-FCC624?style=for-the-badge&logo=linux&logoColor=black" />
<img src="https://img.shields.io/badge/Logitech%20C920-00B8FC?style=for-the-badge&logo=logitech&logoColor=white" />

<br/><br/>

<img src="images/backlight-on.jpg" width="380" alt="Belt test rig with the LED backlight on" />

<sub><i>The test rig: HTD 459-3M timing belt, Logitech C920 on an adjustable arm, and a handmade LED backlight panel.</i></sub>

<br/><br/>

<img src="images/ui-not-good.png" width="420" alt="Live UI showing NOT GOOD" />
<img src="images/ui-good.png" width="420" alt="Live UI showing GOOD" />

<sub><i>Live user interface: <b>NOT GOOD</b> while a notch crosses the measurement line (left), <b>GOOD</b> on a clean section (right).</i></sub>

</div>

---

## 📌 Overview

Continuous products such as belts, cables and films can have small edge defects (**notches** and **burrs**) that change their width and break their function. Industrial systems detect these with expensive line cameras, special lights and powerful PCs. This project tests how much of that job can be done with **parts anyone can buy**: a **Raspberry Pi 4**, a **Logitech C920 webcam** and an **LED panel made from an LED strip**.

A motor turns an **HTD 459-3M timing belt** between two pulleys. The belt has **six hand-made notches**. The system must:

| | Goal | Result on the Raspberry Pi |
|:---:|---|---|
| 🎯 | Find **all** defects | **6 / 6** found in live tests |
| 1️⃣ | Count **each defect once**, even though it is seen in many frames and every revolution | Each defect seen in **24–25 revolutions**, counted **once** |
| ✅ | Decide **GOOD / NOT GOOD** from the width (6.40–6.60 mm) | Both lights are **never on at the same time** |
| ⏱️ | End-to-end latency **< 100 ms** | **44 ms** average |
| 🎞️ | Dropped frame ratio **< 20 %** | **9.4 %** |
| ⚡ | Start measuring **without a learning phase** | Saved calibration loads, measurement starts on the first valid frame |

The software runs as a **microservice architecture**: four separate Python processes (camera, image processing, defect tracking, UI) talk through a small **topic-based message bus**, and camera frames move through **shared memory** without copying.

📄 **Full project report (Turkish):** [DOCX](docs/Serit_Genislik_Kontrol_Ara_Rapor.docx)

---

## ✨ Features

- 🔦 **Backlight (silhouette) imaging**: the belt appears as a black shape, so printed text and reflections do not create false defects
- 📏 **Sub-pixel edge detection** with a **relative threshold** that adapts to the brightness of each row
- 🔍 **Notch and burr detection** from the width profile. The threshold is **0.40 mm** with backlight and **0.60 mm** with front light, chosen automatically during calibration
- 🔁 **Each defect counted once**: a tracker based on the belt's revolution period matches a defect to itself in later revolutions (H1, H2, …)
- 🧭 **Re-alignment**: if the speed changes or the belt stops and starts again, the count is **not reset**
- 🟢🔴 **GOOD / NOT GOOD state machine**: NOT GOOD stays on for at least 0.20 s, so the eye can see it
- ⚡ **No learning at start-up**: a 12–15 s calibration (`c` key) is saved to `kalibrasyon.pkl` and loaded on every start
- 🛡️ **Safe when conditions change**: if the image no longer matches the calibration, counting stops and the screen shows a warning instead of a wrong count
- ♻️ **Self-healing**: the launcher restarts any crashed service, and counted defects are kept
- 📸 **Defect photos**: the clearest moment of every defect is saved to `hata_fotograflari/<date>/H1.jpg …`
- 📊 **Measurable**: `metrik.csv` logs FPS, processing time, latency, dropped frames, CPU, RAM and Pi temperature every 2 s
- 🎬 **Reproducible tests**: `test_video.py` runs the same pipeline on recorded videos

---

## 🧩 System Architecture

```mermaid
flowchart LR
    CAM[📷 Logitech C920<br/>1280x720 · 30 fps · MJPG] --> KS

    subgraph PI["🍓 Raspberry Pi 4 · each box is a separate process"]
        direction LR
        KS[🎥 kamera_servisi<br/>Camera service]
        SHM[(🧠 Shared memory<br/>8-slot ring buffer)]
        IS[🔬 isleme_servisi<br/>Image processing]
        TS[🧮 takip_servisi<br/>Defect tracking]
        AS[🖥️ arayuz_servisi<br/>User interface]
        BUS{{📨 mesaj_yolu<br/>Message bus · 127.0.0.1}}
        BS[🛡️ baslat.py<br/>Launcher + watchdog]

        KS -- writes frame --> SHM
        SHM -- reads newest frame --> IS
        KS -. kare .-> BUS
        IS -. olcum / goruntu .-> BUS
        TS -. ekran / foto_iste / takip_durum .-> BUS
        AS -. komut / nabiz .-> BUS
        BUS -.-> IS
        BUS -.-> TS
        BUS -.-> AS
        BS -. restarts .-> KS & IS & TS & AS
    end

    AS --> SCREEN[🟢🔴 GOOD / NOT GOOD<br/>Live display]
    IS --> PHOTOS[📸 Defect photos]
    AS --> CSV[📊 metrik.csv]
```

### Data flow: one frame, from the camera to the decision

```mermaid
sequenceDiagram
    participant C as 🎥 Camera service
    participant M as 🧠 Shared memory
    participant B as 📨 Message bus
    participant I as 🔬 Image processing
    participant T as 🧮 Tracking
    participant U as 🖥️ UI

    C->>M: write frame to slot (no % 8)
    C->>B: publish "kare" {no, slot, t}
    B->>I: deliver (old frames are skipped)
    I->>M: read newest frame (seqlock check)
    I->>I: rectify · find edges · width profile · candidates
    I->>B: publish "olcum" (a few KB)
    I->>B: publish "goruntu" (≤ 20/s)
    B->>T: deliver measurement
    T->>T: speed · revolution period · match · count H1..H6
    T->>B: publish "ekran" + "foto_iste"
    B->>U: draw at a fixed 12 Hz
    U->>U: GOOD / NOT GOOD
```

### Why microservices on a Raspberry Pi?

- 🧵 **Four cores are used**: Python's GIL limits threads, so each service is a separate **process**.
- 🚫 **No big copies**: a 1280×720 frame is never sent as a message. Only "frame *n* is in slot *k*" travels over the bus.
- 🧊 **The UI never freezes**: it draws at a fixed rate and does not wait for any service. If a service goes silent, it shows a warning.
- 🔌 **Fault isolation**: if image processing crashes, the count is safe in the tracking service.
- 📷 **Camera independence**: moving to a line-scan camera only needs a new camera service.

---

## 📡 Message Topics

| Topic | Publisher → Subscriber | Payload | Description |
|---|---|---|---|
| `kare` | camera → processing | `{no, yuva, t, t_al, oturum}` | A new frame is in shared-memory slot `yuva` |
| `olcum` | processing → tracking | small measurement packet | Edges, width, defect candidates, validity |
| `goruntu` | processing → UI | image (≤ 20 per second) | Frame for the live display |
| `ekran` | tracking → UI | state, counters, speed | What to draw: GOOD / NOT GOOD, defect count, belt speed |
| `foto_iste` | tracking → processing | defect id | "Save the photo of this defect" |
| `takip_durum` | tracking → processing | `{arama_izni}` | Allows or holds the defect search |
| `komut` | UI → camera, processing, tracking | `{tus}` | Key press (calibrate, reset, focus, exposure) |
| `nabiz` | all → UI | `{ad, pid, metrik}` | Heartbeat and metrics of each service |
| `kalibrasyon_yeni` | processing → tracking | calibration | A new calibration was saved |
| `kapat` | launcher → all | `{neden}` | Shut down; tracking prints the summary |
| `arayuz_kapat` / `video_bitti` | UI / camera → launcher | – | Quit key pressed / recorded video ended |

---

## 🔧 Hardware

| Component | Role |
|---|---|
| **Raspberry Pi 4 Model B** (4× Cortex-A72, 4 GB) | Runs all five processes |
| **Logitech C920** | Image source, 1280×720 @ 30 fps MJPG, manual focus and exposure over V4L2 |
| **LED backlight panel** | LED strip glued in a spiral on cardboard, with diffuser paper in front |
| **HTD 459-3M timing belt** | Test belt: 459 mm long, 6.50 mm nominal width, six notches on both edges |
| **DC motor + adjustable power supply** | Turns the belt: one revolution ≈ 0.8–1.0 s (≈ 0.5–0.6 m/s) |
| **HDMI → USB capture card** | Shows the Pi's screen on a laptop without a monitor |

<table>
<tr>
<td width="25%" align="center"><img src="images/raspberry-pi.jpg" width="190" /><br/><sub><b>Raspberry Pi 4</b></sub></td>
<td width="25%" align="center"><img src="images/c920.jpg" width="190" /><br/><sub><b>Logitech C920</b></sub></td>
<td width="25%" align="center"><img src="images/led-panel.jpg" width="190" /><br/><sub><b>LED backlight panel</b></sub></td>
<td width="25%" align="center"><img src="images/capture-card.jpg" width="190" /><br/><sub><b>HDMI–USB capture card</b></sub></td>
</tr>
</table>

### 🏗️ Test rig

<table>
<tr>
<td width="25%" align="center"><img src="images/rig-overview.jpg" width="190" /><br/><sub><b>General view</b></sub></td>
<td width="25%" align="center"><img src="images/camera-arm.jpg" width="190" /><br/><sub><b>Camera arm</b></sub></td>
<td width="25%" align="center"><img src="images/led-placement.jpg" width="190" /><br/><sub><b>LED panel under the belt</b></sub></td>
<td width="25%" align="center"><img src="images/backlight-on.jpg" width="190" /><br/><sub><b>Backlight on</b></sub></td>
</tr>
</table>

---

## 🔬 How It Measures

### 1. Backlight instead of front light

With front light the camera also sees the printed text and texture on the belt, and these can look like notches. With a backlight the camera sees only a **black silhouette**. During calibration the system looks inside the belt: a flat black shape means backlight (threshold 0.40 mm), visible texture means front light (threshold 0.60 mm).

<div align="center">
<img src="images/lighting-front-vs-back.jpg" width="620" alt="Front light vs backlight" />
<br/><sub><i>(a) Front light: text on the belt is visible · (b) Backlight: a clean black silhouette</i></sub>
</div>

### 2. Sub-pixel edges with a relative threshold

For every row across the belt, the system measures the brightness of the belt interior and of the background, and puts the edge threshold between them:

$$T_g = \text{inside} + 0.65 \cdot (\text{background} - \text{inside})$$

The edge is where the profile first drops below $T_g$. It is refined to **sub-pixel** accuracy by linear interpolation between two neighbouring pixels. Because the threshold is set per row, the method adapts to changes in light by itself.

<div align="center">
<img src="images/edge-profile.png" width="560" alt="Brightness profile across the belt and edge threshold" />
<br/><sub><i>Brightness profile across the belt (blue) and the relative edge threshold (red)</i></sub>
</div>

### 3. Defects from the width profile

The width $W(y) = R - L$ is compared with the calibrated nominal width $W_{nom}$. A rolling median smooths it. A region below `-threshold` is a **notch**, above the burr threshold is a **burr**. If edges are found in fewer than 80 % of rows, or the width differs from the calibration by more than 4 %, the frame is marked **invalid** and nothing is counted.

### 4. Counting each defect once

At 30 fps, every point of the belt is seen in about **5 frames**, and again in **every revolution**. The tracker:

1. measures the belt speed and the **revolution period** $P$ (792 ms in the live test),
2. computes when each candidate crosses the yellow measurement line ($\tau$),
3. treats a candidate as the **same defect** if the time difference is a whole multiple of $P$ (tolerance: 3 % of $P$),
4. counts a defect only after it is seen in **two different revolutions** (`ONAY_TUR = 2`).

```mermaid
stateDiagram-v2
    [*] --> BEKLE: no calibration / camera lost / speed changing
    BEKLE --> GOOD: valid and clean for 0.05 s
    BEKLE --> NOT_GOOD: defect on line or width outside 6.40–6.60 mm
    GOOD --> NOT_GOOD: defect seen
    NOT_GOOD --> NOT_GOOD: still defective
    NOT_GOOD --> GOOD: ≥ 0.20 s since last defect<br/>and clean for 0.05 s
    GOOD --> BEKLE: measurement invalid
    NOT_GOOD --> BEKLE: measurement invalid
```

---

## 📈 Results

### 🎬 Recorded video tests

Four recordings from the rig. Each was calibrated with its first 12–15 s, then processed **three times** with **10 % random frame dropping** to imitate the Pi.

| Video (condition) | Version 14 (single process) | Microservices |
|---|:---:|:---:|
| 1 – Far camera, front light | 6 / 6 / 6 | 6 / 6 / 6 |
| 2 – Far camera, front light | 6 / 6 / 6 | 6 / 6 / 6 |
| 3 – Near camera, **backlight** | 6 / 6 / 6 | 6 / 6 / 6 |
| 4 – Near camera, front light, text visible | 5 / 5 / 5 | 5 / 5 / 5 |

> The microservice version gives **exactly the same counts** as the single-process version. In video 4, one shallow notch stays below the 0.60 mm front-light threshold, which is why the backlight is used.

### 🍓 Live measurement on the Raspberry Pi

Calibration measured the belt length as **3148 px**, the revolution period as **792 ms**, and selected **backlight → 0.40 mm** threshold. All six defects were counted in the **second revolution**. In about 20 seconds each was seen 24–25 times and **none was counted twice**.

| Defect | Type | Edge | Deepest measurement | Seen in revolutions |
|:---:|---|:---:|:---:|:---:|
| H1 | Notch | Right | −1.16 mm | 25 |
| H2 | Notch | Left | −1.12 mm | 24 |
| H3 | Notch | Left | −0.90 mm | 24 |
| H4 | Notch | Right | **−1.57 mm** (deepest) | 24 |
| H5 | Notch | Left | **−0.56 mm** (shallowest) | 24 |
| H6 | Notch | Right | −1.10 mm | 24 |

<div align="center">
<img src="images/defect-photos.jpg" width="680" alt="Photos of the six defects saved by the system" />
<br/><sub><i>The six defects as photographed by the system, with type, edge, depth and time. All six are real notches.</i></sub>
<br/><br/>
<img src="images/console-summary.png" width="680" alt="Console output: calibration, defects and summary" />
<br/><sub><i>Console output: calibration, each new defect, and the final summary (<code>DOĞRULANMIŞ HATA : 6</code>)</i></sub>
</div>

### ⚡ Performance optimization

In the first Pi run, about half of the frames were dropped. These changes fixed it:

- 🗺️ rectification map converted to **fixed-point** format (`cv2.remap` fast path)
- 📉 faster **rolling median** filter
- 🧵 **OpenCV / NumPy thread count limited**, so five processes do not fight over four cores
- ⏲️ revolution-period check based on **time** (last 10 s at most), not on frame count
- 🖥️ UI drawing reduced to **12 Hz**

| Metric (average) | Before | After |
|---|:---:|:---:|
| Processed frame rate (fps) | 15.3 | **25.5** |
| Frame processing time (ms) | 68.0 | **32.2** |
| End-to-end latency (ms) | 95.7 | **44.4** |
| Dropped frame ratio (%) | 47.8 | **9.4** |
| Tracking service CPU (%) | 60.2 | **28.2** |
| UI service CPU (%) | 67.7 | **33.6** |
| CPU temperature (°C) | 64.6 | **57.4** |

<table>
<tr>
<td width="55%" align="center"><img src="images/perf-before-after.png" width="440" /><br/><sub><b>Before vs after optimization</b></sub></td>
<td width="45%" align="center"><img src="images/live-metrics.png" width="360" /><br/><sub><b>Live run:</b> frame rate, latency and CPU temperature stay stable</sub></td>
</tr>
</table>

### 🖥️ Resource usage on the Pi

| Process | Task | CPU (%) | Memory (MB) |
|---|---|:---:|:---:|
| `isleme_servisi.py` | Image processing | ≈ 89 | 304 |
| `kamera_servisi.py` | Frame capture | ≈ 49 | 177 |
| `arayuz_servisi.py` | Drawing, keys | ≈ 32 | 248 |
| `takip_servisi.py` | Tracking and decision | ≈ 10 | 150 |
| `mesaj_yolu.py` | Message routing | ≈ 1–2 | 32 |

<details>
<summary><b>🔎 ps aux and htop screenshots (click to expand)</b></summary>
<br/>

| View | Screenshot |
|---|---|
| Service processes (`ps aux`) | <img src="images/ps-aux.png" width="600" /> |
| Load across 4 cores (`htop`) | <img src="images/htop.png" width="600" /> |

</details>

### 🛡️ Robustness (tested)

- 💥 **Image processing service killed** → restarted by the launcher. The count was **kept** in the tracking service.
- 💥 **Camera service killed** → restarted. Counted defects were re-aligned with the new revolution, with **no double counting**.
- ✅ Result at the end of the test: still **6 defects**.

---

## 💻 Code Highlights

**Zero-copy frame transfer: an 8-slot ring buffer in shared memory, with a seqlock**
```python
def yaz(self, yuva, kare, no):
    self.no[yuva] = -1                 # writing...
    np.copyto(self.dizi[yuva], kare)
    self.no[yuva] = no                 # reader checks this number: a half-written frame is never processed

# camera service
yuva = no % KARE_YUVA
alan.yaz(yuva, kare, no)
bag.yayinla("kare", {"no": no, "yuva": yuva, "t": t_kare, "t_al": t_al, "oturum": os.getpid()})
```

**Vectorized sub-pixel edge detection with a relative threshold**
```python
esik = ic_seviye + KENAR_ESIK_ORAN * (zemin - ic_seviye)        # relative threshold per row
koyu = p < esik[:, None]
j = np.argmax(koyu, axis=1)                                     # first pixel below the threshold
a_, b_ = p[r, j - 1], p[r, j]
konum = j - 1 + np.clip((a_ - esik) / np.maximum(a_ - b_, 1e-6), 0, 1)   # sub-pixel
...
sapma  = kayan_medyan((R - L) - W_nom, 5)                       # width profile deviation
hatali = (sapma < -esik_px) | (sapma > capak_esik_px)           # notch / burr
```

**Same defect in a later revolution? Check against the revolution period**
```python
tau  = t + (self.y_ref - y) / v                 # time of crossing the measurement line
fark = tau - self._gecis_tau(h["gecis"], v)
k    = int(round(fark / P))                     # revolutions in between
tol  = max(FAZ_TOLERANS_MIN_S, FAZ_TOLERANS_ORAN * P)
if abs(fark - k * P) <= tol:                    # fits a whole number of revolutions
    en_iyi = h                                  # same physical defect
...
if en_iyi["no"] is None and en_iyi["tur"] >= ONAY_TUR:
    self.onayli += 1
    en_iyi["no"] = self.onayli                  # counted as H1, H2, ...
```

**Watchdog: a crashed service is restarted, the others keep running**
```python
for s, p in surecler.items():
    if p.poll() is not None and kapat_neden is None:
        print(f"[baslat] {s} durdu (kod {p.returncode}): yeniden başlatılıyor.", flush=True)
        surecler[s] = baslat(s, env)
```

---

## 📁 Project Structure

```
Image-Processing-Based-Strip-Width-Measurement-and-Quality-Control-System/
├── src/
│   ├── baslat.py            # launcher + watchdog (starts the bus and 4 services)
│   ├── calistir.sh          # one command start, logs to ~/cikti_sistem.txt
│   ├── ayarlar.py           # ALL settings in one file
│   ├── mesaj_yolu.py        # message bus (broker) + Baglanti (pub/sub) + KareAlani (shared memory)
│   ├── kamera_servisi.py    # camera service (V4L2, focus/exposure, reconnect)
│   ├── isleme_servisi.py    # image processing service
│   ├── takip_servisi.py     # defect tracking, GOOD / NOT GOOD, summary
│   ├── arayuz_servisi.py    # UI service (12 Hz, heartbeats, metrik.csv)
│   ├── cekirdek_ms.py       # core split in two: GoruntuCekirdek / TakipCekirdek
│   ├── cekirdek.py          # measurement core (same as version 14)
│   ├── serit_lib.py         # image processing helpers
│   ├── ekran.py             # UI drawing
│   ├── test_video.py        # reproducible test on recorded videos
│   └── OKU_BENI.txt         # detailed usage notes (Turkish)
├── docs/
│   └── Serit_Genislik_Kontrol_Ara_Rapor.docx
├── images/                  # rig photos, UI, results, charts
├── requirements.txt
├── .gitignore
└── README.md
```

---

## 🚀 Getting Started

### 1. Install on the Raspberry Pi
```bash
sudo apt install python3-opencv python3-numpy v4l-utils
# (on a PC instead: pip install -r requirements.txt)
# copy the project from your PC
scp -r src pinar@<PI_IP>:~/serit_v14_mikroservis
```

### 2. Run
```bash
bash ~/serit_v14_mikroservis/calistir.sh      # starts everything, watches and restarts services
```
Or run each service in its own terminal (good for demos):
```bash
python3 mesaj_yolu.py      # 1. message bus
python3 kamera_servisi.py  # 2. camera
python3 isleme_servisi.py  # 3. image processing
python3 takip_servisi.py   # 4. tracking
python3 arayuz_servisi.py  # 5. UI
```

### 3. Calibrate (first time, and after any change in camera, light or belt)
With the belt turning at measurement speed and the light set as for measuring, press **`c`** in the UI. It takes about 15 s and is saved to `kalibrasyon.pkl`.

> ⚠️ After changing focus or exposure, **always calibrate again** with `c`.

### ⌨️ Keys (UI window selected)

| Key | Action | Key | Action |
|:---:|---|:---:|---|
| `c` | Calibrate | `r` | Reset counters |
| `o` / `l` | Focus + / − | `i` / `k` | Exposure + / − |
| `q` / `ESC` | Quit (tracking prints the summary) | | |

### ⚙️ Main settings (`ayarlar.py`)
```python
KAYNAK = 0                       # 0 = webcam, or a video path such as "/home/pinar/kayit3v.mp4"
KAMERA_GENISLIK, KAMERA_YUKSEKLIK = 1280, 720
ALT_SINIR_MM, UST_SINIR_MM = 6.40, 6.60   # GOOD range
NOMINAL_MM = 6.50
HATA_ESIK_MM_ARKA = 0.40         # defect threshold with backlight
HATA_ESIK_MM = 0.60              # defect threshold with front light
ISIK_DUZENI = "otomatik"         # "otomatik" | "arka" | "on"
ONAY_TUR = 2                     # a defect is counted after two revolutions
```

### 4. Test with a recorded video
```bash
python3 test_video.py ~/kayit3v.mp4 --beklenen 6 --tekrar 3
```
For an end-to-end test (bus + all services at real video speed), set `KAYNAK = "kayit3v.mp4"` in `ayarlar.py` and run `baslat.py`. The system stops by itself when the video ends.

### 📤 Outputs
- `hata_fotograflari/<date>/H1.jpg …`: the clearest photo of every defect
- `metrik.csv`: camera fps, processing fps, processing time (mean / p95), latency, dropped ratio, CPU, RAM, Pi temperature
- `~/cikti_sistem.txt`: console log with every new defect, warnings and the final summary

---

## 🔭 Next Steps

The current tests run at about **0.5–0.6 m/s**. With a webcam, faster speeds are limited by motion blur and by how far the belt moves between two frames. Planned work:

- 📸 **Line-scan camera**: thousands of single rows per second with microsecond exposure. Only the camera service changes, and the rectification step goes away.
- 🎛️ **Encoder triggering**: one row per fixed belt movement, so a revolution is always the same number of rows
- 📶 **Step-by-step speed tests** to find the highest speed with correct counting
- 💡 **Stronger, non-PWM line LED lighting**, fixed holders, an adjustable burr threshold and long-run tests

| Line rate | 0.1 mm / row | 0.2 mm / row |
|:---:|:---:|:---:|
| 10 kHz | 1 m/s | 2 m/s |
| 20 kHz | 2 m/s | 4 m/s |
| 50 kHz | 5 m/s | 10 m/s |

---

<div align="center">

👩‍💻 Developed by **[Pınar Ayer](https://github.com/Ayer8315)** · Engineering Design 3 · Advisor: Assoc. Prof. Dr. Oğuzhan Karahan · Kocaeli University, Faculty of Engineering

</div>
