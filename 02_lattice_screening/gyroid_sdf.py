# -*- coding: utf-8 -*-
"""
Gyroid TPMS sampling and slice export.

Why this exists
---------------
Lattice heat sinks are screened before they are meshed: generate the implicit
surface, cut a coupon, mesh, run CHT, rank by a figure of merit. This script is
the first step only -- sample the field on a voxel grid and write PNG slices so
geometry can be inspected before it reaches a mesher.

Dependencies: numpy, Pillow.   Run:  python gyroid_sdf.py
"""
import numpy as np
from PIL import Image

N = 96
PERIODS = 1.0
OUT = "slices.png"


def tpms_field(kind, n=N, periods=PERIODS):
    t = np.linspace(0.0, 2.0 * np.pi * periods, n, endpoint=False)
    x, y, z = np.meshgrid(t, t, t, indexing="ij")
    if kind == "gyroid":
        phi = (np.sin(x) * np.cos(y)
               + np.sin(y) * np.cos(z)
               + np.sin(z) * np.cos(x))
    elif kind == "diamond":
        phi = (np.sin(x) * np.sin(y) * np.sin(z)
               + np.sin(x) * np.cos(y) * np.cos(z)
               + np.cos(x) * np.sin(y) * np.cos(z)
               + np.cos(x) * np.cos(y) * np.sin(z))
    else:
        raise ValueError("kind must be 'gyroid' or 'diamond'")
    return phi, x, y, z


def stats(phi, dx):
    solid = phi < 0.0
    porosity = 1.0 - solid.mean()
    gx, gy, gz = np.gradient(phi, dx)
    grad = np.sqrt(gx ** 2 + gy ** 2 + gz ** 2)
    volume = (N * dx) ** 3
    area = grad.mean() * volume          # coarea formula
    return porosity, area / volume, volume


def save_slices(phi):
    mid = N // 2
    planes = [phi[mid, :, :], phi[:, mid, :], phi[:, :, mid]]
    tiles = []
    for p in planes:
        img = (255 * (p - p.min()) / (p.max() - p.min())).astype(np.uint8)
        tiles.append(np.array(Image.fromarray(img).resize((N * 3, N * 3), Image.NEAREST)))
    Image.fromarray(np.hstack(tiles)).save(OUT)


def main():
    dx = 2.0 * np.pi * PERIODS / N
    for kind in ("gyroid", "diamond"):
        phi, *_ = tpms_field(kind)
        porosity, area_ratio, volume = stats(phi, dx)
        print(f"{kind:8s} porosity = {porosity:.3f}   "
              f"area/volume = {area_ratio:.3f} 1/unit   "
              f"solid fraction = {1 - porosity:.3f}")
    save_slices(tpms_field("gyroid")[0])
    print(f"saved    : {OUT}")


if __name__ == "__main__":
    main()
