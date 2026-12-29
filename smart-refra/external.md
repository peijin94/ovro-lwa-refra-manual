# Smart-refra with a second observer’s correction tables

**Use the tracker to fill gaps between trusted references.** On the external MFS data it recovered large changes that interpolation missed. The fully automatic mode still leaves many active frames without an estimate.

[Comparison plot](results/external/comparison.png) · [Contour examples](results/external/examples.png) · [Per-row shifts](results/external/shifts.tsv) · [File audit](results/external/files.tsv)

## Matching the data

The ZIP contains 15 CSVs with 243 unique whole-second UTC labels. I read the fields by name, used the dates in the rows, ignored Finder sidecars and kept sessions that cross midnight together. The downloaded Level 1 Stokes I data cover 242 distinct observation seconds in both MFS and fine channels. This includes a nearby comparison frame without a matching label. Of the 484 files, 480 are HDFs and four are the December 2023 FITS originals. All 36,816 planes decode and contain finite values.

A match requires a unique header timestamp within the stated UTC second. The 241 matched labels are available with the exact [MFS timestamps](results/external/matched-manual-mfs.csv) and [fine-channel timestamps](results/external/matched-manual-fch.csv). Eleven pairs on March 28 differ by 0.1 s between products. Two manual times remain unmatched.

| Manual timestamp UTC | Closest Level 1 timestamp | Treatment |
|---|---|---|
| 2024-05-14 16:54:52 | 16:55:03.569 | The later frame has its own label. |
| 2024-05-17 22:30:05 | 22:30:03.730 | Retained for inspection only. |

One frame at 2024-05-29 14:29:00.722 has extreme positive and negative values across the field at 70.808 MHz MFS and 72.914 MHz FCH. The tracker excludes planes whose maximum absolute brightness exceeds 100,000 times the median across their cube before it clips bright emission. The original files stay unchanged. Eight additional fine channels in five frames have peaks above 100 times the cube median and negative values exceeding 20% of the peak magnitude. They are marked for review and retained.

## Shift convention and sanity check

For each coordinate the table gives the apparent displacement in arcseconds. With frequency in Hz, subtract $p_0/f^2+p_1$ from the original WCS once. Across the 241 matches the median radial displacement at 50 MHz is 837″ and the largest is 2,102″. The median magnitude of the frequency-independent vector is 378″. Both intercepts are zero on only 65 frames. A single universal zero intercept would therefore misrepresent many of these observations.

A separate geometric check used the 67 images where the diffuse disk passed the shape tests. Subtracting the manual shifts reduced the median radial offset of the fitted disk at 50 MHz from 542″ to 243″. It moved 56 of those 67 estimates closer to the origin. Disk shape and manual alignment are both imperfect references.

## Tracking between anchors

Let $L$ and $R$ be two trusted images surrounding a target $T$, and let $w$ be the fraction of elapsed time from $L$ to $T$. In each physical band register $L$ to $T$ and $T$ to $R$ separately. Measure the target’s departure from a straight line at that frequency.

$$
d_f = (1-w) (P_T-P_L)_f - w (P_R-P_T)_f
$$

An arbitrary source position and a constant velocity **specific to that frequency** cancel. Divide each departure by $(50/f_{\rm MHz})^2$ and combine the results robustly. This step estimates the additional dispersive shift at 50 MHz. Keep the frequency-independent contribution interpolated between the references.

The [prototype](track.py) compares two intensity caps, 0.15 and 0.4 MK. It checks the lower and upper frequency groups, scatter across bands, consistency with the total known endpoint motion and a one-pixel floor. It requires at least five matched bands spanning 0.45 in the frequency factor. If the departure is smaller than the largest check, retain linear interpolation. Otherwise apply a fraction $1-(\mathrm{floor}/|d|)^2$ of the estimated departure. These are experimental thresholds. The two caps sample the same sky, and nonlinear source motion can still imitate refraction.

## Validation

The table reports median radial differences from withheld manual positions in arcseconds. All tests used MFS images and a maximum span of 20 minutes between retained anchors. Each trial makes the target image available and withholds its manual parameters.

| Test | Predictions | Linear at 50 MHz | Smart-refra at 50 MHz | Improved / unchanged / worse |
|---|---:|---:|---:|---:|
| [Single label](results/external/withheld.tsv) | 141 | 250.8 | 208.0 | 46 / 95 / 0 |
| Development dates through June 2024 | 72 | 271.3 | 182.9 | 31 / 41 / 0 |
| Later dates, July 2024 and March 2025 | 69 | 227.5 | 213.3 | 15 / 54 / 0 |
| [Two consecutive labels](results/external/withheld-pairs.tsv) | 220 | 291.5 | 213.9 | 76 / 142 / 2 |
| [May 14, 2026, continuous intervals](results/external/may14.tsv) | 18 | 19.6 | 19.6 | 0 / 18 / 0 |

The single-label median also fell from 371.3″ to 319.3″ at 40 MHz and from 100.3″ to 84.2″ at 80 MHz. At 50 MHz the 90th percentile fell from 778.1″ to 411.3″. The two-label test used 110 overlapping windows. The two regressions were 10.1″ and 14.8″. Development dates informed the settings. Neighboring trials share images and anchors, so the counts are correlated. These scores quantify agreement with this observer.

**Without supplied labels**, [automatic mode](results/external/automatic.tsv) proposed [71 corrections](results/external/automatic-proposals.csv) for 241 matched frames. It used all sampled bands to identify 67 disk anchors and tracked four more frames. It abstained on 170. The original pilot’s alternating-band disk screen accepted 45 frames. On those same 45 frames the median 50 MHz discrepancy moved from 162″ to 158″. Across all 71 estimates the median was 245″. Coverage and accuracy must be reported together.

**May 14 regression check.** Ignoring outages would allow 26 trials, including a poor update at 18:38:16.2 that increased the error from 16.7″ to 79.7″. The following exposure came 190.6 s later. Dense inputs now skip brackets crossing gaps above 60 s by default. With all 29 manual anchors supplied, the [proposed table](results/external/may14-anchored.csv) preserves those values, tracks two frames, interpolates 109 and leaves six unfilled. The [quality table](results/external/may14-anchored.quality.tsv) records every decision.

## Reproduce locally

Use the project Python environment and run from the repository root. Use a new output filename each time. Supply one product per run.

```sh
python smart-refra/track.py smart-refra/data/external/hdf/2025/03/28/*mfs*I.hdf \
    --output smart-refra/results/march-candidates.csv
python smart-refra/track.py ../foxsi-event/hdf/mfs-I/*image_I.hdf \
    --anchors ../foxsi-event/manual_corr.csv --max-gap 60 \
    --output smart-refra/results/foxsi-candidates.csv
python smart-refra/manual_benchmark.py ~/Downloads/refr_corr.zip smart-refra/data/external \
    --foxsi ../foxsi-event --inventory
python smart-refra/plot_manual_benchmark.py smart-refra/data/external
```

The plot script also needs Matplotlib. The tracker writes a CSV for review and a sibling quality TSV. An unbracketed time or excessive gap has no CSV row. For dense series of at least ten frames with median cadence up to 30.5 s, the default maximum gap is 60 s. Sparse selections use the maximum bracket span unless overridden. The tracker does not modify the manual app, source tables or image headers.
