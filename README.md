# Garage Plate Logger

Logs every vehicle that enters or leaves a car or bike service center. For each vehicle it
saves a snapshot, reads the Indian number plate, and records the time, so you can see who
is inside right now and how long each vehicle stayed.

- Works from **RTSP cameras / NVR channels** (several at once) or from **uploaded photos** for testing
- Reads Indian plates, including two-row bike plates and BH-series
- Entry/exit matching: an exit closes the open visit for the same plate
- Dashboard, searchable vehicle log with CSV export, and a review queue for unreadable plates
- Runs on a normal laptop CPU. No GPU needed.

> **Security: there is no login.** Anyone who can open the page can see plates and camera
> pictures. Run it on a private network only, and never expose it to the internet.

## Requirements

- Python **3.11 or 3.12** (64-bit)
- Windows, Linux or macOS
- Internet on the **first run only**, to download the plate-detection models

## Install

Windows (PowerShell):

```powershell
git clone <repo-url> Garage
cd Garage
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If PowerShell blocks the activate script, run once:
`Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned`

Linux / macOS:

```bash
git clone <repo-url> Garage
cd Garage
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

Tip: if you keep the project inside OneDrive, Dropbox or Google Drive, create the venv outside
the synced folder (for example `python -m venv C:\venvs\garage`), because it has thousands of files.

## Run

```
uvicorn garage.app:app
```

Open <http://localhost:8000>. Add `--reload` while developing, or `--host 0.0.0.0` to open it
from another computer on your network (see the security note above). Stop with `Ctrl + C`.

The first photo or video you process is slow while the models download and load. After that it
takes a few seconds per photo on CPU.

## Using it

| Page | What it is for |
|---|---|
| **Dashboard** | Vehicles inside now, entries and exits today, average time in service, hourly chart, recent activity, camera status |
| **Vehicles** | Full log. Search by plate, filter by date and status, export CSV, click a row for snapshots and to correct a plate |
| **Upload & Test** | Try the reader on **photos or a video**. Several photos of one vehicle are read together. A video is scanned for its clearest plate frames. Choose Entry or Exit and an optional time to test visit matching |
| **Review Queue** | Unreadable or low-confidence plates. Type the correct plate and save |
| **Cameras** | Add and manage RTSP streams |

Records created from uploads are marked **test** and can be removed with "Clear test data".

### Adding a camera

1. Open **Cameras**, enter a name, and choose whether the camera watches **Entry** or **Exit** traffic.
2. Paste the stream URL and press **Test connection**. You should see a frame from the camera.
3. Press **Save camera**, then switch **Run detection** on. Cameras with detection off are saved but idle.

Typical RTSP addresses (check your camera or NVR manual):

| Device | URL pattern |
|---|---|
| Hikvision | `rtsp://user:pass@IP:554/Streaming/Channels/101` |
| Dahua / CP Plus | `rtsp://user:pass@IP:554/cam/realmonitor?channel=1&subtype=0` |
| Generic | `rtsp://user:pass@IP:554/stream1` |
| Laptop webcam (for testing) | `0` |

If the password contains special characters such as `@` or `#`, URL-encode them (`@` becomes `%40`).
Passwords are hidden in the UI, but they are stored in the local database, so keep `data/` private.

### How video and live detection work

Video is harder than photos: frames are blurred by motion, the vehicle is often far away, and the
plate is only large and sharp for a moment. So the system does **not** read every frame:

1. **Scan (cheap):** find the plate box in every sampled frame and score it by size, detector
   confidence and sharpness.
2. **Read (full):** run the complete plate reader on only the best few frames.
3. **Vote:** combine those readings into one plate.

For an uploaded video this runs in the background with a progress bar, and the result shows which
frames were chosen. For a live camera, each camera watches for motion, keeps the frames while
something moves, and runs the same scan, read and vote when the movement stops, then records one
entry or exit with a snapshot. Notes:

- Only vehicles with a readable plate are logged. Motion with no plate found only appears in the log file.
- Each camera has one fixed direction (Entry or Exit).
- Aim the camera so plates are large and sharp in the frame. Camera placement affects accuracy more than any setting.
- Use the camera's **main stream** (full resolution), not the low-resolution sub-stream. A plate needs roughly 100 pixels of width to read reliably.
- Set the camera's shutter fast (about 1/500 s or quicker) and turn off heavy compression or "smart" codecs if you can. Motion blur cannot be fixed in software.
- At night use IR or a good light on the gate. Reflective plates glare under direct headlights.

## Configuration

Edit `config.yaml` and restart.

| Setting | Meaning |
|---|---|
| `timezone` | Used for "today" and the times shown |
| `anpr.use_paddle` | `true` to also use PaddleOCR (install `requirements-paddle.txt` first) |
| `anpr.roi` | Part of the frame to search, as fractions `[x1, y1, x2, y2]`. Narrow it to the gate lane to avoid false reads |
| `plate.min_confidence` | Reads below this go to the Review Queue |
| `plate.duplicate_cooldown_sec` | The same plate and direction is not logged twice within this time |
| `cameras.*` | Motion sensitivity, timing and how many frames are read for live detection |
| `video.*` | Frames scanned per second, maximum seconds, and frames read for uploaded videos |

## Data, logs and privacy

Everything is stored locally:

| Path | Contents |
|---|---|
| `data/garage.db` | Vehicles, events, cameras (SQLite) |
| `data/snapshots/` | Vehicle photos and plate crops |
| `logs/garage.log` | Application log: uploads, OCR results, camera events, errors |

Number plates and vehicle photos are personal data. These folders are git-ignored. Do not commit
or share them, and decide how long you keep snapshots.

## Tests and accuracy checks

```
python -m pytest -q
```

To measure accuracy on your own photos: put images in `test_images/`, copy
`ground_truth.example.csv` to `ground_truth.csv`, list the true plates, then run
`python evaluate.py -v`.

## Troubleshooting

| Problem | Fix |
|---|---|
| Errors about `cv2` after install | Uninstall other OpenCV builds, keep only the contrib one: `pip uninstall -y opencv-python opencv-python-headless` then `pip install -r requirements.txt` |
| First upload takes very long | Models are downloading. Wait, and check the internet connection |
| Camera test says it could not open the stream | Check URL, login, and that the computer can reach the camera. Try the URL in VLC first |
| A plate is read wrongly | Use the Review Queue to correct it. Check the debug view on Upload & Test. Narrow `anpr.roi` |
| Something fails and you need details | Look at the end of `logs/garage.log` |

## Project layout

```
garage/
  app.py             web API and pages
  camera_worker.py   RTSP capture, motion bursts, background reading
  anpr/              plate detection, OCR and Indian plate rules
  plate_rules.py     validity checks used by the app
  voting.py          combine several readings of one vehicle
  visits.py          entry/exit matching
  storage.py         SQLite schema
  runtime.py         config, logging, shared models
  static/            HTML, CSS, JavaScript
tests/               automated tests
evaluate.py          accuracy check on labelled photos
config.yaml          settings
```

## Credits

The plate recognition engine in `garage/anpr/` is adapted from an earlier internal project (Grainotch).
It uses [fast-alpr](https://github.com/ankandrew/fast-alpr) models (`open-image-models`, `fast-plate-ocr`)
and optionally [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR).
