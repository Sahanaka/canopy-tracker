"""Offline tests for the M1.7 run module: stage resume and variant building on tiny inputs."""

from __future__ import annotations

import numpy as np

from highland import patches_run as R


def test_stage_resumes_and_reruns_on_new_params_or_missing_file(tmp_path):
    year = np.zeros((6, 6), np.uint16)
    year[1:3, 1:3] = 2010
    year[5, 5] = 2012
    np.save(tmp_path / "year.npy", year)
    calls = []

    def fn():
        labels, pid, sizes = R.build({}, np.load(tmp_path / "year.npy"), {}, 4)
        (tmp_path / "pid.txt").write_text(str(int(pid.max())))
        calls.append(1)
        return R.summarise(sizes, labels, year, 4)

    r1 = R.stage(tmp_path, "tiny", {"min_cells": 4}, fn, ("pid.txt",), False)
    r2 = R.stage(tmp_path, "tiny", {"min_cells": 4}, fn, ("pid.txt",), False)
    assert r1 == r2 and len(calls) == 1
    assert r1["n_patches"] == 1 and r1["n_cells"] == 4 and r1["area_ha"] == 0.36
    R.stage(tmp_path, "tiny", {"min_cells": 1}, fn, ("pid.txt",), False)
    assert len(calls) == 2
    (tmp_path / "pid.txt").unlink()
    R.stage(tmp_path, "tiny", {"min_cells": 1}, fn, ("pid.txt",), False)
    assert len(calls) == 3


def test_null_pairs_skip_boundary_and_early_years():
    years = [R.dr.YEARS[p + 1] for p in R.null_pairs(2005)]
    assert len(years) == 18 and min(years) == 2005
    assert not set(years) & {2012, 2013, 2014, 2022}
