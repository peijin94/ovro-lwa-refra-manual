# Smart refraction correction for OVRO-LWA

**Design memo and small archive experiment · 28 December 2026 UTC**

Start by measuring **how distinct regions move between nearby times at the same frequency**. Use the most reliable views of the extended radio disk to determine **the absolute position offset**. Give more weight to motion shared by several independent regions. A bright feature can move differently in every band, even when its apparent motion fits the refraction law.

**[May 14 manual comparison](may14.md)**. With 18 manual anchors withheld one at a time, the median difference at 50 MHz was 19.6″ for interpolation between adjacent anchors, 36.1″ after adding MFS tracking and 38.9″ after adding fine-channel tracking. Use interpolation as the baseline between trusted anchors. Require independent spatial evidence before allowing the radio images to change that prediction.

## Current prototype

[track.py](track.py) writes a proposed correction CSV and a quality table. Without manual input, it finds candidate disk references and estimates shifts between them. With a manual table, only the supplied anchors set the absolute position. [External observer benchmark and commands](external.md) documents the tests on 15 sessions and the independent May 14 check.

The new tracker estimates the departure from interpolation separately in each frequency. A source moving at constant velocity at a given frequency cancels from that calculation even if every other frequency has a different velocity. The tracker checks consistency across bands, brightness cuts and anchor displacements before modifying the dispersive term. A single accelerating source can still mimic refraction. Independent region tracking remains future work.

## Spatial and temporal pilot

**Use the solar disk to nominate a reference and use same-frequency image pairs to track its motion.** Keep catalog sources as independent spot checks. The [October full fields](results/oct10-1650-full-fov-comparison.png) show how solar structure can dominate those positions. Even the persistent [July 80 MHz source](results/jul16-185446-full-fov-source.png) is about 4.55° away from disk center.

[July example](results/anchor-july.png) · [Validation plot](results/anchor-comparison.png) · [FCH diagnostics](results/anchor-fch.tsv) · [MFS diagnostics](results/anchor-mfs.tsv) · [Code](anchor_pilot.py)

### How to choose a reference

1. **Measure relative motion first.** The pilot clips each background-subtracted image at 0.4 MK and uses same-frequency cross-correlation with subpixel refinement. For each pair within 180 s, estimate the change at 50 MHz from the componentwise median of the measured sky shifts divided by $q_k$. Require at least four usable training bands, similarity ≥0.8, and shifts smaller than a quarter of the field along each axis. Split the sequence at gaps above 60 s.
2. **Fit one trajectory per connected set.** Fit all the differences at once with a robust least-squares solver. Weight each pair by its scatter across bands with a 45″ floor and a Huber transition at 1.5 times that scale. This allows later frames to constrain earlier ones and keeps one bad adjacent registration from shifting every subsequent frame.
3. **Check the disk shape independently.** For training bands above 43 MHz with peaks below 2 MK, find the largest connected component at 0.12, 0.18 and 0.24 MK. Estimate its center from 16 pairs of opposing angular sectors. Require broad angular coverage, stability across levels and at least four usable bands with a spread in $q$ of at least 0.4. Fit a slope and intercept to the centers. These thresholds are pilot choices. The gates can miss usable diffuse arcs during a burst.
4. **Rank viable frames using both measurements.** Penalize unstable limb estimates, large discrepancies on incident time links, and disagreement with other disk fits transported to the same epoch at 50 and 80 MHz. Select the lowest score. Use that frame's intercept for the segment and add the measured relative motion to its slope in 50 MHz units. A common disk asymmetry can still bias every accepted frame.
5. **Separate evidence from interpolation.** A single frame with no reliable links can be interpolated in elapsed UTC time only if its immediate neighbors are measured and connected to each other. Never extrapolate at the ends or propagate across a gap. Leave the trial terms blank when there is no spatial reference. Candidate fits are provisional.

### What worked and what failed

The FCH sample uses the 72 epochs described below. The 48 MFS epochs are four 12-frame windows centered near July 16 at 18:54:46 and October 10 at 16:50, 17:10 and 18:00 UTC in 2026. We used 13 sampled FCH bands or 12 MFS bands (34.1–84.6 MHz) and reserved every second channel for testing. Each comparison uses only epochs where both methods returned a result. The samples differ in cadence, activity and observing date, so these numbers cannot rank the two products.

| Test | Matched epochs | Baseline median | Pilot median | Pilot better |
|---|---:|---:|---:|---:|
| FCH, relative to segment start | 68 | 194.0″ | 42.6″ | 61 |
| MFS, relative to segment start | 36 | 20.4″ | 20.1″ | 21 |
| FCH, omitted interior frame | 64 | 92.0″ | 46.1″ | 48 |
| MFS, omitted interior frame | 33 | 28.3″ | 21.1″ | 25 |
| November 21, omitted manual label at 50 MHz | 4 | 31.8″ | 64.5″ | 1 |

- **Relative tracking.** Compare a sum of adjacent shifts with the joint solution. For each epoch, take the median radial discrepancy from direct registration to the first frame at the reserved frequencies. A time link spanning the same two frames can be present in training at other frequencies.
- **Time interpolation.** Remove all training links involving the target. Fit the remaining trajectory, interpolate between its two neighbors, and predict the motion from the preceding frame to the missing frame. Compare with zero change, using registrations on reserved channels for scoring only. These errors measure agreement with image motion. The pilot does not establish a physical ionospheric correlation time.
- **Absolute alignment.** Keep the images but withhold one manual label. Compare the median of the other three manual 50 MHz offsets with their median after transporting each offset to the target using the fitted relative motion. The four labels span only 90 s. The worse result warrants independent labels on more days before applying corrections. This checks motion transfer between manual labels, not the absolute accuracy of the disk fitter.

On July 16, the 18:54:46.6 burst had **zero accepted time links**. At 52.43 MHz the peak rose to 36.74 MK, between frames with peaks of 1.60 and 1.37 MK. The spatial checks nominated both neighbors. The solver selected 18:55:06.7 and interpolated the burst over the 50.2 s bracket. The two spatial estimates disagree by 98″ at 50 MHz after accounting for measured motion. This is an uncertainty warning, not an independently calibrated error bar.

Across the other windows, only November 18 supplied a provisional disk reference (18:36:35.337 UTC). The November 21 and December 3 FCH intervals and all three October MFS intervals remain relative. The next useful experiment is to extend those windows until there are clean references on both sides, then withhold entire groups of independent manual labels to measure how far an anchor transfers reliably.

### Running the diagnostic

From the project root, a local smoke check on the four example HDFs is

```sh
python smart-refra/anchor_pilot.py data/*.hdf --manual manual_corr.csv --output smart-refra/results/anchor-local.tsv
```

For science runs, pass an ordered set of original Level 1 Stokes I HDFs of one product. The pilot assumes a common axis-aligned sky grid apart from origin changes and loads the selected planes into memory. It also reads local sampled NPZ caches with arrays `times` (UTC strings), `images` (time, band, y, x in K), `hz` (time, band), `origin` (x,y of the first pixel in arcseconds) and `scale` (signed arcseconds per pixel). The local archive samples and figures are in ignored directories.

```sh
python smart-refra/anchor_pilot.py smart-refra/data/anchor-fch.npz --manual manual_corr.csv --output smart-refra/results/anchor-fch.tsv
python smart-refra/anchor_pilot.py smart-refra/data/anchor-mfs.npz --output smart-refra/results/anchor-mfs.tsv
uv run --with matplotlib --with numpy python smart-refra/plot_anchor_pilot.py
```

The output is a diagnostic TSV. The status is `candidate` for the chosen reference, `tracked` for its measured neighbors, `relative` for measured motion without a disk reference, `interpolated` for an isolated missing epoch and `unlinked` when no estimate is possible. The `relative_x50` and `relative_y50` columns measure dispersive changes from the named reference. The `trial_a*` and `trial_b*` columns are provisional contributions in arcseconds, with the convention defined below. The manual CSV is read only for scoring. No correction is applied.

## What to estimate

Take an ordered sequence of at least ten Level 1 Stokes I cubes as a starting point. Fit two sky coordinates simultaneously. Use a reference frequency $f_* = 50\,\mathrm{MHz}$ and work in arcseconds throughout the optimizer.

$$
q_k=(f_*/f_k)^2,\qquad
\mathbf d_{tk}=q_k\mathbf a_t+\mathbf b_t .
$$

- $\mathbf a_t=(p_{x0},p_{y0})/f_*^2$ is the **dispersive contribution** at 50 MHz. Allow it to change on scales of roughly 1–10 minutes. The total displacement at 50 MHz is $\mathbf a_t+\mathbf b_t$.
- $\mathbf b_t=(p_{x1},p_{y1})$ is the **frequency-independent offset**. Start with one unknown vector per continuous, consistently calibrated segment. A constant can be nonzero.
- $\mathbf d$ is the apparent offset. Correct a sky coordinate with $\mathbf r_{\rm corrected}=\mathbf r_{\rm observed}-\mathbf d$. Export $p_{x0}=a_x(50\times10^6)^2$ and likewise for $y$. The exported law uses Hz, so P0 has units of arcsec Hz² and P1 has units of arcsec.

Ten frames at 10 s spacing span only 90 s. At 30 s spacing they span 270 s. Use the actual time differences. Prefer 15–30 minutes of context when available, including frames on both sides of a burst. A short sequence can estimate local movement but may not constrain the long timescale or absolute position.

## Why fitting each image independently is fragile

The [existing method](https://github.com/ovro-eovsa/lwa-solar-util/blob/main/Refraction_corr.md) thresholds the image, cleans the binary mask and locates its area centroid. The [implementation](https://github.com/ovro-eovsa/lwa-solar-util/blob/main/lwasolarutl/refraction_corr.py) normally retains frequencies above 45 MHz with a peak below 2 MK and a finite center. It fits a straight line in $1/f^2$ per axis. Its record interpolation operates after those fits. See also the [OVRO-LWA technical note](https://zenodo.org/records/22832312).

A bright off-center region can change the mask, hide the limb or eliminate a useful channel entirely. A large number of nearby frequencies can still give a poorly constrained slope and intercept. A smooth fit to biased centers remains biased. Finally, emission at different heights can have genuinely different shapes and locations. Forcing a moving burst to line up across frequency could erase the motion we want to study.

## What I measured on inti

I read the first 24 files with filename time at or after 18:30:00 UTC on each date below, restricted to `YYYY/MM/DD/*lev1_fch_10s.*image_I.hdf` under `/nas7/ovro-lwa-data/hdf/slow/lev1`. I used `DATE-OBS` for elapsed time. The archive also has `mfs` products at corresponding times. Keep the two product types separate.

| UTC date and time span | Median spacing | Channels and MHz range | Pixel scale | Frames passing existing fit | Median channels used |
|---|---:|---|---:|---:|---:|
| 2024-11-18 18:30:04–18:41:36 | 30.09 s | 144, 31.95–86.70 | 90″ | 24/24 | 109 |
| 2024-11-21 18:30:04–18:41:36 | 30.09 s | 144, 31.95–86.70 | 90″ | 19/24 | 53 |
| 2026-12-03 18:30:27–18:40:09 | 10.10 s | 180, 18.17–86.70 | 108″ | 1/24 | 6.5 |

All 72 cubes decoded to 256 × 256 images per channel. I used the [local decoder](../util.py) and the [local fit](../auto_fit.py) with the equivalent `min_size` argument for scikit-image 0.25.2 on inti. All three windows had 109 channels above 45 MHz and required 32 surviving channels. The last window contained all-NaN planes and a **220.7 s gap** from 18:34:48.1 to 18:38:28.8. The `10s` filename token alone would have concealed both the different cadences and the gap.

### How near-limb and off-disk emission can bias a fit

[Observed, automatic and manual contours](results/manual-comparison.png) · [All four matched frames](results/manual-comparison.pdf)

The four local 2024-11-21 HDFs matched the archive files byte for byte. The fixed lines mark X = 0 and Y = 0. The dotted circle uses the optical radius at the observation time from `RSUN_OBS` (971.15″ here). The extended radio disk can be larger and change shape with frequency. Cutting away everything outside the circle would discard useful disk information.

The contours extend much farther toward positive X. A bright source near or beyond the limb can merge with the disk contour, pull an area centroid toward the source and displace even a fitted ellipse. A contour shared with a source can survive connected-component filtering. If the extension changes with frequency, the fitted dispersive term can absorb part of that change. Smoothing over time leaves a persistent bias in place.

At 18:38:06.341 UTC, the automatic fit used 62 channels between 63.3 and 86.7 MHz. At 70 MHz it differs from the [manual table](../manual_corr.csv) by 587″. Extrapolating to 50 MHz gives $(+1431,+230)$ arcsec for the automatic fit and $(-265,+29)$ arcsec for the manual row, a separation of 1707″ before rounding. The manual row has both intercepts set to zero. This disagreement alone cannot separate source bias from extrapolation error or determine the true position.

To regenerate the comparison, run `uv run --with-requirements requirements.txt --with matplotlib python smart-refra/plot_contours.py` from the repository root. The plot uses every channel in the viewer's default range with SNR above 10 and the viewer's default contour level and power index. It saves the first matched frame as a PNG and all matches as a PDF. These figures compare the existing independent fit with the manual rows. The time-series experiment below tests relative shifts separately.

### Can adjacent frames predict motion in unseen channels?

I ran a small **relative-motion** experiment. Each entry below is a median over adjacent frame pairs of the median 2D prediction error over their held-out channels, in arcseconds. Smaller means closer agreement with measured image motion.

| Window | Eligible pairs | Zero motion | Same shift at all frequencies | Dispersive change only | Both terms free per pair |
|---|---:|---:|---:|---:|---:|
| 2024-11-18 | 23 | 121.6 | 47.5 | **38.9** | 49.5 |
| 2024-11-21 | 23 | 77.3 | **34.4** | 37.4 | 37.5 |
| 2026-12-03 | 22 | 48.4 | 35.1 | 30.1 | **27.5** |

The dispersive-only predictor beat zero motion on **64 of 68 pairs**. It beat the frequency-independent predictor on **49 of 68**. Even the third window supplied 22 usable relative measurements despite yielding only one independent fit. The constant-shift control won on November 21. Keep it as a diagnostic for common pointing changes, morphology or inadequate frequency leverage.

The result weakens when extrapolating. Holding out the entire 36–48 MHz group gave dispersive-only errors of **174, 133 and 70 arcsec** in date order, over 18, 23 and 22 pairs. The trial used no channels below 36 MHz. It cannot establish performance near 18 MHz. These are internal consistency measurements on three short windows, with correlated frequencies and shared frames. They do not establish absolute astrometric accuracy or identify the physical cause of the motion.

<details>
<summary>Reproduction details and sign check</summary>

1. Select the nearest actual channel to each nominal frequency 36, 40, …, 84 MHz. Use the actual Hz values for $q$. For each image subtract its spatial nanmedian, replace missing pixels with zero, clip to [0, 400000] K and multiply by a separable Tukey window with $α=0.25$. Skip empty images. This fixed clip is a starting experiment.
2. Register the earlier image to the later one at the same frequency with `phase_cross_correlation(later, earlier, normalization=None, upsample_factor=20)`. Convert the returned row and column shift to $(x,y)$ with the signed pixel scales and add the later minus earlier sky coordinate of pixel (0,0). On these grids that origin is `CRVAL + (1 - CRPIX) * CDELT`. Keep pairs separated by at most 60 s and channels with $\sqrt{\max(0,1-\mathrm{error}^2)}\ge0.8$. This similarity score is a screening heuristic. See the [registration algorithm](https://doi.org/10.1364/OL.33.000156) and [scikit-image interface](https://scikit-image.org/docs/stable/api/skimage.registration.html#skimage.registration.phase_cross_correlation).
3. Train on nominal 36, 44, …, 84 MHz and score on 40, 48, …, 80 MHz. Require at least four training and three held-out measurements. Repeat with 36, 40, 44 and 48 MHz held out together and train on the rest. For measured motion $\mathbf m_k$, use the componentwise median of $\mathbf m_k/q_k$ for dispersive change, or of $\mathbf m_k$ for a common shift. The two-term comparison uses SciPy `least_squares` with `soft_l1` and a 40″ scale per coordinate.
4. For a local sign and scale check, inject $(120,-75)q_k$ arcsec into copies of each of the four local frames with cubic shifts and median padding. Register each shifted image to its original using the same later/earlier order and recover the componentwise median over all 13 frequencies. The four errors in the inferred 50 MHz contribution were 0.48, 0.24, 0.24 and 1.18 arcsec. This easy self-copy test has no independent noise or changing morphology.

</details>

### Does the alignment hold over several minutes?

[Time series](results/motion.png) · [48.03 MHz contours](results/contours.png) · [Four-model comparison](results/models.png) · [All plots as PDF](results/refraction-pilot.pdf) · [Per-frame measurements](results/measurements.tsv)

I summed the adjacent dispersive shifts at 50 MHz, starting from zero in each continuous segment and resetting after the 220.7 s gap. I then registered each later image directly to the first image of its segment at each held-out frequency. This checks how much the summed prediction disagrees with a direct measurement across the same time span. It uses the same preprocessing, similarity cut and minimum of three accepted test channels as the adjacent test. The four reference frames are excluded from the scores. Of 408 possible comparisons, 373 passed the channel cut.

| Date | Median reference error with zero shift | Median reference error with summed shifts |
|---|---:|---:|
| 2024-11-18 | 1096.6″ | 342.4″ |
| 2024-11-21 | 953.7″ | 180.9″ |
| 2026-12-03 | 81.0″ | 207.1″ |

Each entry is the median over frames of the median 2D error across accepted channels. On December 3, the summed shifts increased the median mismatch despite improving 21 of 22 adjacent pairs. Both drift and changes in source shape can contribute. The contour plot shows the first and last frames at one held-out frequency, with residuals in **arcminutes**. The next solver should test longer time links before using accumulated shifts as corrections.

The measurement table stores apparent motion in arcseconds relative to each segment start. Empty step and error fields at the reference epoch indicate that there is no previous frame to compare. Absolute P0 and P1 remain undetermined.

## Proposed first solver

### 1. Prepare a consistent sequence

Read headers first. Sort by full UTC timestamp, retain filenames and validate Stokes I, frequency units, pointing, pixel scales, polarization, beam and correction state. Reject already corrected data. Split incompatible products, calibration changes and long gaps. For a first pass split at gaps above 60 s, then test sensitivity to that choice. Keep the measured cadence inside each segment.

Read selected planes on demand. Match physical frequencies across files. Account for the HDF plane resizing in [util.py](../util.py). Reproject mismatched WCS grids to common sky coordinates and match beams between images compared at the same frequency when necessary. Apply the WCS origin change only once. Track valid overlap and reject wraparound peaks. Streaming adjacent frames and a few reference frames avoids keeping a long sequence of full cubes in RAM.

### 2. Measure motion without assuming the same solar morphology at every frequency

At each frequency, register nearby times. Start with adjacent pairs, add links at two or three cadences and to a nearby stable reference. The longer links limit accumulated drift. Compare two views of each image, a compressed-brightness disk and a smoothed gradient map of its diffuse boundary. Give each independent frequency group a limited total weight.

Estimate reliability from overlap, peak ambiguity, peak width, agreement between the two views and consistency around triples of frames. For example, $\mathbf m_{ij}+\mathbf m_{jl}$ should approximately equal $\mathbf m_{il}$. Suppress compact regions that vary rapidly relative to a running same-frequency median after coarse alignment. Refit once. A high peak alone should not veto a channel whose diffuse boundary remains visible.

### 3. Supply absolute position information

**Relative shifts alone leave four unknown constants per disconnected segment.** Adding a fixed vector to every $\mathbf a_t$ or every $\mathbf b_t$ changes no time difference. A time smoother cannot determine those constants. Even a perfectly stable, frequency-dependent solar asymmetry can mimic a persistent dispersive offset.

Use the following anchors in order of availability and reliability.

- **Automatic disk anchors.** After preliminary relative alignment, build a robust temporal stack separately at each frequency. Fit opposing limb midpoints or a robust ellipse to the extended emission at several contour levels. Fit size and ellipticity separately by frequency, with beam-aware weights. Require broad azimuthal coverage, agreement between opposite sectors and stability under level changes. Do not fix the radio radius to 960″. Convert stack centers back to the reference epoch using the preliminary shifts.
- **Quiet individual frames.** Use high-quality single-frame disk fits as additional noisy constraints. Downweight incomplete arcs and narrow frequency spans. A center at one frequency constrains only $q\mathbf a+\mathbf b$. Separating the terms needs a spread in $q$ or a trusted independent constraint on one term.
- **Optional external anchors.** Permit a reviewed manual row, a calibration measurement or a nearby trusted solution from the same continuous segment. Record provenance and uncertainty. Keep such rows out of independent validation.

**Test for source bias before accepting a contour anchor.** Divide the boundary into azimuth sectors around a preliminary center. Fit opposing diffuse arcs with equal weight per sector and repeat while leaving out one sector and its opposite. Compare the spread of the resulting centers with the uncertainty from the beam and repeated measurements. Check several brightness levels and mask compact excess emission relative to the diffuse disk model, including sources projected inside the limb. If one sector controls the result or too few clean opposite arcs remain, reject that anchor. Keep the segment relative unless another reliable anchor is available. Use the November 21 positive-X extension as a test case.

If the disk is obscured throughout a segment and no external anchor is available, report motion relative to a named reference frame. Keep absolute coefficients blank. The convention of centering the quiet radio disk on the optical Sun is itself a source of systematic uncertainty.

**An explicit starting solution.** For a constant intercept, estimate each pair's change in $\mathbf a$ by taking the weighted median of $\mathbf m_{ijk}/q_k$ per coordinate. Solve for relative $\tilde{\mathbf a}_t$ on the graph of frame pairs with one reference set to zero. Now fit the remaining four constants from reliable centers using

$$
\mathbf c_{tk} - q_k\tilde{\mathbf a}_t
\simeq q_k\mathbf a_{\rm ref} + \mathbf b_{\rm segment} .
$$

This pools frequency coverage over many epochs. A frame with only one reliable band can still help if the other frames constrain the slope. Use $\mathbf a_t=\tilde{\mathbf a}_t+\mathbf a_{\rm ref}$ to initialize the joint refinement. Releasing the arbitrary reference constraint at this step lets the anchors set the absolute solution.

### 4. Solve all times together

For each edge $i\rightarrow j$ at channel $k$, predict the measured displacement with $q_k(\mathbf a_j-\mathbf a_i)+(\mathbf b_j-\mathbf b_i)$. Let $\mathbf c_{tk}$ be an absolute center measurement in arcseconds. Minimize a robust weighted objective over the sequence.

$$
\begin{aligned}
J ={}& \sum_{ijk} w_{ijk}\,\rho\!\left(
 \frac{\|\mathbf m_{ijk}-(\mathbf d_{jk}-\mathbf d_{ik})\|}{\sigma_{ijk}}\right)\\
 &+\sum_{tk} v_{tk}\,\rho\!\left(
 \frac{\|\mathbf c_{tk}-\mathbf d_{tk}\|}{s_{tk}}\right)
 + R_a + R_b .
\end{aligned}
$$

Use a Huber loss and sparse iteratively reweighted least squares. Estimate the error scales from registration repeatability and scatter among sectors or contour levels. Bootstrap frequency blocks and time blocks together to account for correlated errors. Reusing the same frames for stacks and individual anchors can produce overly small uncertainties.

- **Dispersive term.** Give each segment a free mean $\bar{\mathbf a}$. For $\mathbf z_t=\mathbf a_t-\bar{\mathbf a}$, penalize the innovation $\mathbf z_j-r\mathbf z_i$ between consecutive times, with $r=\exp[-(t_j-t_i)/\tau]$ and variance proportional to $1-r^2$. Try $\tau$ of 60, 180 and 600 s plus a weakly regularized control. Tune the amplitude separately. Allow large changes supported by multiple bands.
- **Constant term.** First enforce $\mathbf b_t=\mathbf b_{\rm segment}$. Compare against a much slower drift and a piecewise-constant model with a penalty for jumps. Introduce a jump only with broad frequency support and evidence from calibration metadata or held-out bands. Check the slope–intercept covariance before interpreting a jump.
- **Quality control.** Check the rank and spread of the weighted $[q,1]$ design, the number of independent bands and the residual pattern versus frequency. Propagate the joint covariance into predicted shifts at the band edges. A small residual near the center of the fitted band can coexist with very large low-frequency uncertainty.

## Other approaches worth testing

| Approach | What it buys | Failure to watch for |
|---|---|---|
| Robust disk centers with a shared intercept and time prior | Cheap baseline that isolates the benefit of pooling frames | A persistent asymmetric disk biases every frame |
| Same-frequency registration plus disk anchors | Uses bright intervals and preserves stable differences between frequencies | A changing compact source can dominate the apparent motion |
| Joint per-frequency template and translation fit | Alternately align frames, estimate a robust template and mask variable residuals | Templates absorb the constant offset without an independent center constraint |
| Quiet-background plus sparse transient decomposition | May expose a weak disk under intermittent bursts | A long-lived active region can enter the background model |
| Learned quality weights or limb masks | Large archive supports training on synthetic shifts and reviewed hard cases | Leakage across adjacent frames and copying the old fit's biases |

Try the first two together. Add template refinement only where the pairwise residuals show a benefit. A learned model should initially predict masks or measurement confidence so the displacement law and failure decisions stay inspectable.

## Output and evaluation

Produce one row per input epoch in `corrections.csv` with **`Time,px0,px1,py0,py1`**, matching the [manual tool](../README.md). Store UTC fractions. Use a companion `quality.csv` keyed by filename and time for segment, status, evidence counts, anchor source, frequency support, uncertainties and rejection reason. Flag duplicate epochs explicitly. A time-only CSV cannot represent two conflicting solutions for the same instant.

| Status | Meaning and action |
|---|---|
| `anchored` | Direct absolute support and usable frequency span. Export coefficients. |
| `tracked` | Connected to reliable anchors by measured relative motion. Export if uncertainty passes. |
| `interpolated` | Short bounded gap without a usable measurement. Mark explicitly and require acceptable uncertainty. |
| `relative_only` | Only differential motion is supported. Save relative results separately. |
| `review` | Ambiguous, disconnected, inconsistent or too uncertain. Leave coefficients blank. |

Start with a diagnostic plot showing both components of $\mathbf a$ and $\mathbf b$, uncertainty bands, anchor times and gaps. Add frequency–time residual maps and matching before/after contours at low, middle and high frequency. Send the most uncertain or contradictory frames to the manual tool first.

**Acceptance experiment before automatic application**

1. Inject known 1, 3 and 10 minute trajectories, a nonzero constant intercept, slow drift and a pointing step into real sequences. Compare recovered *changes* between original and injected runs. Separately use synthetic disks with known absolute centers. Test gaps, missing bands, image edges and moving off-limb bursts.
2. Compare the current fit, its interpolated output, a shared-intercept disk fit and the joint solver. Split development and evaluation by observing day and event. Hold out complete frequency ranges and contiguous time spans. Include fch and mfs as separate test sets.
3. Report median and 90th-percentile radial shift error by frequency in arcsec and beam fractions, coverage at fixed error, false corrections on unreliable frames, interval calibration and recovery of genuine burst motion. Compare on common successful epochs and report failures separately. Smooth coefficient curves alone are insufficient.
4. Review the November 21 disagreement first. Then test whether the bright December 3 interval can be anchored on **each side** of the gap. If only relative motion is identifiable, that is the correct result. Expand to more days before choosing operational confidence thresholds.

Only after validation should a separate command optionally resample images. Use a single subpixel transformation with valid-pixel masks, no circular wrapping, consistent WCS and the same correction for all polarizations. Preserve the original Level 1 files and test that an already applied correction cannot be applied twice.
