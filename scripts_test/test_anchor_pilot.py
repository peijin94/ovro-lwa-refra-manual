"""Physical sign, identifiability, and withheld-data checks for the research pilot."""
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "smart-refra"))
import anchor_pilot as pilot


def disks(n=5):
    hz = np.arange(36, 85, 4) * 1e6
    sec = np.arange(n) * 30
    scale = np.array([-80., 80.])
    changes = np.column_stack([sec * 3., -sec * 2.])
    origins = -scale * 64 + np.column_stack([sec * .3, sec * .6])
    a = changes + [220., -160.]
    b = np.array([-110., 85.])
    y, x = np.mgrid[:128, :128]
    images = []
    for i in range(n):
        offset = a[i] * (pilot.F0 / hz[:, None])**2 + b - origins[i]
        dx = x * scale[0] - offset[:, 0, None, None]
        dy = y * scale[1] - offset[:, 1, None, None]
        images.append(7e5 / (1 + np.exp((np.hypot(dx, dy) - 1500) / 100)))
    return dict(images=np.stack(images), origin=origins, scale=np.tile(scale, (n, 1)),
                times=(np.datetime64("2026-07-01T18:00:00") + sec).astype(str),
                hz=np.tile(hz, (n, 1))), changes


def test_signed_motion_and_absolute_disk_fit():
    data, expected = disks()
    result = list(pilot.diagnostics(data))
    assert sum(r['status'] == 'candidate' for r in result) == 1
    predicted = np.array([[r['relative_x50'], r['relative_y50']] for r in result])
    np.testing.assert_allclose(predicted - predicted[0], expected, atol=5)
    for row, change in zip(result, expected):
        np.testing.assert_allclose([row['trial_ax'], row['trial_ay']], change + [220, -160], atol=50)
        np.testing.assert_allclose([row['trial_bx'], row['trial_by']], [-110, 85], atol=50)


def test_blank_epoch_and_gap():
    data, expected = disks(6)
    data['images'][2] = np.nan
    data['times'][-1] = '2026-07-01T18:07:00'
    rows = list(pilot.diagnostics(data))
    assert rows[2]['status'] == 'interpolated' and rows[2]['links'] == 0
    assert rows[2]['relative_x50'] - rows[0]['relative_x50'] == pytest.approx(expected[2, 0], abs=5)
    assert rows[5]['status'] == 'unlinked' and np.isnan(rows[5]['trial_ax'])


def test_unobservable_disk_keeps_relative_motion_only():
    data, _ = disks(3)
    data['images'] *= 10
    rows = list(pilot.diagnostics(data))
    assert all(r['status'] == 'relative' and np.isnan(r['trial_ax']) for r in rows)


def test_omitting_epoch_drops_every_incident_link():
    edges = [pilot.Link(0, 1, [999., 999.], 2.), pilot.Link(1, 2, [555., 555.], 2.),
             pilot.Link(0, 2, [20., -10.], 2.)]
    d, labels = pilot.solve(3, edges, omit=1)
    assert labels[0] == labels[2] != labels[1]
    np.testing.assert_allclose(d[2] - d[0], [20., -10.])


def test_incompatible_frames():
    data, _ = disks(2)
    data['hz'][1, 0] += 1e6
    with pytest.raises(ValueError, match="channel grids"):
        list(pilot.segments(data))
    data['times'][1] = data['times'][0]
    with pytest.raises(ValueError, match="increasing"):
        list(pilot.segments(data))
