# May 14, 2026 · What should smart-refra track?

**Keep the frequency-dependent solar structure. Estimate refraction from motion shared by independent features.** This event shows two ways a tracker can go wrong. The brightest feature can switch abruptly between adjacent frequencies. More subtly, one continuous bright core can move almost exactly as the refraction model predicts, even after manual correction.

[Manual contours](results/foxsi/may14/manual-contours.png) · [Two peaks and slow drift](results/foxsi/may14/source-evolution.png) · [Full timeline](results/foxsi/may14/timeline.png) · [Analysis script](may14_diagnostics.py)

## What the manual table constrains

I matched the May 14 entries in `../foxsi-event/manual_corr.csv` to the full fractional UTC timestamps in both Stokes I products. The 29 hand-selected rows match the release CSV. I excluded one unrelated November 2024 row. Linear interpolation in elapsed time reproduces the other 117 rows of the movie table. The typical interval between manual entries is 140 s. The longest gap between observations is 802.5 s.

The table describes apparent displacement in arcseconds. For frequency $f$ in Hz, define

$$
q_f=(50\times10^6/f)^2,\qquad
A_t=(p_{x0},p_{y0})/(50\times10^6)^2,\qquad B_t=(p_{x1},p_{y1}).
$$

Subtract $q_f A_t+B_t$ once from the original sky position. Both components of $B_t$ are zero throughout the table. This fixes the reference frame for this comparison. The data do not independently determine a zero frequency-independent offset. The observer used visible low-frequency sources to pick the anchors, so agreement with them measures how well we reproduce that registration.

## The apparent source changes with time and frequency

Each entry below is a directly labeled frame. Positions are the corrected MFS core centers in solar $(X,Y)$ arcminutes. The last column measures the distance between the low and high bands.

| UTC | 43.25 MHz | 57.03 MHz | 80.00 MHz | 43–80 separation |
|---|---:|---:|---:|---:|
| 19:08:41.8 | (−7.8, 12.2) | (−6.7, 12.7) | (−5.6, 13.0) | 2.3′ |
| 19:21:24.2 | (−5.2, 14.3) | (−5.4, 14.1) | (−4.2, 13.4) | 1.3′ |
| 19:27:15.3 | (−9.1, 16.5) | (−7.4, 15.6) | (−4.6, 13.8) | 5.3′ |
| 19:40:47.8 | (−8.4, 16.0) | (−7.8, 16.2) | (−4.6, 12.1) | 5.4′ |

The 43 MHz peak starts south of the 80 MHz peak and later lies north of it. At 19:21:24, a separate low-frequency feature dominates at 20.28 MHz near (+54.7′, −10.3′). A fit that forces all bands to coincide would erase these differences. The observations contain gaps between these examples.

**A change of dominant peak.** At 19:47:29 the 57.03 MHz MFS image contains two local maxima of 2.606 and 2.580 MK. In the fine channels the brightest core jumps from (−1.4′, 3.7′) at 57.219 MHz to (−7.8′, 15.4′) at 57.601 MHz. That is a 13.3′ jump across channels whose manual corrections differ by 2.8″. The transition moves to 63.34–63.73 MHz only 20.1 s later, then back to 58.37–58.75 MHz at 19:48:19. A change of relative brightness explains the jump without requiring a single source to travel that distance.

**A smooth but ambiguous drift.** From 19:08:41.8 to 19:21:24.2, all 30 frames have one connected 90% peak in each of 108 fine channels from 41.14 to 82.10 MHz. The manual change in $A$ is (−225, −76)″. The existing fine-channel image tracker gives (−99, +38)″. A separate fit of $q_f v$ to the *remaining corrected core motion* gives $v=(+126,+96)$″ and reduces the vector RMS from 129″ to 21″. Nine MFS bands give (+121, +98)″. A single bright region can therefore pull the tracker toward a different solution even when adjacent frequencies agree. Residual refraction, frequency-dependent solar evolution and imaging effects can all contribute.

### A check that cancels the correction

For three co-temporal positions $P_l,P_m,P_h$ at fixed frequencies, use

$$
w=\frac{q_m-q_h}{q_l-q_h},\qquad C_t=P_m(t)-wP_l(t)-(1-w)P_h(t).
$$

Both $A_t$ and $B_t$ cancel algebraically. Compare $C_t$ across times. A change means the position spectrum changed shape beyond any common offset plus $1/f^2$ shift. A small change cannot certify refraction because a solar displacement proportional to $q_f$ also cancels.

With the three MFS bands above, $|C_t-C_{19:08:41.8}|$ is **0.59′ at 19:21** and **2.85′ at 19:40**. The latter is 2.77–2.85′ across 60%, 80% and 90% thresholds. Twelve fine-channel triplets, matched by channel index within each band, give a median of 2.86′ at 90%. The two image products share observations. Native beams differ and the pixel spacing is 1.8′. These are descriptive shifts of the bright emission, with no claim of subpixel astrometric accuracy or unique physical source identity.

## Test against the manual labels

Split the sequence when the gap exceeds 60 s. Within each run, withhold one or two interior anchors and keep the images. Interpolate the surrounding manual $A$ values in time. For the image-assisted alternatives, subtract the pilot's relative trajectory $D$ at each retained anchor, interpolate $A-D$, then add $D$ at the target. This gives each method the same two endpoints and removes any arbitrary zero of $D$.

| Withheld per trial | Evaluated predictions | Time interpolation | With MFS tracking | With fine-channel tracking |
|---|---:|---:|---:|---:|
| [One anchor](results/foxsi/may14/holdout-1.tsv) | 18 | **19.6″** | 36.1″ | 38.9″ |
| [Two successive anchors](results/foxsi/may14/holdout-2.tsv) | 30 | **27.4″** | 39.3″ | 39.2″ |

Entries are median radial differences at 50 MHz. The second test uses 15 overlapping pairs. Its 30 predictions are correlated. This comparison tests interpolation between trusted anchors on one event. Fully automatic selection of the anchors needs its own evaluation.

## Proposed change to smart-refra

1. **Track regions separately.** At each frequency, register opposite diffuse limb sectors and individual compact components at several time lags. Keep both peaks during a crossover. Record sizes, peak ratios, separations and local registration residuals. When component identity is uncertain, suspend that match.
2. **Let solar motion depend on both time and frequency.** Model a same-frequency displacement in region $r$ as $d_{r,f}=q_f\Delta A+\Delta B+\Delta S_r(f)+\epsilon$. Fit a smooth frequency curve for each persistent component whose coefficients can change with time. Allow breaks when a new component appears. Changes in within-band separations and in $C_t$ expose evolution that the shared translation cannot absorb.
3. **Require independent evidence to move an anchor-based estimate.** Start with a constant $B$ per event and a smooth $A_t$ between trusted manual or quiet-disk anchors. Test whether a shift inferred from one set of regions predicts other, spatially separate regions. Neighboring channels of one bright source count as one tracer. With a single moving tracer, a $q_f$ term can be transferred between $S_r$ and $A$ without changing the image. Report that ambiguity and retain the interpolation with increased uncertainty. Outside supported intervals, report relative motion or request an anchor.
4. **Judge success on withheld manual intervals and independent regions.** Repeat the two tests above, include other events and track how often the method abstains. Specifically check that a correction preserves the double peak at 19:47:29 and the changing frequency separation around 19:27.

## Reproduce

Run from the project root with the sibling FOXSI event folder, the Python dependencies of `anchor_pilot.py` and Matplotlib.

```sh
python smart-refra/may14_diagnostics.py ../foxsi-event
```

The script reads the central 113 × 113 pixels of each original Level 1 Stokes I plane for core measurements. It locates the connected island containing the maximum and weights its pixels by brightness above the chosen threshold. The 2 MK display cut selects prominent solar emission here. The pilot uses its own full-field registration and sampled bands. The script writes raw positions in arcminutes, relative shifts in arcseconds, validation tables and figures under `results/foxsi/may14/`. Use `--reuse` only for an unchanged dataset.
