# Predikce zpoždění MHD (PID) – semestrální práce

Semestrální práce z předmětu Strojové učení: predikce zpoždění spojů Pražské integrované dopravy
z vlastního datasetu sestaveného z otevřených realtime dat PID (Golemio API).

## Soubory
- `semestralni_prace_zpozdeni_MHD.ipynb` – notebook s 9 povinnými částmi práce
- `sber_dat.py` – sběr realtime dat o zpoždění
- `.github/workflows/sber.yml` – automatický sběr v GitHub Actions
- `data/raw/YYYY-MM-DD/` – nasbíraná data (průjezdy spojů zastávkami se zpožděním)
- `data/gtfs/` – linky a zastávky z jízdního řádu PID
- `requirements.txt` – potřebné knihovny

## Sběr dat
Sběr běží v **GitHub Actions** (karta *Actions* → *Sběr dat PID*), nezávisle na počítači.
Jeden běh trvá ~5 h 20 min: každé 2 minuty stáhne realtime feed PID a zhruba každých 10 minut
commitne nové průjezdy do `data/raw/`. Na konci sám spustí další běh, takže sběr je nepřetržitý.
Hodinový plán (cron) je jen pojistka, kdyby se řetěz přerušil.
Paměť už uložených průjezdů je v cache Actions (aby se data neukládala dvakrát).

- Zastavení: karta *Actions* → *Sběr dat PID* → `⋯` → *Disable workflow* a zrušit běžící běh (*Cancel run*).
- Ruční spuštění: tamtéž *Run workflow*.
- Lokální stažení nových dat: `git pull`.

Lokálně lze sběr spustit i ručně (`./venv/bin/python sber_dat.py`), ale ne současně s Actions
do stejného repozitáře.

## Spuštění notebooku
```bash
git clone https://github.com/0ndraM/pid-zpozdeni-ml.git
cd pid-zpozdeni-ml
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
./venv/bin/jupyter notebook semestralni_prace_zpozdeni_MHD.ipynb
```
Notebook z `data/raw/` sestaví dataset (doplní informace o linkách, zastávkách a počasí z Open-Meteo)
a uloží ho do `data/dataset_zpozdeni.csv.gz`. Data jsou veřejně v tomto repozitáři, takže výsledky
jdou zopakovat.
