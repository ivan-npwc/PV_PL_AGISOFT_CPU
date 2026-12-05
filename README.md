# Seals in Agisoft Metashape: 2D and 3D plugins (CPU)

**English** | [Русский](README.ru.md)

## What it is and what you get

Two plugins for Agisoft Metashape Professional find seals on the project's orthomosaic and measure each animal in 3D. Everything runs on the CPU (no graphics card needed), directly in the open project: there is no need to export the orthomosaic or the model by hand.

- **Seals → 2D** finds the seals on the orthomosaic and draws the outline of each one. You get the count, coordinates, length, width and area of every animal.
- **Seals → 3D** takes these outlines and the 3D model (or DEM) of the same site. You get the length along the back, width, height above the ground, cross-section profiles, volume, girth and a mass estimate, plus 3D lines and 3D bodies of the seals that you can inspect in the Model view.

All results are added to the project as shape layers with attributes and are saved to a separate folder next to the project: CSV tables, KML for GIS, pictures for checking, 3D bodies in PLY. On a test site flown at 20 m, finding 56 seals took about a minute and the 3D measurements a few seconds.

```mermaid
flowchart LR
    O["Project<br>orthomosaic"] --> P2["Seals → 2D<br>detection"]
    P2 --> L["“Seals …” layer<br>outlines + seals.csv, seals.kml"]
    L --> P3["Seals → 3D<br>measurement"]
    M["3D model<br>or DEM"] --> P3
    P3 --> R["Sizes in attributes<br>3D lines and 3D bodies<br>seals3d.csv, profiles.csv, bodies.ply"]
```

## Requirements

You need a Windows computer with Metashape Professional, the plugin folder with the models, and a project with an orthomosaic already built; for 3D also a 3D model or a DEM.

| What | Details |
| --- | --- |
| Computer | Windows, an ordinary CPU; no graphics card needed. More cores means faster (all cores are used by default) |
| Software | Agisoft Metashape Professional (the Standard edition has no Python scripting) |
| Plugin folder | this repository, `PV_PL_AGISOFT_CPU` (a clone or an unpacked ZIP): the code and the `models` folder with three models |
| Models | `water_land` (land/water), `seal_seg` (seals), `seal_refine` (precise outline), two files each: `.onnx` and `.json` |
| For the 2D plugin | a project (`.psx`) with a built orthomosaic, flown at 20–60 m |
| For the 3D plugin | in the same chunk: a 3D model (Build Model; best) or a DEM, and a layer of seal polygons (usually from the 2D plugin) |
| Installation | run the installer once as administrator (next section) |

Save the project before running the plugins: result folders are created next to the project file. If the project has not been saved, results go to `C:\Users\<user>\Seals_results`.

## Installation (once)

Installation takes a few minutes: the installer adds the required libraries to Metashape's built-in Python and registers the **Seals** menu. The code and the models stay in the plugin folder.

1. Get the repository: `git clone`, or **Code → Download ZIP** on GitHub and unpack it. Put the folder where it will stay: Metashape loads the plugin from it by its full path. If you move the folder later, run the installer again.
2. Close Metashape.
3. In the `PV_PL_AGISOFT_CPU` folder, right-click `install_metashape.bat` → **Run as administrator**. Administrator rights are needed because Metashape is installed in `Program Files`.
4. The installer does three things:
   - installs the `numpy`, `onnxruntime` and `opencv` libraries into Metashape's built-in Python (internet access required);
   - puts a small loader into `%LOCALAPPDATA%\Agisoft\Metashape Pro\scripts\` so that the menu appears every time Metashape starts;
   - checks the models and the CPU speed; it should end with `All OK`.
5. Start Metashape. A **Seals** menu appears in the menu bar with two items:
   - **2D: Detect seals on orthomosaic (CPU)...**
   - **3D: Measure seals, 3D lines and bodies (CPU)...**

**Updating the models.** Copy the new `water_land`, `seal_seg`, `seal_refine` files (`.onnx` and `.json` with the same name) into `PV_PL_AGISOFT_CPU\models`, replacing the old ones. Nothing needs to be reinstalled: the models are read on every run.

**Updating the plugin code.** Update the plugin folder (`git pull`, or a new ZIP over the old folder), then press **Reload code** (bottom left) in either plugin window, or restart Metashape.

## 2D plugin: finding seals on the orthomosaic

The plugin works in three steps: model 1 finds land and water, model 2 looks for seals on land, model 3 refines the outline of each seal. The orthomosaic is read directly from the project in large blocks; duplicates at the seams between windows are removed automatically.

**Running it**

1. Open the project and make the chunk with the orthomosaic active.
2. If needed, limit the area: draw one or more polygons in the Ortho view (Draw Polygon), select them and tick "only inside selected polygons" in the plugin window.
3. Menu **Seals → 2D: Detect seals on orthomosaic (CPU)...**
4. Check the parameters (table below). The line below the parameters shows the orthomosaic resolution, the resolution at which seals will be searched for, and which models were found in the folder.
5. Press **Detect**. A progress window shows the stage, the number of seals found and the time left; **Stop** interrupts the run. For each block of the orthomosaic Metashape briefly shows its own export window (usually 1–3 times). This is normal and cannot be hidden.
6. The result window shows the number of seals, the layer name and the folder with the files. **Open results folder** opens the folder; **Measure these seals in 3D...** opens the 3D plugin with this layer straight away.

**Window parameters** (remembered between runs)

| Parameter | Default | What it does and when to change it |
| --- | --- | --- |
| Models folder | `PV_PL_AGISOFT_CPU\models` | folder with the three models; point it to another folder to compare model versions |
| Typical seal length (as annotated), m | 1.3 | typical length of a seal in the imagery. The plugin uses it to choose the scale at which the models saw seals during training (about 4 mm/px for detection and 2.6 mm/px for the outline at 1.3 m). Change it only if the seals on the site are clearly larger or smaller (another species, many pups) |
| Confidence threshold | 0.35 | lower finds more seals but also more false ones (rocks, seaweed); higher does the opposite. Each seal's confidence is written to the `conf` attribute, so you can also filter more strictly later, in the table |
| Model 1: search on land only | on | search only on and near land: faster (open water is skipped) and fewer false detections on water |
| water model resolution, cm/px | 10 | detail of the land map; no need to change it |
| buffer around land, m | 3 | margin around land so that seals at the water's edge are not lost |
| remove seals in water | off | on: seals whose centre is in water are removed; off: they are kept and marked `on_land = 0` (safer: the decision stays with you) |
| add "Land" layer | on | a land layer for checking model 1 |
| Model 3: refine contours | on | precise outline of every seal; without it the outlines are coarser and the length and area less accurate |
| add coarse contours layer | off | an extra layer with the coarse outlines of model 2, to compare with the refined ones |
| CPU threads | all cores | fewer if you need to keep working on the computer at the same time |
| only inside selected polygons | off | search only inside the selected polygons (step 2) |

## 2D plugin output

Each seal found is one polygon in the layer **"Seals <date time> (n=<number>)"**; the number in the layer name is the count. Every run creates a new layer and leaves the old ones untouched.

**Layers in the project**

- **Seals …**: seal outlines; this is the layer the 3D plugin takes.
- **Land …**: land according to model 1 (if enabled), to check where seals were searched for.
- **Seals coarse contours …**: coarse outlines of model 2 (if enabled).

**Attributes of each polygon**

| Attribute | Meaning |
| --- | --- |
| `conf` | model confidence, 0–1 |
| `length_m`, `width_m` | length and width of the outline (minimum-area bounding rectangle), m |
| `area_m2` | outline area, m² |
| `refined` | 1: outline refined by model 3; 0: the coarse outline was kept |
| `on_land` | 1: centre on land; 0: in water according to model 1 |

**Files**, in the folder `<project>_seals\2D_<date>_<time>\` next to the project:

| File | Contents |
| --- | --- |
| `seals.csv` | one row per seal: number, centre coordinates `x`, `y` (in the orthomosaic coordinate system; for WGS 84, longitude and latitude) and all attributes. The ";" delimiter lets the file open directly in Excel |
| `seals.kml` | seal (and land) outlines in WGS 84 with attributes, for Google Earth, QGIS, ArcGIS |
| `run.json` | run parameters, models used, statistics, layer names |
| `summary.txt` | text of the result window |

The date and time in the folder name match the layer name, so a layer in the project is easy to match with its files. Layers are kept in the project only after **File → Save** (Ctrl+S).

## 3D plugin: measurements and 3D shapes

The 3D plugin measures every seal polygon on the 3D surface of the site. A ring of ground is taken around the seal (neighbouring seals excluded), a ground plane is fitted to it, and all heights are measured from that plane. Then the body axis and cross-sections every 2 cm are built; lengths, widths, heights, volume and girth are derived from them.

**Running it**

1. The active chunk must contain a layer of seal polygons (usually "Seals …" from the 2D plugin) and a 3D model or a DEM. You can correct the polygons by hand first: delete false ones, move vertices.
2. Menu **Seals → 3D: Measure seals, 3D lines and bodies (CPU)...**, or the **Measure these seals in 3D...** button in the result window of the 2D plugin.
3. In the **Measure** group choose the layer and the surface (the newest "Seals …" layer and the active model are preselected) and press **Measure**.
4. The model is exported once (Metashape briefly shows its export window), then the seals are measured one by one, usually in seconds for the whole site.
5. The result window shows how many seals were measured (ok / warn / bad), the medians of length, width, height, volume and mass, the folder with the files and the 3D view buttons.

The top group of the window, **Show in the 3D window**, does not measure anything: its buttons only switch the view (see "Viewing the results in Metashape").

**Window parameters** (remembered between runs)

| Parameter | Default | What it does and when to change it |
| --- | --- | --- |
| Seal polygons (2D masks) | newest "Seals …" | any polygon layer, including one drawn by hand or imported |
| 3D surface | active model | a model (mesh) gives the most accurate relief of the back; use a DEM if there is no model |
| Height grid cell, cm | 1 | step of the height grid; finer makes no sense, model detail is usually 2–6 cm |
| Ground ring around the seal, cm | 12–45 | where the ground is taken from. The inner 12 cm are skipped: there the model "drapes" from the body to the ground and lifts the ground. On coarse models (flown at 60 m) the inner offset can be increased |
| Cross-section step, cm | 2 | spacing of the profiles along the body |
| Density for mass estimate, kg/m3 | 1000 | mass = volume × density; tune it on weighed animals |
| only selected polygons | off | measure only the selected polygons of the layer |
| write results to polygon attributes | on | add the main sizes to the polygon attributes |
| 3D lines | on | 3D line layers: outline, back line, cross-section rings, highest point |
| 3D model of seal bodies, mesh step | on, 2 cm | a new model in the chunk with the seal bodies, and a PLY file; a 1 cm step is smoother but has 4 times more triangles |
| save QA pictures | on | height map pictures for checking every seal |

## 3D plugin output

The 3D plugin adds the sizes to the attributes of the seal polygons, creates three layers of 3D lines and a new 3D model of the seal bodies, and saves all numbers to the folder `<project>_seals\3D_<date>_<time>\`.

**Polygon attributes** (in the input "Seals …" layer)

| Attribute | Meaning |
| --- | --- |
| `L3D_m` | length along the back in 3D, m |
| `Lax_m` | length along the body axis (in plan), m |
| `Wmax_m` | largest width across the body, m |
| `Hmax_m` | largest height above the ground, m |
| `V_m3` | body volume, m³ |
| `M_kg` | mass estimate, kg (volume × density) |
| `status3d`, `flags3d` | measurement quality: `ok` / `warn` / `bad` and the reasons (table below) |

**3D line layers** (with heights; visible in the Model view and in the Ortho view)

- **Seals 3D outlines …** (yellow): the seal outline draped on the surface.
- **Seals 3D back lines + Hmax …** (red): the back line and a vertical "pin" from the ground to the highest point.
- **Seals 3D section rings …** (magenta): closed cross-section rings at 10, 20 … 90 % of the length and at the widest point, running over the back, down the sides and back along the ground.

**Model "Seals 3D bodies …"**: a new model in the chunk; the original site model is kept. Each seal is a closed body between the surface and the ground, and its volume equals the measured volume. The top is coloured by height above the ground (0–40 cm), the base by status: green `ok`, yellow `warn`, red `bad`.

**Files**

| File | Contents |
| --- | --- |
| `seals3d.csv` | one row per seal with all measurements (main columns in the table below) and the centre coordinates: `x`, `y` in metres (the UTM zone for projects in WGS 84), `lon`, `lat` |
| `profiles.csv` | profiles along each seal every 2 cm: position (m and fraction of length), width, height, cross-section area |
| `qa_01.png` … | height maps for checking, 64 seals per picture: colour is height 0–40 cm, white is the outline, red the axis, magenta the widest cross-section, grey the neighbours, the bar is 0.5 m, label colour is the status |
| `bodies.ply` | 3D seal bodies in real coordinates; open in CloudCompare, MeshLab, Blender |
| `run.json`, `summary.txt` | parameters, statistics, names of the created layers and model; text of the result window |

**Main columns of `seals3d.csv`**

| Column | Meaning |
| --- | --- |
| `L_2D_m` | outline length in plan (minimum-area bounding rectangle) |
| `L_axis_m`, `L_mid_m` | length along the body axis / along the curved mid-line |
| `L_3D_dorsal_m` | length along the back including heights; the closest to the animal's body length |
| `W_max_m`, `W_max_pos` | largest width and its position (0 is one end, 1 the other) |
| `W10_m` … `W90_m` | width at 10 … 90 % of the length |
| `H_max_m`, `H_p99_m`, `H_mean_m` | height above the ground: maximum, 99th percentile, mean |
| `H10_m` … `H90_m` | height of the back at 10 … 90 % of the length |
| `area_m2`, `perimeter_m` | outline area and perimeter |
| `V_hf_m3` | volume between the body surface and the ground; the main volume |
| `V_ell_m3` | volume from elliptic cross-sections (for comparison) |
| `G_ell_max_m` | largest girth (ellipse from the width and height of the cross-section) |
| `S_dorsal_m2` | area of the visible back surface |
| `M_est_kg` | mass estimate |
| `heading_deg` | direction of the body axis, 0–180° from north; the profiles run in this direction |
| `ground_*`, `slope_*` | quality of the surrounding ground: points, sectors, roughness, slope |
| `n_touching`, `min_gap_m` | neighbours closer than 5 cm and the distance to the nearest one |
| `status`, `flags` | measurement quality |

**Statuses and flags**

| Flag | Meaning |
| --- | --- |
| `mesh_holes` | the model covers less than 90 % of the outline (holes in the surface) |
| `ground_partial` | ground was found on fewer than 8 of 12 sides (seal at the edge, among neighbours) |
| `ground_rough` | uneven ground around (rocks), spread over 3 cm |
| `below_ground` | more than 10 % of the body is below the ground plane |
| `touching` | a neighbour closer than 5 cm; the outlines may have merged |
| `steep` | ground slope over 20° |
| `no_ground` | no ground around; heights are unreliable |

`ok` means no flags; `warn` means there are flags and the measurement can be used with care; `bad` means there is no ground or the model covers less than 60 % of the outline, and such seals are better excluded.

## Viewing the results in Metashape

Outlines are easiest to check on the orthomosaic; 3D lines and bodies in the Model view. The simplest way to switch the 3D view is with the buttons of the 3D plugin.

**On the orthomosaic (Ortho view)**

1. Double-click **Orthomosaic** in the Workspace pane.
2. The layers are under **Chunk → Shapes**; the check box next to a layer shows or hides it.
3. Click a seal outline: its attributes are shown in the **View → Panes → Properties** pane.
4. A false outline can be deleted (Delete), an inaccurate one corrected by moving its vertices, and a missed seal drawn by hand (Draw Polygon) in the same layer. The 3D plugin will then measure the corrected layer.

**In 3D (Model view)**: the buttons at the top of the 3D plugin window (or in its result window):

- **Site model + seal lines**: the textured site model with the latest 3D lines on the seals: yellow outlines, red backs, magenta rings.
- **Seal bodies only**: only the seal bodies in Shaded mode (colour = height above the ground) together with the cross-section rings.

Metashape shows one model at a time; the buttons only change which one is shown and delete nothing. Rotate with the left mouse button, zoom with the wheel. The same by hand: choose the model in the Workspace, turn shapes on with **Model → Show/Hide Items → Show Shapes**, and set the mode in **Model → View Mode**.

**Outside Metashape.** `seals.kml` opens in Google Earth and GIS, `bodies.ply` in CloudCompare or MeshLab, `qa_01.png` in any image viewer. The layers can be brought back into the project (or into another one) with **File → Import → Import Shapes…** from `seals.kml`.

## Using the results

A single run gives the count, the size structure and a map of the haul-out; all tables open in Excel, R or GIS without conversion.

| Task | What to use | How |
| --- | --- | --- |
| Count on the haul-out | the "Seals … (n=…)" layer, `seals.csv` | number of rows = number of seals on land. If in doubt, drop rows with low `conf` or `on_land = 0`. Animals swimming in the water are not counted |
| Size structure | `L_3D_dorsal_m` from `seals3d.csv` (without 3D, `length_m` from `seals.csv`) | length histogram, shares of size classes (pups / juveniles / adults by your own limits), median for the site. Use rows with status `ok` (and `warn` after checking) |
| Mass and body condition | `V_hf_m3`, `M_est_kg`, `G_ell_max_m`, `W_max_m` | mass estimate and body condition indices (girth or volume at a given length) for comparing seasons and haul-outs. Absolute mass is reliable after the density has been tuned on weighed animals |
| Map and distribution | `seals.kml`, `lon`/`lat` from the tables, `min_gap_m`, `heading_deg` | load into QGIS/ArcGIS: where the seals lie, density, distances between animals, groups, body orientation |
| Monitoring over years | run folders with `run.json` | the same parameters and models give comparable numbers; `run.json` records what each result was made with |
| Reports and figures | `summary.txt`, `qa_01.png`, 3D bodies | short run summaries, height maps for appendices, Model view screenshots for presentations |
| Manual annotation | the "Seals …" layer | ready outlines as a starting point: correcting mistakes is faster than outlining everything from scratch |

The tables are linked: the `label` column in `seals3d.csv` and `profiles.csv` is the polygon name in the layer, and its number matches `id` in `seals.csv` (`seal_5` is row 5), so the 2D and 3D sizes and the profiles are tied to a specific seal on the map.

## Quality and limitations

The result is automatic annotation: on every new site it is worth a quick review, especially outlines on a complex background and 3D measurements with status `warn` or `bad`.

**What to check after a run**

- Scroll through the "Seals …" layer over the orthomosaic: false detections (dark rocks, seaweed, shadows) usually have a low `conf`.
- If no seals were found in some part of the site, turn on the "Land …" layer: model 1 may have taken land for water.
- Seals lying close together: two animals may merge into one outline (unusually large length and area, the `touching` flag in 3D), or one animal may be split in two.
- In 3D, open `qa_01.png` and look at seals with status `warn` / `bad` and with unusual length, height or volume.

**Limitations**

- The models were trained on seals (*Phoca*) in imagery flown at 20–60 m. Check other species, and orthomosaics much coarser or finer than this range, with particular care.
- Only seals on land and in shallow water, visible from above, are counted; animals swimming in the water are not.
- 3D heights depend on the model quality: on models with large triangles (flown high) the heights of small animals and pups are underestimated.
- Rocks and a steep slope around a seal make the ground plane less reliable; such measurements are flagged `ground_rough` or `steep`.
- `L_3D_dorsal_m` is the length along the back in the pose the animal is lying in; for a bent body the mid-line length `L_mid_m` and the axis length `L_axis_m` differ.
- Mass is a "volume × density" estimate; without calibration on weighed animals, use it for comparisons rather than as an absolute value.
- The profile direction (0 → 1) follows the azimuth of the body axis, not head to tail.

On the test site the 3D measurements were compared with an earlier calculation on the same outlines: the medians of width, height and volume agreed within 1–4 %, and the length along the back came out 3 % larger because of weaker smoothing of the back profile.

## Troubleshooting

The plugin writes almost all errors to the Metashape console: **View → Panes → Console**. The error text from there is the most useful thing to attach to a problem report (GitHub Issues).

| What you see | What to do |
| --- | --- |
| "Metashape Pro python.exe not found" during installation | Metashape is installed in a non-standard folder: open `install_metashape.bat` in Notepad and set the full path to `python.exe` from the Metashape folder in the line `set "MSPY="` |
| No **Seals** menu | run `install_metashape.bat` as administrator and restart Metashape; the console should show the line "Seals plugins (PV_PL, CPU): 2D and 3D loaded" |
| "Missing Python packages" | run `install_metashape.bat` as administrator once more |
| "The active chunk has no orthomosaic" | choose the chunk with the orthomosaic (double-click it in the Workspace) or build one |
| The Measure button of the 3D plugin is disabled | the chunk has no polygon layer (run the 2D plugin first) or neither a model nor a DEM (Workflow → Build Model) |
| No seals found in part of the site | look at the "Land …" layer; increase "buffer around land" or turn off "Model 1: search on land only"; lower the Confidence threshold |
| Many false seals | raise the Confidence threshold or filter by `conf` in the table; check "Typical seal length" |
| Outlines of all seals are systematically the wrong size | check "Typical seal length": it sets the scale the models work at |
| Metashape export windows flash for a second | this is expected: the plugin reads the orthomosaic and the model through a temporary export, and these windows cannot be hidden |
| The 3D result says "bodies model NOT imported" | send the console text; the `bodies.ply` file is saved in the results folder anyway |
| The 3D view buttons do not switch the mode | switch by hand: Model → View Mode, Model → Show/Hide Items → Show Shapes |
| After replacing the files the plugin behaves as before | press **Reload code** in the plugin window or restart Metashape |
| Layers are gone after closing the project | the project was not saved; the outlines can be restored from `seals.kml` with File → Import → Import Shapes… |
| It runs slowly | time grows with the land area; limit the area with selected polygons and close heavy programs |
| The **Seals** menu disappeared after the plugin folder was moved | run `install_metashape.bat` again from the new location |

## Extra: checking the models on a single image

`predict_image.bat` runs the same three models on one picture without Metashape (it uses Metashape's built-in Python). This is a quick way to check the models on a tile, a drone frame or a crop of an orthomosaic. The pixel size must be given: `--res-mm` (mm/px), or `--tile` for a tile at training scale.

```
predict_image.bat tile.jpg --tile                     # tile at training scale
predict_image.bat crop.tif --res-mm 6                 # orthomosaic crop, 6 mm/px
predict_image.bat frame.jpg --res-mm 40 --only-water  # model 1 (land/water) only, on a drone frame
```

`<name>_pred.jpg`, `.json` and `.csv` appear next to the picture. In the picture water is tinted blue, yellow is the coarse outline (model 2), magenta the precise outline (model 3), orange means refinement failed (the coarse outline was kept). Run `predict_image.bat` without arguments to list all options.

## Repository contents

| Path | What it is |
| --- | --- |
| `install_metashape.bat` | installer: libraries for Metashape's built-in Python, loader of the **Seals** menu, self-check |
| `metashape_plugin/` | the 2D and 3D plugins: windows, reading the orthomosaic and the model from the project, writing layers and files |
| `pvpl/` | computations: running the models, assembling outlines, 3D morphometry |
| `models/` | the `water_land`, `seal_seg`, `seal_refine` models (`.onnx` + `.json`) |
| `tools/` | `predict_image.py` (check on an image) and `selfcheck.py` (model check) |
| `predict_image.bat` | runs `tools/predict_image.py` with Metashape's built-in Python |

## License

CC0 1.0 Universal; see [LICENSE](LICENSE).
