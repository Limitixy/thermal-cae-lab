# -*- coding: utf-8 -*-
"""
2D steady heat-conduction topology optimisation (SIMP + density filter + OC).

Why this exists
---------------
The real project optimises a 3D cold plate with nTop + Fluent. This file keeps
the *logic* and drops the cost: a 2D square domain, uniform volumetric heat
source, cold left/right edges, minimise thermal compliance under a volume
constraint. 3200 Q4 elements, about thirty seconds, one PNG.

Run:  python simP_heat.py
Deps: numpy, pillow
"""
import numpy as np
from PIL import Image

NELX, NELY = 80, 40           # 3200 elements
VOL_FRAC = 0.40
PENAL = 3.0
RMIN = 2.5                    # filter radius in elements
ITER = 80

def element_matrix(h=1.0):
    """Q4 Laplace element matrix for a unit square."""
    Ke = np.array([[2/3, -1/6, -1/3, -1/6],
                   [-1/6, 2/3, -1/6, -1/3],
                   [-1/3, -1/6, 2/3, -1/6],
                   [-1/6, -1/3, -1/6, 2/3]])
    return Ke

def build_dofs(nelx, nely):
    nodx, nody = nelx + 1, nely + 1
    nod = np.arange(nodx * nody).reshape(nody, nodx)   # row = y
    edof = np.zeros((nelx * nely, 4), int)
    e = 0
    for ey in range(nely):
        for ex in range(nelx):
            n1 = nod[ey, ex]; n2 = nod[ey, ex + 1]
            n3 = nod[ey + 1, ex + 1]; n4 = nod[ey + 1, ex]
            edof[e] = [n1, n2, n3, n4]
            e += 1
    return edof, nodx * nody

def filter_matrix(nelx, nely, rmin):
    n = nelx * nely
    W = np.zeros((n, n))
    for ey in range(nely):
        for ex in range(nelx):
            i = ey * nelx + ex
            for dy in range(-int(np.ceil(rmin)) + 1, int(np.ceil(rmin))):
                for dx in range(-int(np.ceil(rmin)) + 1, int(np.ceil(rmin))):
                    jx, jy = ex + dx, ey + dy
                    if 0 <= jx < nelx and 0 <= jy < nely:
                        d = np.hypot(dx, dy)
                        if d < rmin:
                            W[i, jy * nelx + jx] = rmin - d
    W /= W.sum(axis=1, keepdims=True)
    return W

def main():
    nelx, nely = NELX, NELY
    Ke = element_matrix()
    edof, ndof = build_dofs(nelx, nely)
    W = filter_matrix(nelx, nely, RMIN)
    n = nelx * nely

    # loads: uniform source, unit per element
    F = np.zeros(ndof)
    for e in range(n):
        F[edof[e]] += 1.0 * 1.0

    # boundary: cold left and right edges
    fixed = []
    nodx = nelx + 1
    for ey in range(nely + 1):
        fixed += [ey * nodx, ey * nodx + nelx]
    free = np.setdiff1d(np.arange(ndof), fixed)

    rho = np.full(n, VOL_FRAC)
    dc_hist, c_hist = [], []
    for it in range(ITER):
        rho_f = W @ rho
        K = np.zeros((ndof, ndof))
        for e in range(n):
            K[np.ix_(edof[e], edof[e])] += rho_f[e] ** PENAL * Ke
        T = np.zeros(ndof)
        T[free] = np.linalg.solve(K[np.ix_(free, free)], F[free])
        c = float(F @ T)
        # self-adjoint sensitivity of thermal compliance
        dc = np.zeros(n)
        for e in range(n):
            te = T[edof[e]]
            dc[e] = -PENAL * rho_f[e] ** (PENAL - 1) * float(te @ Ke @ te)
        dc = W.T @ dc
        c_hist.append(c); dc_hist.append(dc.copy())

        # OC update
        l1, l2 = 1e-9, 1e9
        move = 0.2
        while (l2 - l1) / (l1 + l2) > 1e-3:
            lmid = 0.5 * (l1 + l2)
            rho_new = np.clip(rho * np.sqrt(np.maximum(-dc, 1e-12) / lmid), 0, 1)
            rho_new = np.clip(rho_new, rho - move, rho + move)
            rho_new = np.clip(rho_new, 1e-3, 1.0)
            if rho_new.mean() > VOL_FRAC:
                l1 = lmid
            else:
                l2 = lmid
        rho = rho_new

    print(f"elements      : {n}")
    print(f"compliance    : {c_hist[0]:.4e} -> {c_hist[-1]:.4e}  ({(1-c_hist[-1]/c_hist[0])*100:.1f}% lower)")
    print(f"volume frac   : {rho.mean():.3f}")

    img = (255 * (1 - rho.reshape(nely, nelx))).astype(np.uint8)
    Image.fromarray(img).resize((nelx * 8, nely * 8), Image.NEAREST).save("topopt_result.png")
    print("saved         : topopt_result.png")

if __name__ == "__main__":
    main()
