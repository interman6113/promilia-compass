"""Build distribution-based Star patrols offline with python plan_patrol.py.

Use metres on the calibrated map. A closed loop can be joined at any point,
in either direction. Each spawn needs a visit within a disk, not at its centre.
"""
from __future__ import annotations

import json
import cv2
import numpy as np

from atlas import REGIONS
from kibo_patrol import (PLAN_FILE, PLAN_RADIUS, fingerprint, locations,
                         project, squared, validate)
import pathsolve


def length(path):
    return float(np.sqrt(squared(np.diff(path, axis=0))).sum())


def initial_loop(points, first, spacing):
    """Farthest-first representatives, then multistart nearest-neighbour and 2-opt."""
    chosen = [first]
    d2 = squared(points - points[first])
    while d2.max() > spacing**2:
        farthest = int(d2.argmax())
        chosen.append(farthest)
        d2 = np.minimum(d2, squared(points - points[farthest]))
    sites = points[chosen]
    if len(sites) < 3:
        return None
    costs = pathsolve.distances(sites[1:], sites[0])
    # Make the solver's free terminal a duplicate of the origin to close the loop.
    costs[:, -1] = costs[:, 0]
    costs[-1, :] = costs[0, :]
    order = pathsolve.quick_path(costs)
    return np.vstack((sites[0], sites[1:][list(order)], sites[0]))


def clip_unit(v):
    return v / np.sqrt(np.maximum(1., squared(v)))[:, None]


def relax(disks, start, radius, iterations):
    """Primal-dual minimisation of cyclic length for one fixed order of disks.

    Project the primal variables onto their search disks, and the dual edge
    variables onto the unit ball. The cyclic difference has norm <= 2.
    """
    dual = np.zeros_like(disks)
    x = disks + radius*clip_unit((start - disks)/radius)
    tau = radius * .53
    sigma = .246 / tau
    extrapolated = x
    for _ in range(iterations):
        delta = extrapolated - np.roll(extrapolated, 1, axis=0)
        dual = clip_unit(dual + sigma*delta)
        gradient = dual - np.roll(dual, -1, axis=0)
        new = disks + radius*clip_unit((x - tau*gradient - disks)/radius)
        extrapolated = 2*new - x
        x = new
    return x


def shorten(points, path, repeats, iterations, radius, tolerance):
    for _ in range(repeats):
        _, order, feet = project(points, path)
        idx = np.argsort(order, kind="stable")
        route = relax(points[idx], feet[idx], radius, iterations)
        path = cv2.approxPolyDP(route.astype(np.float32), tolerance, True)
        path = path.reshape(-1, 2).astype(float)
        if len(path) < 3:
            return None
        path = np.vstack((path, path[0]))
    return path


def shortcuts(points, path, fine=False):
    """Try cutting detours. Reassign every displaced disk before scoring.

    Start with the best saving per pass to avoid committing early to one side
    of a parallel leg. Then polish in place using smaller simplification error.
    """
    cuts = (1, 3, 5, 9) if fine else (2, 4, 7)
    radius = PLAN_RADIUS - (.6 if fine else 1.5)
    tolerance = .55 if fine else 1.35
    best = length(path)
    for _ in range(10 if fine else 30):
        initial = best
        base = path[:-1]
        for i in range(len(base)):
            shifted = np.roll(path[:-1] if fine else base, -i, axis=0)
            for count in cuts:
                if len(shifted) < count + 3:
                    continue
                trial = np.vstack((shifted[count:], shifted[count]))
                trial = shorten(points, trial, 2, 110, radius, tolerance)
                if trial is None or length(trial) >= best - .5:
                    continue
                trial = shorten(points, trial, 4, 220, radius, tolerance)
                if trial is not None and length(trial) < best - .5:
                    path = trial
                    best = length(path)
        if best == initial:
            break
    return path


def build_zone(points, units):
    """Select the shortest verified candidate, including after rounding for disk."""
    xy = points / units
    if len(xy) < 3 or not np.isfinite(xy).all():
        raise ValueError("缺少奇波位置，保留原路線")
    pool = []
    for seed in range(16):
        first = (np.random.default_rng(seed).integers(len(xy)) if seed else
                 int(squared(xy - xy.mean(axis=0)).argmax()))
        for factor in (1.1, 1.3, 1.4, 1.5, 1.65, 1.8, 1.9, 2., 2.15, 2.3, 2.5, 2.6):
            radius = PLAN_RADIUS - 3
            initial = initial_loop(xy, first, radius*factor)
            if initial is None:
                continue
            path = shorten(xy, initial, 4, 105, radius, .026*radius)
            if path is not None:
                pool.append((length(path), path))
    candidates = []

    def consider(path):
        if path is None:
            return
        nodes = (path * units).round(3)
        record = dict(nodes=nodes.tolist(), key=fingerprint(points, nodes, units))
        try:
            validate(record, points, units)
        except ValueError:
            return
        candidates.append((length(nodes)/units, record))

    for _, path in sorted(pool, key=lambda x: x[0])[:16]:
        consider(path)
        consider(shorten(xy, path, 5, 240, PLAN_RADIUS - 1.5, 1.35))
    if not candidates:
        raise ValueError("找不到能涵蓋所有奇波位置的路線，保留原路線")
    best = min(candidates, key=lambda x: x[0])[1]
    path = np.array(best["nodes"])/units
    for fine in (False, True):
        path = shortcuts(xy, path, fine=fine)
        path = shorten(xy, path, 5, 300, PLAN_RADIUS - .6, .55)
        if path is None:
            break
        consider(path)
    return min(candidates, key=lambda x: x[0])[1]


def build(index, dest=PLAN_FILE):
    zones = {}
    for zone, region in REGIONS.items():
        points = locations(index, zone)
        record = build_zone(points, region.units)
        plan = validate(record, points, region.units)
        worst = np.sqrt(project(points, plan.nodes)[0].max()) / region.units
        print(f"{region.name}　{len(points)} 處　{length(plan.nodes)/region.units:.0f} m"
              f"　最遠 {worst:.1f} m", flush=True)
        zones[zone] = record
    temp = dest.with_suffix(".tmp")
    temp.write_text(json.dumps(dict(format=1, zones=zones), separators=(",", ":")) + "\n", "utf8")
    temp.replace(dest)


if __name__ == "__main__":
    from layers import catalog
    build(catalog())
