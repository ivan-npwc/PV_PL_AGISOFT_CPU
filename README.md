# Seals in Agisoft Metashape: 2D and 3D plugins (CPU)

**English** | [Русский](README.ru.md)

## What it is and what you get

Plugins for Agisoft Metashape Professional build a site model detailed enough for seals, find the seals on the orthomosaic, measure each animal in 3D and check the scale of the orthomosaic. Everything runs on the CPU (no graphics card needed), directly in the open project: there is no need to export the orthomosaic or the model by hand.

- **Seals → 0: Build** builds the model and the orthomosaic from the photos with settings suited to seals and checks that the resolution is sufficient and the scale can be trusted.
- **Seals → 2D** finds the seals on the orthomosaic and draws the outline of each one. You get the count, coordinates, length, width and area of every animal.
- **Seals → 3D** takes these outlines and the 3D model (or DEM) of the same site. You get the length along the back, width, height above the ground, cross-section profiles, volume, girth and a mass estimate, plus 3D lines and 3D bodies of the seals that you can inspect in the Model view.
- **Seals → Scale** checks how true the lengths on the orthomosaic are. A flight with rods of known length is saved once as the scale reference of a site; any other flight of the site is then compared with it through the rocks, without rods.

All results are added to the project as shape layers with attributes and are saved to a separate folder next to the project: CSV tables, KML for GIS, pictures for checking, 3D bodies in PLY. On a test site flown at 20 m, finding 56 seals took about a minute and the 3D measurements a few seconds.

```mermaid
flowchart LR
    F["Photos"] --> B["Seals → 0<br>build + resolution check"]
    B --> O
    B --> M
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
| For the Build plugin | aligned or not yet aligned drone photos in a chunk (or a folder of photos) |
| For the 2D plugin | a project (`.psx`) with a built orthomosaic, flown at 20–60 m |
| For the 3D plugin | in the same chunk: a 3D model (Build Model; best) or a DEM, and a layer of seal polygons (usually from the 2D plugin) |
| For the Scale plugin | a chunk with an orthomosaic; a 3D model or a DEM in the same chunk helps when algae and grass differ between the flights. Once per site: a flight with rods of known length. A web browser on the same computer |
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
5. Start Metashape. A **Seals** menu appears in the menu bar with four items:
   - **0: Build 3D model for seal measurements...**
   - **2D: Detect seals on orthomosaic (CPU)...**
   - **3D: Measure seals, 3D lines and bodies (CPU)...**
   - **Scale: transfer scale from a flight with rods...**

**Updating the models.** Copy the new `water_land`, `seal_seg`, `seal_refine` files (`.onnx` and `.json` with the same name) into `PV_PL_AGISOFT_CPU\models`, replacing the old ones. Nothing needs to be reinstalled: the models are read on every run.

**Updating the plugin code.** Update the plugin folder (`git pull`, or a new ZIP over the old folder), then press **Reload code** (bottom left) in the 2D, 3D or Scale plugin window, or restart Metashape.

## Build plugin: a model detailed enough for seals

**Seals → 0: Build 3D model for seal measurements** turns the photos of the active chunk into everything the 2D and 3D plugins need, with settings proven on seal sites, and checks the resolution before and after. It replaces the separate R scripts (create model, create orthomosaic, export report).

**The open project is never changed** (it keeps the counts and the annotation). Everything is built in a separate project next to it, `<name>_Model.psx`: if it does not exist, it is created with the photos of the open chunk (or of a chosen folder); if it exists, the plugin continues in it and runs only the missing steps; if the open project is itself a model project (`_Model` in its name), it is used directly. At the end, **Open the model project** opens it for 2D and 3D.

| Step | Settings |
| --- | --- |
| 1. Add photos | to the new model project: the photos of the open project, or all images of a folder, optionally with its subfolders. The folder can be anywhere: the list offers, first, photo folders in the project folder (`Aerial_Images_For_Model`, `Predict\WATER_MASK`, the photos next to the `.psx`), then the same flight in a neighbouring survey folder: for `H:\NFS_DB\2026_138_OPP\20260620_085126\20260620_085126.psx` that is `H:\NFS_DB\2026_138_Pan\20260620_085126` (any folder of the same survey `2026_138_...` holding a folder with the flight's date_time). Folders of other flights, orthomosaic tiles and masks are not offered. Any other folder can be chosen with **…**; the choice is remembered for this project |
| 2. Align photos | High accuracy, generic + reference preselection, 200 000 key points, 50 000 tie points, guided matching |
| 3. Clean tie points, optimize cameras | removes points with reconstruction uncertainty > 50, projection accuracy > 10, reprojection error > 1 px (never more than 30 / 20 / 10 % of the points), then optimizes f, cx, cy, k1–k3, p1, p2 |
| 4. Depth maps | Ultra quality, Mild filtering (keeps small objects such as seals) |
| 5. Mesh | from the depth maps, arbitrary surface, vertex colours; the face count is chosen from the site area so that the edges are about L/70 (1.9 cm for a 1.3 m seal), at most 50 M faces |
| 6. Orthomosaic | from this mesh, Mosaic blending, at the photo resolution |

**Moved photos.** If the open project points to photo files that are not there (the project or the photos were moved, another drive or computer), they are looked up automatically in the folders above (e.g. `..._Pan\<date_time>`); otherwise the window says so in red and offers **Find photos...**: choose the folder where they are now; files of the same name are found there and in its subfolders. The open project keeps its paths, only the model project gets the found files; in an existing model project the cameras are pointed to them (with several files of one name, the one in a folder named like the old one). Steps that read the photos do not start until they are found.

**Blocks (many photos).** With more aligned photos than **max photos per block** (default 1000; 0 = never), the model project is processed in blocks, as in Agisoft's `split_in_chunks` approach:

1. chunk `00_<name> (all photos)`: all photos are added, aligned and cleaned **together**, and the depth maps are built once for every photo; so the whole site has one geometry;
2. the site is cut by the camera positions into blocks of at most that many photos; each block is a copy of chunk 00 with its depth maps, named with a number: `01_<name>`, `02_<name>` ...;
3. each block gets its own mesh and orthomosaic (the steps whose memory grows with the area) inside its region = its **core** + **overlap** (default 5 m, at least the longest animal); cameras that cannot see the region are switched off there.

**Edges.** The cores tile the site without gaps and without overlaps (the layer "Block NN core" shows each one), and since all blocks share one alignment, a seal has the same coordinates in every block. A seal belongs to the block whose core contains its centre: in a block chunk the 2D plugin keeps only those seals, and thanks to the overlap the whole seal is in that block's model even when it sticks out of the core, so the 3D measurements are complete. Over all blocks each seal is counted and measured exactly once. **In a model project with blocks, 2D and 3D run on all blocks by default**, one after another (tick **all N blocks** in their windows; it can be unticked to process only the active block): each block gets its own layers and folder, and the top results folder gets the combined tables, `seals_all_blocks.csv` / `.kml` (2D) and `seals3d_all_blocks.csv`, `profiles_all_blocks.csv` (3D), with a `block` column and labels such as `02_seal_5`. An existing model project keeps its blocks; to cut differently, delete it and build again.

What is already good enough is unticked when the window opens (for example, aligned photos and a fine mesh), so only the missing steps run; tick a step to redo it, and the later steps are ticked with it. The project is saved after every step: a crash or **Stop** loses at most one step. Before the depth maps (the longest step) the plugin checks the photo resolution: if the photos are too coarse for 3D even at Ultra quality, it says so and asks before spending hours. The final window shows the resolution check of the result; a summary is saved to `<project>_seals\Build_<date>\summary.txt`.

### Resolution check

The **Build**, **2D** and **3D** windows show at the top whether the project is detailed enough for seals: green **good**, orange **usable (less reliable)**, red **insufficient** or **missing**. Everything is counted per typical seal length L (the value from the 2D window):

| What | Measured as | Good (1.3 m seal) | Usable |
| --- | --- | --- | --- |
| Photos / depth maps (3D) | photo pixel on the ground × depth-map downscale (Ultra 1, High 2) | ≥ 170 px per seal (≤ 0.76 cm) | ≥ 90 px (≤ 1.44 cm) |
| Mesh (3D) | median edge length | ≥ 55 edges per seal (≤ 2.4 cm) | ≥ 35 (≤ 3.7 cm) |
| DEM (3D) | DEM pixel | ≥ 55 px per seal | ≥ 35 |
| Orthomosaic (2D) | orthomosaic pixel | ≥ 110 px per seal (≤ 1.2 cm) | ≥ 70 (≤ 1.9 cm) |

The limits were set on a site that measured well in 3D (DJI Mini 2 at 20 m: photos 0.66 cm, Ultra depth maps, mesh edges 1.8 cm, orthomosaic 1 cm); larger animals need proportionally less. If something is insufficient or missing, **Detect** (2D) and **Measure** (3D) first offer **Build 3D model...**, or to go on anyway.

**Scale.** The same windows show whether the lengths can be trusted. Drones without precise positioning can give a model whose scale is wrong, and then all seals are too long or too short by the same share. The line **Scale** says so in one of two ways.

**1. The scale has been measured** with [Seals → Scale](#scale-plugin-checking-the-scale-without-rods), by rods on the flight itself or through the rocks shared with a flight with rods. This decides, whatever the report says: lengths wrong by no more than 5 % are green **good**, by more red **wrong**. Use a flight with a wrong scale for the count, not for sizes.

**2. The scale has not been measured.** Then two figures of the Metashape processing report are compared with their limits:

| Figure | Limit | What it tells |
| --- | --- | --- |
| camera location error (total) | 1.53 m | how well the adjusted positions of the photos agree with the positions recorded by the drone |
| reprojection error | 3 px | how well the photos agree with each other; estimated on a sample of photos, within a few per cent of the report |

Within both limits the line is green **good**; beyond either it is orange **not verified**. The limits were set on 22 flights with rods of known length: the scale of all eight flights within the limits was right to 2 %, while half of the 14 others were wrong by 4–19 %. **Not verified** does not mean that the scale is wrong, only that it has to be checked, with rods or with **Seals → Scale**, before the sizes are used: many flights with a large camera location error have a good scale.

A measured scale decides only if it is reliable itself: the rods must agree with each other within 3 % (standard deviation of measured / true length, in per cent of its median), and the scale must be carried over with a standard error of no more than 3.5 %. Otherwise the line says why it does not decide and keeps to the report. The number of seals does not depend on the scale. The line is repeated in the result window, in `summary.txt` and in `run.json`.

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
| remove contours cut by the image edge | on | on: a contour that touches the edge of the orthomosaic, or a hole in it, is removed. Such a contour is a piece of an object: often not a whole seal, and it cannot be measured; off: these contours are kept and marked `at_edge = 1` |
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
| `length_m`, `width_m` | length and width of the outline (sides of the minimum-area bounding rectangle), m. No correction is applied: the hind flippers are included when they are part of the outline |
| `area_m2` | outline area, m² |
| `refined` | 1: outline refined by model 3; 0: the coarse outline was kept |
| `on_land` | 1: centre on land; 0: in water according to model 1 |
| `at_edge` | 1: the contour touches the edge of the orthomosaic or a hole in it (no image closer than 5 cm to the contour); 0: it does not. With "remove contours cut by the image edge" on, only 0 remains |
| `view_deg` | angle, degrees, between the vertical and the photo that saw the seal most nearly from above; empty if it is not known |
| `side_view` | 1: the seal was seen only from the side, no photo within 15° of the vertical; count it, but do not use its length and width; 0: it was seen from nearly above |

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
| replace section rings that differ from the site template (synthetic rings), by more than, % | on, 30 | replace section rings that differ from the site template with synthetic ones (next section) |
| whole seal synthetic if flatter than the site's typical one by more than, % | 30 | a seal flatter than the site's typical one by more than this gets synthetic rings along the whole body |
| save QA pictures | on | height map pictures for checking every seal |

## Synthetic rings: compensating a poor 3D model

Sometimes the model reconstructs part of a seal poorly: the back "sinks" and the section rings there become flat, although the outline is right. The plugin finds such places and replaces them with synthetic rings. To do this it measures the seals in two passes.

1. **Site template.** First all seals are measured as they are. The well-measured ones (no holes in the model, not touching, not below the ground) give the average course of the rings for this orthomosaic. All seals are turned the same way (head to head) by the shape of the outline. Then, for every 5 % of the length, the template takes the typical section height relative to the width and the typical ring shape. It also records how much the seals of the site naturally differ at every place: a lot at the head and flippers, little in the middle of the body.
2. **Expected ring for a given seal.** The expected section height comes from the template at that place of the body, from this seal's width at that section (from the outline) and from its own "fatness". The fatness is estimated on those of its sections that agree with the template.
3. **Replacement.** A section is replaced if its height differs from the expected one by more than the tolerance: 30 % by default, and twice as much upwards. Where the seals of the site naturally differ a lot (head, flippers), the tolerance is wider automatically. Runs of at least 3 sections within 10–90 % of the length are replaced, with a smooth transition. The height in a replaced place = expected height × ring shape from the template; the width stays as in the outline. In level, the replaced part joins the neighbouring normal sections of this seal. It cannot be higher than the highest normal section of the same seal: otherwise a raised head or flippers would make the flattened trunk taller than anything measured.
4. **Recalculation.** The height field itself is corrected, so the height, volume, girth, length along the back, profiles, 3D lines and bodies are all recomputed consistently. The raw values are kept alongside (`H_max_raw_m`, `V_hf_raw_m3`, `height_raw_m` in the profiles).

**A seal flattened as a whole.** The model may flatten a seal entirely. Its own sections are then no basis, and synthetic rings look too high next to them. So if the seal's "fatness" is lower than the site's typical one by more than the threshold (30 % by default), or it has almost no sections that agree with the template, all its rings become synthetic. They use this seal's outline and the typical fatness of the site. Such seals get the `synthetic_body` flag and are left out of the template. Seals with status `bad` (no ground, or holes over 40 % of the outline) are not corrected. If the site has fewer than 5 well-measured seals, no template is built and no rings are replaced.

**Accuracy.** Tested on seals with a good model: part of the body (a third or a half of the length) was artificially flattened 3 times. The volume error dropped from 17–36 % to 3–8 %, with a systematic bias of −2 to 0 % after the correction. The length along the back with a dip in the middle went from 11 % error to 0.2 %. For a seal made synthetic as a whole, the accuracy is limited by the natural spread of fatness between the seals of the site (about ±13 % on the test site). On a real project with 53 seals, rings were replaced in part of the body in 8 seals (in 6 of them over 20–50 % of the length) and along the whole body in 2.

The replacement can be switched off with the check box in the window. The result is then the same as before, but the template columns are still filled in.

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
| `fixed3d` | fraction of the length where the rings were replaced with synthetic ones (0–1) |
| `status3d`, `flags3d` | measurement quality: `ok` / `warn` / `bad` and the reasons (table below) |

**3D line layers** (with heights; visible in the Model view and in the Ortho view)

- **Seals 3D outlines …** (yellow): the seal outline draped on the surface.
- **Seals 3D back lines + Hmax …** (red): the back line along the tops of the rings and a vertical "pin" from the ground to the highest measured point.
- **Seals 3D section rings …** (magenta): closed cross-section rings at 10, 20 … 90 % of the length and at the widest point. The transverse arc of the back is an oval fitted to the measured back: height and place of the top, fullness of each half (never narrower than an ellipse). Along the body the rings follow the measurement: that is good data. Only seals with uncharacteristic steps between the rings are corrected. If the tops of the rings differ from one smooth hump by more than 10 % of the height (5 % for seals with synthetic rings), the profile is replaced by such a hump: rise, top, fall. The oval meets the ground exactly at the 2D outline, vertically (never beyond the outline; the fat of a lying seal settles down, so the side is full near the ground). The ring returns along the ground: flat underneath. The smooth slope of the model beyond the outline (the mesh "skirt") is not part of the seal.
- **Seals 3D synthetic rings …** (orange): the same rings where they were replaced with synthetic ones; the layer is created only if there are any.

**Model "Seals 3D bodies …"**: a new model in the chunk; the original site model is kept. Each seal is a closed body within the outline, made of the same oval sections as the rings. If the head or the tail ends in a wall (at the tip the back is already 35 % of the height or more, or 60 % at 4 % of the length from the tip), that end comes down to the ground smoothly over the last 12 % of the length (6–20 cm). Smooth ends are left as they are. The body's volume equals `V_round_m3`. The top is coloured by height above the ground (0–40 cm), replaced (synthetic) parts are tinted orange, the base is coloured by status: green `ok`, yellow `warn`, red `bad`.

**Files**

| File | Contents |
| --- | --- |
| `seals3d.csv` | one row per seal with all measurements (main columns in the table below) and the centre coordinates: `x`, `y` in metres (the UTM zone for projects in WGS 84), `lon`, `lat` |
| `profiles.csv` | profiles along each seal every 2 cm: position (m and fraction of length), width, height, cross-section area; height before replacement (`height_raw_m`), expected from the template (`height_expected_m`) and a replacement mark (`fixed`) |
| `qa_01.png` … | height maps for checking, 64 seals per picture: colour is height 0–40 cm, white is the outline, red the axis, magenta the widest cross-section, orange strokes the synthetic rings (and "fixed NN%" on the right), grey the neighbours, the bar is 0.5 m, label colour is the status |
| `ring_template.png`, `ring_template.csv` | the site ring template: plan, back profile and rings at 10 … 90 % of the length for the median seal; the table gives, for every 5 % of the length, the width, the height relative to the width (median and 25–75 %), the natural spread and the ring shape |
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
| `rings_fixed`, `rings_fixed_frac` | number of replaced sections and fraction of the length |
| `ring_fatness` | the seal's "fatness" relative to the site template (1 = average) |
| `H_max_raw_m`, `V_hf_raw_m3` | height and volume before the rings were replaced |
| `V_round_m3` | volume of the smooth body made of the oval sections (as the rings and bodies) |
| `back_dev`, `back_fixed` | deviation of the ring tops from one smooth hump (fraction of the height), and 1 if the profile was made such a hump |
| `ends_fixed` | how many ends (0–2) ended in a wall and were brought down to the ground |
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
| `rings_fixed` | 10 % of the length or more was replaced with synthetic rings |
| `synthetic_body` | the seal was flattened as a whole: all rings are synthetic (its own outline, the typical fatness of the site) |

`ok` means no flags; `warn` means there are flags and the measurement can be used with care; `bad` means there is no ground or the model covers less than 60 % of the outline, and such seals are better excluded.

## Scale plugin: checking the scale without rods

**Seals → Scale: transfer scale from a flight with rods** tells how true the lengths on an orthomosaic are. The measure is **k = length on the orthomosaic / true length**: k = 1.02 means that everything on the orthomosaic is 2 % too long.

Rods of known length laid on the site give k, but only for the flight they are on. The plugin carries k to any other flight of the same site through the ground itself. The same rocks are found on both orthomosaics; the ratio of the distances between them (other flight / flight with rods) is the scale of the pair; then

```
k of the flight = k of the flight with rods × scale
```

So one flight with rods is enough for a site: later flights, also in other years, are checked against it.

The tables of the 2D and 3D plugins are not changed by this check: lengths are not divided by k. The result is a verdict. Up to an error of 5 % the sizes of the flight can be used; beyond it use the flight for the count only. The other windows show the verdict in their **Scale** line.

```mermaid
flowchart LR
    R["Flight with rods"] --> S["Seals → Scale<br>save as the scale reference"]
    S --> F["Reference folder<br>picture, relief, k"]
    F --> C["Seals → Scale<br>check a flight"]
    N["Another flight<br>of the same site"] --> C
    C --> P["Page in the browser<br>control points in pairs"]
    P --> K["scale and k of the flight<br>scale.csv, summary.txt"]
```

**Step 1. Save the flight with rods as the scale reference (once per site)**

1. Open the project of the flight with rods and make its chunk active.
2. Give the rods to the plugin in one of two ways:
   - **scale bars**: put a marker on each end of every rod, create a scale bar between the two markers and enter the true length of the rod as its distance in the Reference pane;
   - **lines**: draw one line per rod on the orthomosaic (Draw Polyline) in a layer of their own. A line whose name is a length (`0.96`, `1.21 m`, `96 cm`) has that true length.

   Rods without a length of their own get the value of "true length of a rod".
3. Open **Seals → Scale**, choose **This is the flight with rods: save it as the scale reference of the site**, choose the source of k and the folder, and press **Save reference**.

The window shows k at once: the number of rods, k (the median of length on the orthomosaic / true length), its spread, and what it means, for example "Lengths on this orthomosaic are 0.2% too long". It also says whether the flight is a **good reference**: its rods must agree with each other within 3 %. If they differ more, lay them again, on solid rock and seen from nearly above: an error of the reference passes to every flight checked against it. A k known from elsewhere can be entered by hand.

The reference folder holds the picture of the site, its relief and `reference.json` with k and the places of the rods. The plugin offers the folder `<project name>_seals/scale_reference` next to the project. Every later check of the site reads it, so keep it; it can lie anywhere, also on a shared disk.

**Step 2. Check another flight of the site**

1. Open the project of the flight and make its chunk active.
2. Open **Seals → Scale**, choose **Check this flight against a scale reference**, give the reference folder and press **Find control points**.
3. The plugin reads the orthomosaic and the relief and finds the same rocks on both flights; this takes from seconds to a couple of minutes, depending on the size of the site. Then a page opens in the browser, and a window in Metashape waits for the result.
4. On the page the control points are shown in pairs: the reference flight on the left, the flight being checked on the right. Each point must stand on the same place of the same rock in both windows. Check 6–12 points spread over the whole site, then press **Save result**.
5. The Metashape window shows the scale and k of the flight, says whether its sizes can be used, and writes the files.

| On the page | What it does |
| --- | --- |
| Enter | the point is right; go to the next one |
| drag a cross, arrows | move the point |
| right click | put the chosen point where you click |
| Del | remove a point that cannot be checked (water, algae, a moved log) |
| Ctrl+click | a new point; its pair on the other picture is computed, check it |
| L, or the switch **separate windows** | the two windows move separately / together. While they move separately, a new point is put by two Ctrl+clicks: on a rock in one window, then on the same rock in the other |
| Space (hold) | show the other picture in the window under the cursor: at a right point the picture does not jump |
| R | picture / shaded relief: when algae and grass differ between the flights, compare the shape of the rocks |
| H, F, C, wheel | hide the marks, whole picture, chosen point to the centre, zoom |
| Tab, Ctrl+Z, F1 | next point, undo, the list of all keys |

The page works on this computer only (its address starts with `http://127.0.0.1`); nothing is sent to the internet. The language of the page, English or Russian, is set in the plugin window and can be switched on the page. **Open an earlier check...** in the plugin window opens the page of a check made before, with its points.

**What the check tells besides the scale**

- **Parts of the site that lie differently.** Parts of one site can lie a little differently on two orthomosaics, shifted or turned against each other, and their scales can differ by about 1 %. The plugin then takes the control points on one part, shows the points of the other part as violet dots and gives its own scale. k of the flight holds for the part with the control points.
- **Where the rods lay.** Rods given in the chunk are shown on the page as white lines on the reference flight, and the result tells how many of them lie near the control points. k of the reference flight was measured where its rods lay; the check takes it as the same on the rocks with the control points. So lay the rods on solid rock, in several places of the site: gravel, sand and logs change between years and give no control points.

**Output.** Every check has its own folder `<project name>_seals/scale_<date>_<time>/` next to the project:

| File | What it is |
| --- | --- |
| `scale.csv` | one row: flight, reference, number of checked points, scale and its standard error, misfit of the points, k of the reference flight, k of the flight, error of the scale in per cent, `sizes`: `yes`, `no` or `undecided` |
| `points.csv` | the control points: positions on both pictures in pixels, state (checked / removed), how each was found, misfit |
| `summary.txt` | the same in words |
| `index.html`, `app.js`, `data.js`, `tiles/` | the check page with the pictures of both flights |
| `session.json`, `result.json` | what the search found and what was saved on the page |

k of the flight is also stored in the chunk; save the project to keep it. A flight with a transferred k can be saved as a reference too, but a chain of transfers adds up the errors of its links: where possible, check every flight against the flight with rods.

**Limits**

- Both orthomosaics must show the same solid ground. Water, sand, gravel, logs and algae give no control points; a flight that shares no rock with the reference cannot be checked.
- The scale is one number for the part of the site with the control points. On a site hundreds of metres long, right control points can misfit by tens of centimetres, because the two orthomosaics are slightly bent against each other; the scale is then the average over the checked points.
- Without a 3D model and a DEM in the chunk the search uses the picture only. Between years, when algae and grass differ, it then finds fewer points.
- The reference folder and the folders of the checks hold pictures of the site and its map coordinates. Treat them like the project itself when you share files.

## Viewing the results in Metashape

Outlines are easiest to check on the orthomosaic; 3D lines and bodies in the Model view. The simplest way to switch the 3D view is with the buttons of the 3D plugin.

**On the orthomosaic (Ortho view)**

1. Double-click **Orthomosaic** in the Workspace pane.
2. The layers are under **Chunk → Shapes**; the check box next to a layer shows or hides it.
3. Click a seal outline: its attributes are shown in the **View → Panes → Properties** pane.
4. A false outline can be deleted (Delete), an inaccurate one corrected by moving its vertices, and a missed seal drawn by hand (Draw Polygon) in the same layer. The 3D plugin will then measure the corrected layer.

**In 3D (Model view)**: the buttons at the top of the 3D plugin window (or in its result window):

- **Site model + seal lines**: the textured site model with the latest 3D lines on the seals: yellow outlines, red backs, magenta rings, orange synthetic rings.
- **Seal bodies only**: only the seal bodies in Shaded mode (colour = height above the ground) together with the cross-section rings.

Metashape shows one model at a time; the buttons only change which one is shown and delete nothing. Rotate with the left mouse button, zoom with the wheel. The same by hand: choose the model in the Workspace, turn shapes on with **Model → Show/Hide Items → Show Shapes**, and set the mode in **Model → View Mode**.

**Outside Metashape.** `seals.kml` opens in Google Earth and GIS, `bodies.ply` in CloudCompare or MeshLab, `qa_01.png` in any image viewer. The layers can be brought back into the project (or into another one) with **File → Import → Import Shapes…** from `seals.kml`.

## Using the results

A single run gives the count, the sizes of the seals and a map of the haul-out; all tables open in Excel, R or GIS without conversion.

| Task | What to use | How |
| --- | --- | --- |
| Count on the haul-out | the "Seals … (n=…)" layer, `seals.csv` | number of rows = number of seals on land. If in doubt, drop rows with low `conf` or `on_land = 0`. Animals swimming in the water are not counted |
| Size structure | `L_3D_dorsal_m` from `seals3d.csv` (without 3D, `length_m` from `seals.csv`) | length histogram and median for the site, without any correction. The plugin does not work out size classes: a length follows the whole outline, hind flippers included, and its difference from a length measured by hand is not constant, it differs between surveys, drones and heights. For size classes, measure part of the seals of the same survey by hand, correct the lengths in a table or a script, and then count the shares by your own limits. Use rows with status `ok` (and `warn` after checking) |
| Mass and body condition | `V_hf_m3`, `M_est_kg`, `G_ell_max_m`, `W_max_m` | mass estimate and body condition indices (girth or volume at a given length) for comparing seasons and haul-outs. Absolute mass is reliable after the density has been tuned on weighed animals |
| Map and distribution | `seals.kml`, `lon`/`lat` from the tables, `min_gap_m`, `heading_deg` | load into QGIS/ArcGIS: where the seals lie, density, distances between animals, groups, body orientation |
| Monitoring over years | run folders with `run.json` | the same parameters and models give comparable numbers; `run.json` records what each result was made with |
| Check of the scale | `scale.csv`, `summary.txt` of the Scale plugin | k of every flight against the flight with rods: a flight whose lengths are too long or too short is seen before its sizes are used |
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
- A seal cut by the edge of the orthomosaic is not counted. Fly with a margin so that the orthomosaic covers the whole haul-out.
- A seal that the drone passed far to one side is distorted on the orthomosaic. On two successive flights the lengths of the same seal differed twice as much when no photo had seen it within 15° of the vertical. Such seals have `side_view = 1`. To avoid them, extend the flight lines beyond the haul-out by about a quarter of the flight altitude: 5–6 m at 20 m.
- Lengths are as true as the scale of the project. If the **Scale** line says **not verified**, check the scale before using the sizes; if it says **wrong**, use only the count (see [Resolution check](#resolution-check)).
- 3D heights depend on the model quality: on models with large triangles (flown high) the heights of small animals and pups are underestimated.
- Rocks and a steep slope around a seal make the ground plane less reliable; such measurements are flagged `ground_rough` or `steep`.
- `L_3D_dorsal_m` is the length along the back in the pose the animal is lying in; for a bent body the mid-line length `L_mid_m` and the axis length `L_axis_m` differ.
- Mass is a "volume × density" estimate; without calibration on weighed animals, use it for comparisons rather than as an absolute value.
- Synthetic rings are a reconstructed, not a measured, shape. For strict comparisons use only seals with a small `rings_fixed_frac`, or the raw `*_raw` columns.
- The profile direction (0 → 1) follows the azimuth of the body axis, not head to tail.

On the test site the 3D measurements were compared with an earlier calculation on the same outlines: the medians of width, height and volume agreed within 1–4 %, and the length along the back came out 3 % larger because of weaker smoothing of the back profile.

## Troubleshooting

The plugin writes almost all errors to the Metashape console: **View → Panes → Console**. The error text from there is the most useful thing to attach to a problem report (GitHub Issues).

| What you see | What to do |
| --- | --- |
| "Metashape Pro python.exe not found" during installation | Metashape is installed in a non-standard folder: open `install_metashape.bat` in Notepad and set the full path to `python.exe` from the Metashape folder in the line `set "MSPY="` |
| No **Seals** menu | run `install_metashape.bat` as administrator and restart Metashape; the console should show the line "Seals plugins (PV_PL, CPU): Build, 2D, 3D and Scale loaded" |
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
| Scale: the check page did not open in the browser | press **Open the page** in the "Seals Scale: control points" window, or copy the address shown there into a browser on the same computer |
| Scale: "No control points were found automatically" | the two flights share too little unchanged ground, or lie far apart by their coordinates. The two windows of the page then move separately: bring the same rock into both windows, Ctrl+click it in one window, then in the other. After the first point the windows move together again and the next points are put close to their place. If the two pictures show no common ground, choose **no common ground** under the list of points: the scale cannot be transferred between them |
| Scale: the first points stand on wrong places | put one of them right (drag its cross, or right-click the right place) and press Enter. When the points you have checked or moved do not agree with the untouched ones by more than a metre, the page ties the two windows to your points only. Each next point is then shown at the place where it must stand, with a note how far its mark is: put it right with a right click, or remove it with Del. If all this hangs on one point that was moved by accident, press **Put point … back** on the page |
| Scale: the result does not appear in Metashape | the "Seals Scale: control points" window must stay open while you work on the page; press **Save result** on the page again |
| Scale: "These do not look like rods of this length" | the chosen layer holds other lines, or the true length is wrong: choose the layer with the rods and check "true length of a rod" |
| Scale: the points misfit by tens of centimetres although they are right | on a long site this is expected; if one group of points misfits by a metre or more, it lies on a part of the site placed differently: remove these points, or keep only them to get the scale of that part |

## Extra: checking the models on a single image

`predict_image.bat` runs the same three models on one picture without Metashape (it uses Metashape's built-in Python). This is a quick way to check the models on a tile, a drone frame or a crop of an orthomosaic. The pixel size must be given: `--res-mm` (mm/px), or `--tile` for a tile at training scale.

```
predict_image.bat tile.jpg --tile                     # tile at training scale
predict_image.bat crop.tif --res-mm 6                 # orthomosaic crop, 6 mm/px
predict_image.bat frame.jpg --res-mm 40 --only-water  # model 1 (land/water) only, on a drone frame
```

`<name>_pred.jpg`, `.json` and `.csv` appear next to the picture. In the picture water is tinted blue, yellow is the coarse outline (model 2), magenta the precise outline (model 3), orange means refinement failed (the coarse outline was kept). Contours that touch the border of the picture are kept and marked `at_edge = 1`; `--drop-at-edge` removes them, as the plugin does at the edge of the orthomosaic. Run `predict_image.bat` without arguments to list all options.

## Repository contents

| Path | What it is |
| --- | --- |
| `install_metashape.bat` | installer: libraries for Metashape's built-in Python, loader of the **Seals** menu, self-check |
| `metashape_plugin/` | the Build, 2D, 3D and Scale plugins: windows, building the model, the resolution check (`resolution.py`), reading the orthomosaic and the model from the project, writing layers and files; the check page of the Scale plugin (`scale_page/`) and its local page server (`scale_server.py`) |
| `pvpl/` | computations: running the models, assembling outlines, 3D morphometry, scale transfer (`scale.py`) |
| `models/` | the `water_land`, `seal_seg`, `seal_refine` models (`.onnx` + `.json`) |
| `tools/` | `predict_image.py` (check on an image) and `selfcheck.py` (check of the models, the 3D measurements and the scale transfer) |
| `predict_image.bat` | runs `tools/predict_image.py` with Metashape's built-in Python |

## License

CC0 1.0 Universal; see [LICENSE](LICENSE).
