#!/bin/bash
# Sistemi başlatır; konsol çıktısı ~/cikti_sistem.txt dosyasına da yazılır.
# Kullanım (Pi'de):  bash ~/serit_v14_mikroservis/calistir.sh
cd "$(dirname "$0")"
python3 -u baslat.py 2>&1 | tee ~/cikti_sistem.txt
