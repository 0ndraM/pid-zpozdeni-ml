"""
Sběr dat o zpoždění spojů PID (Pražská integrovaná doprava).

Každých INTERVAL sekund stáhne dva veřejné GTFS-Realtime feedy z Golemio API:
  - trip_updates.pb      ... u každého jedoucího spoje zpoždění na jednotlivých zastávkách
  - vehicle_positions.pb ... poloha vozidla a pořadí zastávky, ke které právě jede

Pro zastávky, které už vozidlo projelo (stop_sequence < current_stop_sequence),
je zpoždění v trip_updates skutečně naměřené (ne predikované). Každý průjezd
(datum, spoj, pořadí zastávky) se uloží jen jednou; každé stažení zapíše nové
průjezdy do vlastního souboru data/raw/YYYY-MM-DD/zpozdeni_HHMMSS.csv.gz.

Které průjezdy už jsou uložené, si skript pamatuje v souboru --state
(pro každý spoj nejvyšší uložené pořadí zastávky). Díky tomu funguje i
opakované spouštění s --once (GitHub Actions).

Jednou denně navíc uloží z jízdního řádu (PID_GTFS.zip) soubory routes.txt
a stops.txt do data/gtfs/ (informace o linkách a zastávkách).

Spuštění:
    python sber_dat.py                 # běží, dokud ho nezastavíš (Ctrl+C)
    python sber_dat.py --interval 60   # jiný interval stahování
    python sber_dat.py --once          # jen jedno stažení (GitHub Actions)
"""

import argparse
import csv
import datetime as dt
import gzip
import io
import json
import signal
import sys
import time
import zipfile
from pathlib import Path

import requests
from google.transit import gtfs_realtime_pb2

TRIP_UPDATES_URL = "https://api.golemio.cz/v2/vehiclepositions/gtfsrt/trip_updates.pb"
VEHICLE_POSITIONS_URL = "https://api.golemio.cz/v2/vehiclepositions/gtfsrt/vehicle_positions.pb"
GTFS_STATIC_URL = "https://data.pid.cz/PID_GTFS.zip"

COLUMNS = [
    "observed_at",      # čas snímku feedu (UTC, ISO)
    "start_date",       # datum spoje dle jízdního řádu (YYYYMMDD)
    "start_time",       # plánovaný čas odjezdu spoje z výchozí zastávky (HH:MM:SS, může být > 24h)
    "trip_id",
    "route_id",
    "stop_sequence",    # pořadí zastávky na trase
    "stop_id",
    "arrival_delay",    # zpoždění příjezdu [s], záporné = náskok
    "departure_delay",  # zpoždění odjezdu [s]
    "vehicle_id",
]

running = True


def log(msg):
    print(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def fetch(url, timeout=60, retries=3):
    last_err = None
    for attempt in range(retries):
        try:
            r = requests.get(url, timeout=timeout, headers={"User-Agent": "ml-semestralni-prace/1.0"})
            r.raise_for_status()
            return r.content
        except Exception as e:  # noqa: BLE001 - síťové chyby chceme jen zalogovat a zkusit znovu
            last_err = e
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"Nepodařilo se stáhnout {url}: {last_err}")


def parse_feed(raw):
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(raw)
    return feed


def save_static_gtfs(data_dir: Path):
    """Uloží routes.txt a stops.txt z aktuálního jízdního řádu (jednou za den)."""
    out_dir = data_dir / "gtfs"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = out_dir / f".stazeno_{dt.date.today():%Y-%m-%d}"
    if stamp.exists():
        return
    log("Stahuji statický jízdní řád (PID_GTFS.zip)...")
    raw = fetch(GTFS_STATIC_URL, timeout=300)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for name in ("routes.txt", "stops.txt"):
            (out_dir / name).write_bytes(z.read(name))
    for old in out_dir.glob(".stazeno_*"):
        old.unlink()
    stamp.touch()
    log("Jízdní řád uložen do data/gtfs/.")


def collect_once(data_dir: Path, saved: dict) -> int:
    tu_feed = parse_feed(fetch(TRIP_UPDATES_URL))
    vp_feed = parse_feed(fetch(VEHICLE_POSITIONS_URL))

    observed_at = dt.datetime.fromtimestamp(tu_feed.header.timestamp, dt.timezone.utc).isoformat()

    trip_updates = {}
    for e in tu_feed.entity:
        if e.HasField("trip_update"):
            tu = e.trip_update
            trip_updates[(tu.trip.start_date, tu.trip.trip_id)] = tu

    rows = []
    for e in vp_feed.entity:
        if not e.HasField("vehicle"):
            continue
        v = e.vehicle
        if not v.HasField("current_stop_sequence"):
            continue
        key = (v.trip.start_date, v.trip.trip_id)
        tu = trip_updates.get(key)
        if tu is None:
            continue
        skey = f"{key[0]}|{key[1]}"
        last = saved.get(skey, 0)
        for stu in tu.stop_time_update:
            # jen zastávky, které vozidlo už projelo (-> naměřené zpoždění)
            # a které ještě nejsou uložené
            if not last < stu.stop_sequence < v.current_stop_sequence:
                continue
            saved[skey] = max(saved.get(skey, 0), stu.stop_sequence)
            rows.append([
                observed_at,
                tu.trip.start_date,
                tu.trip.start_time,
                tu.trip.trip_id,
                tu.trip.route_id,
                stu.stop_sequence,
                stu.stop_id,
                stu.arrival.delay if stu.HasField("arrival") else "",
                stu.departure.delay if stu.HasField("departure") else "",
                v.vehicle.id,
            ])

    if rows:
        now = dt.datetime.now()
        day_dir = data_dir / "raw" / f"{now:%Y-%m-%d}"
        day_dir.mkdir(parents=True, exist_ok=True)
        # nový malý soubor pro každé stažení (v gitu se tak žádný soubor nepřepisuje)
        with gzip.open(day_dir / f"zpozdeni_{now:%H%M%S}.csv.gz", "wt", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(COLUMNS)
            w.writerows(rows)
    return len(rows)


def load_state(path: Path) -> dict:
    if path.exists():
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_state(path: Path, saved: dict):
    # zapomene spoje starší než 2 dny, aby stav nerostl donekonečna
    limit = (dt.date.today() - dt.timedelta(days=2)).strftime("%Y%m%d")
    for k in [k for k in saved if k[:8] < limit]:
        del saved[k]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(saved, f)
    tmp.replace(path)


def main():
    global running
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--interval", type=int, default=120, help="interval stahování v sekundách (výchozí 120)")
    p.add_argument("--data-dir", default="data", help="kam ukládat data (výchozí ./data)")
    p.add_argument("--once", action="store_true", help="stáhnout jen jednou a skončit")
    p.add_argument("--state", default="state/ulozeno.json.gz", help="soubor s pamětí uložených průjezdů")
    args = p.parse_args()

    data_dir = Path(args.data_dir)

    def stop(*_):
        global running
        running = False
        log("Ukončuji po dokončení aktuálního stažení...")

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    state_path = Path(args.state)
    saved = load_state(state_path)
    total = 0
    log(f"Start sběru, interval {args.interval} s, data -> {data_dir.resolve()}")
    while running:
        t0 = time.time()
        try:
            save_static_gtfs(data_dir)
        except Exception as e:  # noqa: BLE001 - jízdní řád zkusíme znovu příště, sběr pokračuje
            log(f"CHYBA při stahování jízdního řádu: {e}")
        try:
            n = collect_once(data_dir, saved)
            save_state(state_path, saved)
            total += n
            log(f"+{n} průjezdů (celkem v tomto běhu {total})")
        except Exception as e:  # noqa: BLE001 - sběr nesmí spadnout kvůli jednomu výpadku
            log(f"CHYBA: {e}")
        if args.once:
            break
        while running and time.time() - t0 < args.interval:
            time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())
