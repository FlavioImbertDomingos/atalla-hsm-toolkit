# The 3D animation

![The toolkit around a fleet of three Atallas, in seven scenes](img/atalla-toolkit-3d.gif)

`docs/3d/index.html` is an interactive 3D page that shows what the toolkit does in one 28-second loop.
The GIF above and the still `img/atalla-toolkit-3d.png` are rendered from the same page.

## Viewing it

| Where | How |
| --- | --- |
| GitHub Pages | Settings, Pages, source "Deploy from a branch", branch `main`, folder `/docs`. The page is then at `https://flavioimbertdomingos.github.io/atalla-hsm-toolkit/3d/` |
| Locally | Open `docs/3d/index.html` in a browser. It loads three.js from cdn.jsdelivr.net, so it needs internet access |

Drag to orbit, scroll to zoom, space to pause. The numbered buttons jump to a scene, and clicking the
progress bar jumps to that moment. "Auto camera" brings back the slow sweep after you have moved the view.

## What is in the scene

| Object | Stands for |
| --- | --- |
| Three appliances in the middle | `phx-hsm-01`, `phx-hsm-02`, `dal-hsm-01`, one fleet. The label shows the MFK check digits from `9A KEY`, and the pending MFK during a change |
| Tower on the left | an auth host running `probe_atalla.py` on a systemd timer |
| Screen on the right | atalla-exporter with Prometheus and Grafana; it lists each unit's MFK and the alert that is firing |
| Laptop at the front | the Ansible controller running `flavioimbertdomingos.atalla` |
| White cubes next to the laptop | the key inventory: four AKBs (two ZPKs, a CSC key, a MAC key), the same keys the demo story builds |
| Green dots | probe transactions: echo, MFK check, stored key, PIN translate |
| Blue dots | exporter scrapes: `00`, `9A ID`, `9A KEY` |
| Amber dots and rings | Ansible during the MFK change, and a pending MFK loaded on a unit |
| Cyan | the new MFK |

## The seven scenes

The scenes follow `demo/run.sh`, so everything in the animation is something the demo really does against
the mock.

| Time | Scene | What happens | What does it in the repo |
| --- | --- | --- | --- |
| 0 to 6 s | 1 Healthy fleet | All three units hold MFK `08D7B4`. Transactions and scrapes flow | `probe_atalla.py --expect-mfk-check 08D7B4 --generate --pin`, atalla-exporter |
| 6 to 11 s | 2 One unit on the wrong MFK | `dal-hsm-01` comes back from a restore with MFK `EB7A8D`. Its probe transactions come back red and the screen shows `AtallaFleetMfkDiverged` | `wrong-mfk` scenario; `fleet_compare` fails with `DIFFERS: mfk, mfk_vs_ceremony` |
| 11 to 12.5 s | 3 Back in line | The unit is put back on the right MFK | `fleet_compare` passes |
| 12.5 to 15.5 s | 4 New MFK loaded as pending | The security administrators load `422A26` as the pending MFK on each unit. Ansible checks every unit | `mfk_rotation -t preflight` |
| 15.5 to 19.5 s | 5 9E | Each key cube flies to a unit and comes back cyan: re-encrypted under the pending MFK, check digits verified | `atalla_mfk_translate`, play 2 of `mfk_rotation` |
| 19.5 to 25 s | 6 9F one unit at a time | Each unit's pending ring sinks into it, the unit turns cyan, and a ring pulse marks the new inventory being proven there before the next unit starts | `atalla_mfk_promote` with `serial: 1`, play 3 |
| 25 to 28 s | 7 Fleet on the new MFK | All units on `422A26`, nothing pending, change record written | play 4, `fleet_compare`, `key_inventory_check` |

## Regenerating the GIF

`scripts/render_animation.py` opens the page in headless Chromium, steps the animation clock frame by
frame through `window.renderAt(t)`, saves lossless frames and encodes the GIF with ffmpeg. Stepping the clock
means the result does not depend on how fast the machine renders.

```bash
pip install playwright && playwright install chromium      # and ffmpeg on PATH
python3 scripts/render_animation.py                         # about a minute; writes docs/img/
python3 scripts/render_animation.py --three-dir node_modules/three   # offline, after npm install three@0.170.0
```

Options: `--fps` (10), `--gif-width` (1000), `--colors` (160), `--still-at` (21 s, the PNG still),
`--frames-dir` to keep the frames.

The GIF uses a fixed camera. A moving camera changes every pixel of every frame and made the file about
fifteen times larger (29 MB against 1.5 MB). The interactive page keeps the slow sweep.

## Changing it

Everything is in `docs/3d/index.html`. The scene text and timings are in `PHASES` and `PROMOTE_AT` near the
top of the script; `renderAt(t)` sets the whole scene from the time alone, with no state carried between
frames, which is what lets the render script jump to any frame. After a change, rerun the render script and
commit the new GIF and PNG.
