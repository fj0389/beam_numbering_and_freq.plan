# beamplan: multibeam C/I analysis and frequency plan generator

`beamplan` reads GIMS `.gxt` beam patterns (gain, EIRP or G/T contours). It computes C/I between
all user beams and assigns each beam a polarisation, a TWTA and a frequency slot so that the worst
C/I is as high as possible. Each run writes three files:

| File | Content |
|---|---|
| `<name>_frequency_plan.vsdx` | Visio drawing: Downlink/Uplink charts and a beam map |
| `<name>_frequency_plan.xlsx` | `LinkBudget_Import` sheet: one row per beam and direction, with frequencies, bandwidth and C/I. Also per-direction plans, C/I matrices, beam data and an echo of the inputs |
| `<name>_frequency_plan.png` | Quick-look image of the same drawing |
| `<name>_FWD_link_budget_import.xlsx` | Your link-budget import template (`link_budget.templates`) filled in: Beam, TWT, Peak Directivity, TWT BW, Beam BW, Downlink Freq, Polarization. Other columns (LB, CF, Peak EIRP, Status) come from `link_budget.values` or stay empty |

## Example data

`examples/siltasat_12beam_ka.yaml` expects these files in `examples/`. They are deliberately not
stored in this repository:

* `Siltasat_12beams_tx_gain_v3.gxt` (FWD, TX gain)
* `Siltasat_12beams_rx_gain_v3.gxt` (RTN, RX gain)
* `fwd_user_beams_template_2.xlsx` (link-budget import template)

`.gitignore` excludes `*.gxt`, `*.vsdx` and `examples/*.xlsx` so they are not committed by mistake.

## Browser interface (recommended)

**First time? See [INSTALL.md](INSTALL.md)** for step-by-step instructions for Windows and macOS.

On Windows, double-click **`start_web.bat`**; on macOS, double-click **`start_web.command`**. It installs the
libraries and opens the tool in your browser at http://127.0.0.1:8050. You can also start it from a terminal:

```bash
python -m beamplan.web
```

* Upload the FWD (TX) and RTN (RX) GXT files, and optionally your link-budget import template.
* Enter the **allowed frequency ranges** per direction. One range (e.g. `19.2-20.2`) or several
  (e.g. `18.8-19.3, 19.7-20.2`) can be given; every TWTA channel is placed inside one of them.
* Per direction, set polarizations, number of TWTAs, TWTA maximum bandwidth, spacing between
  shared beams, shared-beam bandwidth (equal split or user values), dedicated-beam bandwidth,
  and optionally forced dedicated/shared beams.
* Press **Run analysis**. The plan and C/I verdict appear on the page, with download buttons for
  the Excel plan, Visio drawing, PNG preview and filled link-budget file.

Everything runs on your own PC; uploads are kept in `~/.beamplan_web` so you can re-run with
different inputs without uploading again.

## Install and run

```bash
pip install -r requirements.txt
```

```bash
python -m beamplan examples/siltasat_12beam_ka.yaml
```

```bash
python -m beamplan my_config.yaml -o results/
```

## Inputs (YAML)

All inputs are in one YAML file; see `examples/siltasat_12beam_ka.yaml`. Each direction (`fwd`, `rtn`)
has these settings:

| Key | Meaning |
|---|---|
| `band_ghz` | Allowed user-beam frequency range(s): `[17.7, 20.2]`, `[[18.8, 19.3], [19.7, 20.2]]` or `"18.8-19.3, 19.7-20.2"` |
| `polarizations` | The two polarisations: `[RHCP, LHCP]` or `[V, H]` |
| `n_twta` | Number of TWTAs in that direction |
| `twta_max_bw_mhz` | Maximum TWTA bandwidth (e.g. 1100 FWD / 1150 RTN) |
| `shared_spacing_mhz` | Guard between beams sharing a TWTA |
| `shared_bw_mode` | `equal`: each shared beam gets `(TWTA_BW − spacing)/2`; `user`: bandwidths from `shared_bw_mhz` |
| `shared_bw_mhz` | For `user` mode: `[600, 300]` applies to every shared TWTA; `[[600, 300], [450, 450], ...]` gives one list per shared TWTA |
| `twta_alignment` | `auto` (optimiser chooses), `low` or `high`: where a TWTA channel sits in the band |
| `dedicated_bw_mhz` | Bandwidth of beams on a dedicated TWTA (default: TWTA maximum) |
| `bw_round_mhz` | Round beam bandwidths down to a raster (0 = off) |
| `dedicated_beams` / `shared_beams` | Optional: beam numbers that must get a dedicated / shared TWTA. Leave both empty and the tool decides |
| `dedicated_twtas` | Optional count: how many TWTAs carry one beam each. Empty = tool decides |
| `beams_per_shared_twta` | Optional count: most beams on one shared TWTA (no upper limit, e.g. 6 or more on RTN). With a count, only the TWTAs needed are used and the rest are reported as spare. Empty = beams spread evenly over all TWTAs |
| `beam_bw_mhz` | Optional bandwidth per beam, e.g. `"3=300, 7=200"`. Overrides the shared/dedicated values for those beams |
| `gateways` | Optional gateway rows for the drawing (display only; overrides the automatic rows from the gateway plan) |
| `pol_mode` (rtn only) | `opposite_of_fwd` (default), `same_as_fwd` or `independent` |

The `analysis` section has these settings:

| Key | Meaning |
|---|---|
| `coverage_level_db` | Edge-of-coverage contour (default −5 dB) |
| `coverage_mode` | `contour`: everything inside the EOC contour. `overlap`: inside the EOC contour and only where the beam is the strongest, so coverage ends at the cross-over with neighbouring beams |
| `sidelobe_floor_db` | Default `null`: use the GXT contour values only. A number (e.g. −30) extrapolates the pattern beyond the outermost contour down to that floor |
| `consider_cross_pol` | Default `false`: beams on opposite polarisations never interfere. `true`: they interfere, reduced by `xpd_db` |
| `ci_threshold_db` | Pass/fail limit used in the Excel output (default 20 dB) |
| `grid_step_deg` | Evaluation grid step |

Beam numbering (`beam_numbering`, top level of the YAML):

* `contour_order` (default): beams are numbered 1..N in ascending order of their contour groups in
  the GXT file.
* `boresight`: keeps the file's `[Bn]` section numbers.
* `rows`: geographic rows, north to south; west to east within each row.
* `snake`: like `rows`, but every second row runs east to west.
* `columns`: geographic columns, west to east; north to south within each column.
* `custom`: `beam_order: [6, 1, 2, ...]` lists the GXT `[Bn]` numbers in the wanted order (new
  beam 1 first). Every beam must appear exactly once.

The chosen numbering is used everywhere: frequency plan, Excel, Visio, link-budget file and the
numbered contour image.

The `Beams` sheet in the Excel output shows both numbers.

## Numbered contour plot from your own image (PNG / JPEG)

To keep the look of a SatSoft (or any other) contour plot, upload the picture in the browser, or
add to the YAML:

```yaml
contour_image:
  path: satsoft_fwd_contours.png
  projection: auto          # auto | lonlat | mercator | satview
  line_colour: coloured     # coloured | dark | any: which pixels are contour lines
  label_format: "{n}"       # "{n}" -> 1, 2 ...; "B{n}" -> B1, B2 ...
  label_colour: "#000000"
  reference_points: []      # optional: [[pixel_x, pixel_y, lon, lat], ...] (at least 2)
```

How it works:

* **Alignment.** The tool finds the contour lines in the picture and fits the GXT contours to
  them. It tries a plain lon/lat map, Mercator and the satellite view (azimuth/elevation), with
  any scale, offset and aspect ratio. It works when the picture is cropped, shows only some
  contour levels, or has a map, grid, colour bar and annotations.
* **If automatic alignment fails** (it reports how many GXT contour points fall on the picture's
  lines and warns when it is unsure), give two or more reference points. In the browser, click
  points on the alignment-check picture and type their longitude and latitude.
* **Outputs.** `<name>_numbered_contours.png` (or `.jpg`) is your picture, unchanged, with the
  beam numbers written at each beam centre. A beam cut off by the edge of the plot is labelled in
  its visible part. `<name>_contour_fit_check.png` shows the GXT contours in magenta over the
  picture, labelled "new number [GXT Bn]", so you can check the fit. The numbered picture is
  also added to the Visio file as a "Numbered Contours" page.
* The picture is matched against the FWD GXT file (`direction: rtn` to use the RTN one).

## Gateway (feeder) frequency plan

Tick **Gateway (feeder) frequency plan** in the browser, or add a `gateway:` section to the YAML:

| Key | Meaning |
|---|---|
| `enabled` | `true` to plan the gateways |
| `band` | `Ka` (FSS: uplink 27.5–30.0, downlink 17.7–20.2 GHz) or `QV` (uplink 47.2–50.2 + 50.4–51.4, downlink 37.5–42.5 GHz) |
| `uplink_ghz` / `downlink_ghz` | Optional: override the band's default ranges (same format as `band_ghz`) |
| `pol_mode` | `auto` (choose the optimum), `dual` (split across both polarisations) or `single` (same polarisation) |
| `polarizations` | Gateway polarisations, e.g. `[RHCP, LHCP]` |
| `guard_mhz` | Guard between TWTA blocks in the feeder band (default 0) |
| `n_spare` | Spare gateways. They get a site proposal but no rows in the frequency plan (default 1) |
| `min_separation_km` / `edge_buffer_km` | Site proposal: minimum distance between gateways (500 km) and from any user-beam contour (100 km) |
| `candidate_sites` | Optional list of `{name, lat, lon}` to choose from instead of the automatic grid search |

How it works:

* **Blocks.** Each FWD/RTN TWTA becomes one block in the feeder band. A block is the full TWTA
  channel, including the spacing between shared beams. The FWD user traffic goes on the GW uplink
  and the RTN user traffic on the GW downlink.
* **Packing.** Blocks are packed into (gateway, polarisation) slots inside the allowed ranges,
  with the guard between them. The number of active gateways is the smallest that fits both
  directions. Dual and single polarisation are both evaluated: the option with fewer gateways
  wins, and on a tie the one with more spare spectrum. RTN blocks are kept on the gateway that
  serves the same beams in FWD where possible. Beams that end up on different gateways are listed.
* **Sites (when the gateway band is the user band, e.g. Ka).** Sites are proposed outside every
  user-beam GXT contour and on land, closest to the coverage centre. Active and spare gateways
  are kept at least `min_separation_km` apart, so they can reuse the full feeder spectrum. Check
  terrestrial suitability (fibre, rain zone, permits) yourself.
* **Outputs.** A `GW_Plan` sheet in the Excel file and a "Gateway Plan" page in the Visio file
  (plus `*_gateway_plan.png`). In Ka, the gateway occupancy is also drawn on the user-beam charts
  unless gateway rows are given by hand.

## How TWTAs are shared

* **Beams ≤ TWTAs:** every beam gets its own TWTA. For example, 8 beams on 8 TWTAs.
* **More beams than TWTAs:** beams are spread as evenly as possible. For example, 12 beams on 8
  TWTAs gives 4 dedicated TWTAs and 4 TWTAs carrying 2 beams each; 12 beams on 5 TWTAs gives
  2 TWTAs with 3 beams and 3 TWTAs with 2.
* **Shared bandwidth:** beams on a shared TWTA split it as
  `bw = (TWTA_BW − (k−1)·spacing) / k`. For example, 1100 MHz with a 200 MHz guard gives 2 × 450 MHz.
  With `shared_bw_mode: user` the split can be uneven (e.g. 600 + 300). The tool stops with an
  error if the bandwidths plus the guard exceed the TWTA maximum.
* **Frequency reuse:** beams on the same polarisation reuse the same frequencies whenever they
  are far enough apart, as in a classic 4-colour scheme. The optimiser picks which beams share
  frequencies.
* **Polarisation:** each TWTA carries one polarisation, and TWTAs are split so that each
  polarisation carries half of the beams.

## Bandwidth suggestions

For every beam still below the C/I requirement, the tool proposes a smaller channel that removes
the co-channel overlap with its close neighbours (pair C/I below requirement + 3 dB):

* if the beam can keep at least half its channel, only that beam is reduced;
* otherwise the overlapping channel is split between the two beams.

The suggestions appear in the browser (with a button that copies them into "Per-beam bandwidth"),
in the log and under each `*_Plan` sheet in Excel. Press Run again to re-plan with them.

## Map background

Beam maps and the gateway site map show country borders and coastlines (Natural Earth 1:50m,
public domain, bundled with the tool; no internet needed).

## C/I method

* **Gain model.** C/I uses the GXT contour values. Between contours the gain is interpolated
  in the satellite's angular frame (linear in r²), and the model reproduces every contour exactly.
  By default a beam contributes no interference outside its outermost contour (e.g. −7 dB). A
  beam passes when no co-frequency, co-polar beam's contours reach its coverage. In that case the
  Excel file shows "no co-channel overlap" and the nearest co-channel beam with its spacing.
  Among plans that all pass, the optimiser picks the one with the widest co-channel spacing.
* **FWD (downlink).** At every point of the victim beam's coverage, C/I is the victim gain minus
  the power sum of all co-frequency co-polar interferers. Cross-polar beams are ignored unless
  `consider_cross_pol` is on. The worst point is reported. Equal EIRP density per beam is assumed.
* **RTN (uplink).** Terminals are power-controlled. Interference from beam j into beam i is the
  worst case over beam j's coverage of `G_j − G_i`. The aggregate is the power sum over co-frequency
  interferers.
* **Optimiser.** Simulated annealing over the beam ↔ (polarisation, TWTA, slot) assignment and the
  TWTA alignment, followed by an exhaustive swap hill-climb. It maximises the worst aggregate C/I.

## Notes

* **Separate TX/RX patterns.** Give the TX pattern for FWD and the RX pattern for RTN
  (`gxt: {fwd: ..., rtn: ...}`). If only one file is given, it is used for both directions.
* **Beam map.** The map shows the beam contours without a coastline background. The map image can
  be pasted behind it in Visio.
* **Visio compatibility.** The `.vsdx` is generated directly as Office Open XML. It has been checked
  in LibreOffice; open it in Visio before relying on it.
