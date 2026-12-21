"""Sequencing submodule: dag."""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import re
import sys
import threading
import time
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal, Optional

import numpy as np
import trimesh

from ..models import (
    AssemblyNode,
    AssemblyStep,
    JointSpec,
    MountingTree,
    MountingTreeNode,
    ProjectSettings,
    PrecedenceDAG,
    PrecedenceEdge,
    SequenceConstraint,
    StepPart,
    UpAxisChoice,
    atomic_write_text,
)
from ..step_parser import PARSER_VERSION
from ..u3d_writer import decimate_mesh_to
from ..sequence_scorer import score_candidate

from .core import CANDIDATE_DIRS, DIRECTIONS_HASH, PROXY_MAX_TRIS, SEQUENCER_VERSION, TIER_BASE, _AssemblyGeomSummary, _BLOCKING_GRAPH_CACHE, _EXPOSURE_CACHE_LOCK, _collect_leaves, _compute_unit_exposures, _find_blocking_obstacles_for_dir, _horizontal_overlap, _settings_fingerprint


def _build_support_dag(
    geom: _AssemblyGeomSummary,
    adj: dict[int, list[int]],
    tiers: list[int],
    anchor_idx: int,
    contact_tol_mm: float,
    out_heuristic_holders: Optional[list[set[int]]] = None,
) -> tuple[list[set[int]], list[set[int]]]:
    """
    Build acyclic physical support graph:
      `holders[v]` = set of units `u` that hold `v` (so `u` must be installed before `v`).
      `holds[u]`   = set of units `v` held by `u`.
    """
    n = len(geom.units)
    holders: list[set[int]] = [set() for _ in range(n)]
    holds: list[set[int]] = [set() for _ in range(n)]

    # Compute shortest hop distance from base anchor(s) across the contact graph
    base_hops = [n + 1] * n
    q: deque[int] = deque()
    for i in range(n):
        if i == anchor_idx or tiers[i] == TIER_BASE:
            base_hops[i] = 0
            q.append(i)
    while q:
        cur = q.popleft()
        for nb in adj.get(cur, []):
            if base_hops[nb] > base_hops[cur] + 1:
                base_hops[nb] = base_hops[cur] + 1
                q.append(nb)

    # Strict acyclic topological rank ensures zero support cycles:
    # smaller/narrower fasteners never outrank larger structural hosts they pierce into.
    def _rank_key(i: int):
        g = geom.units[i]
        return (
            0 if i == anchor_idx else 1,
            tiers[i],
            base_hops[i],
            round(g.u_min / max(1e-3, contact_tol_mm), 2),
            -g.footprint,
            -g.volume,
            i,
        )

    ranks = [_rank_key(i) for i in range(n)]
    half_tol = 0.5 * contact_tol_mm

    for i in range(n):
        for j in adj.get(i, []):
            if j <= i:
                continue
            # Strictly respect tier hierarchy: higher tiers never support lower tiers; anchor is root
            u, v = (i, j) if ranks[i] < ranks[j] else (j, i)
            if v == anchor_idx or tiers[u] > tiers[v]:
                continue

            gu, gv = geom.units[u], geom.units[v]
            h_ov = _horizontal_overlap(gu, gv)
            sits_underneath = gu.u_max <= gv.u_min + contact_tol_mm
            larger_bearing_below = (
                gu.u_min < gv.u_min - half_tol
                and gu.u_mid < gv.u_mid
                and h_ov > 0.0
                and (sits_underneath or (gu.footprint >= gv.footprint and gu.volume >= gv.volume))
            )
            # Hard edges keep ONLY true physical gravity bearing support; tier/attachment heuristics stay soft.
            if larger_bearing_below:
                holders[v].add(u)
                holds[u].add(v)

    # Gravity-support fallback for non-grounded units with small CAD modeling gaps > contact_tol_mm
    gap_limit = max(contact_tol_mm * 3.0, 0.05 * geom.model_height)
    for v in range(n):
        gv = geom.units[v]
        if v == anchor_idx or gv.is_grounded or holders[v]:
            continue
        best_u = None
        best_gap = gap_limit
        for u in range(n):
            if u == v or ranks[u] >= ranks[v]:
                continue
            gu = geom.units[u]
            gap = gv.u_min - gu.u_max
            if -contact_tol_mm <= gap <= best_gap and _horizontal_overlap(gu, gv) > 0.0:
                best_gap = gap
                best_u = u
        if best_u is not None:
            holders[v].add(best_u)
            holds[best_u].add(v)
            if out_heuristic_holders is not None:
                out_heuristic_holders[v].add(best_u)

    return holders, holds


def build_precedence_dag(
    units: list[AssemblyNode],
    holders: list[set[int]],
    holds: list[set[int]],
    fastener_hosts: Optional[dict] = None,
    fastener_indexes: Optional[set] = None,
    sequence_constraints: Optional[list[SequenceConstraint]] = None,
    joints: Optional[list[JointSpec]] = None,
) -> dict:
    """Build a deterministic, cycle-preserving precedence DAG for effective units."""
    fastener_hosts = fastener_hosts or {}
    fastener_indexes = fastener_indexes or set()
    nodes = [u.id for u in units]
    node_set = set(nodes)
    id_to_index = {unit_id: idx for idx, unit_id in enumerate(nodes)}
    part_or_id_to_ids: dict[str, list[str]] = {}
    for u in units:
        part_or_id_to_ids.setdefault(u.id, []).append(u.id)
        if u.instance_path:
            part_or_id_to_ids.setdefault(u.instance_path, []).append(u.id)
        if u.part_no:
            lst = part_or_id_to_ids.setdefault(u.part_no, [])
            if u.id not in lst:
                lst.append(u.id)

    def _resolve_ref_ids(raw: object) -> list[str]:
        ref = str(raw or "").strip()
        if not ref:
            return []
        return part_or_id_to_ids.get(ref) or [ref]
    edges: list[dict] = []
    seen: set[tuple[str, str, str]] = set()

    def add(before: str, after: str, reason: str, confirmed: bool = False, edge_kind: str = "cross_edge") -> None:
        if before not in node_set or after not in node_set or before == after:
            return
        key = (before, after, reason)
        if key not in seen:
            seen.add(key)
            edges.append({
                "before_unit_id": before,
                "after_unit_id": after,
                "reason": reason,
                "confirmed": confirmed,
                "edge_kind": edge_kind,
            })

    # Support direction: holder (before) -> held child (after)
    for child_idx, parent_indices in enumerate(holders or []):
        if child_idx >= len(units):
            continue
        for parent_idx in parent_indices:
            if isinstance(parent_idx, str):
                add(parent_idx, units[child_idx].id, "support", True, "tree")
            elif 0 <= parent_idx < len(units):
                add(units[parent_idx].id, units[child_idx].id, "support", True, "tree")
    for before_idx, held in enumerate(holds or []):
        if before_idx >= len(units):
            continue
        for after_idx in held:
            if isinstance(after_idx, str):
                add(units[before_idx].id, after_idx, "support", True, "tree")
            elif 0 <= after_idx < len(units):
                add(units[before_idx].id, units[after_idx].id, "support", True, "tree")

    for fastener_idx in fastener_indexes:
        for host_idx in fastener_hosts.get(fastener_idx, set()):
            if isinstance(fastener_idx, str) or isinstance(host_idx, str):
                fastener_id = str(fastener_idx)
                host_id = str(host_idx)
                add(host_id, fastener_id, "fastener", False, "cross_edge")
                continue
            if 0 <= host_idx < len(units) and 0 <= fastener_idx < len(units):
                add(units[host_idx].id, units[fastener_idx].id, "fastener", False, "cross_edge")

    for joint in joints or []:
        host_idx = id_to_index.get(joint.host_unit_id)
        fastener_ids = list(joint.fastener_unit_ids or [])
        if joint.fastener_unit_id:
            fastener_ids.append(joint.fastener_unit_id)
        for fastener_id in dict.fromkeys(fastener_ids):
            if host_idx is not None and fastener_id in node_set:
                add(nodes[host_idx], fastener_id, "fastener", bool(joint.confirmed), "cross_edge")

    for constraint in sequence_constraints or []:
        kind = getattr(constraint, "kind", None)
        if kind == "before":
            before_ids = _resolve_ref_ids(getattr(constraint, "a_part_or_unit", None))
            after_ids = _resolve_ref_ids(getattr(constraint, "b_part_or_unit", None))
            for before_id in before_ids:
                for after_id in after_ids:
                    if before_id and after_id and before_id != after_id:
                        add(before_id, after_id, "user", True, "cross_edge")
        elif kind == "last":
            last_ids: set[str] = set()
            for ref in (getattr(constraint, "unit_or_part_nos", None) or []):
                for lid in _resolve_ref_ids(ref):
                    if lid in node_set:
                        last_ids.add(lid)
            for before_id in nodes:
                if before_id not in last_ids:
                    for after_id in last_ids:
                        add(before_id, after_id, "user", True, "cross_edge")

    # Detect cycles without silently dropping support edges — iterative DFS to avoid RecursionError
    adjacency: dict[str, list[str]] = {node: [] for node in nodes}
    for edge in edges:
        adjacency[edge["before_unit_id"]].append(edge["after_unit_id"])
    state: dict[str, int] = {node: 0 for node in nodes}  # 0=unvisited, 1=visiting, 2=done
    cycle_edges: list[tuple[str, str]] = []

    # Explicit stack: (node, next_child_index)
    for start_node in nodes:
        if state[start_node] != 0:
            continue
        stack: list[tuple[str, int]] = [(start_node, 0)]
        while stack:
            node, child_idx = stack[-1]
            if state[node] == 0:
                state[node] = 1  # visiting
            children = adjacency.get(node, [])
            if child_idx < len(children):
                nxt = children[child_idx]
                stack[-1] = (node, child_idx + 1)
                if state[nxt] == 0:
                    stack.append((nxt, 0))
                elif state[nxt] == 1:
                    cycle_edges.append((node, nxt))
            else:
                state[node] = 2  # done
                stack.pop()

    return {
        "nodes": nodes,
        "edges": sorted(edges, key=lambda e: (e["before_unit_id"], e["after_unit_id"], e["reason"])),
        "acyclic": len(cycle_edges) == 0,
        "cycle_edges": cycle_edges,
    }


_TRAP_GRAPH_CACHE: "OrderedDict[tuple, tuple]" = OrderedDict()


def _build_trap_graph(
    units: list[AssemblyNode],
    ctx,
    tiers: list[int],
    tolerance_mm: float,
    time_budget_s: float = 3.5,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> tuple[dict[int, set[int]], dict[int, set[int]], dict[int, int]]:
    """
    Build bbox-pruned directed trap graph: A -> B when placing A blocks B on open cardinal paths.
    Excludes TIER_BASE parts from closing-part candidacy so floor frames don't masquerade as closures.
    Returns `(traps, trapped_by, closing_part_by_tier)`.
    """
    mesh_cache, intersector_cache, boxes, _c, geom, _adj, _eb, _en, pts_list, unit_leaf_records, _pax = ctx
    n = len(units)
    traps: dict[int, set[int]] = {i: set() for i in range(n)}
    trapped_by: dict[int, set[int]] = {i: set() for i in range(n)}
    if n <= 1:
        return traps, trapped_by, {}

    geom_sig = getattr(geom, "geom_digest", "") or (
        round(float(getattr(geom, "model_diag", 0.0)), 4),
        tuple(round(float(x), 3) for x in getattr(geom, "model_center", (0.0, 0.0, 0.0))),
    )
    trap_key = (geom_sig, round(float(tolerance_mm), 4), tuple(tiers), tuple(u.id for u in units))
    with _EXPOSURE_CACHE_LOCK:
        cached_tg = _TRAP_GRAPH_CACHE.get(trap_key)
        if cached_tg is not None:
            _TRAP_GRAPH_CACHE.move_to_end(trap_key)
            c_traps, c_trapped, c_closing = cached_tg
            return (
                {k: set(v) for k, v in c_traps.items()},
                {k: set(v) for k, v in c_trapped.items()},
                dict(c_closing),
            )

    t0 = time.time()
    axes_6 = [
        geom.up_vec,
        geom.h1,
        -geom.h1,
        geom.h2,
        -geom.h2,
        -geom.up_vec,
    ]
    pad = max(5.0, tolerance_mm * 2.5)
    b_mins = np.array([b[0] for b in boxes], dtype=np.float64)
    b_maxs = np.array([b[1] for b in boxes], dtype=np.float64)
    completed_all = True
    for b_idx in range(n):
        if cancel_check and cancel_check():
            raise RuntimeError("Cancelled by user.")
        if time.time() - t0 > time_budget_s:
            completed_all = False
            break
        b0, b1 = b_mins[b_idx], b_maxs[b_idx]
        ov_x = (b_maxs[:, 0] >= b0[0] - pad) & (b_mins[:, 0] <= b1[0] + pad)
        ov_y = (b_maxs[:, 1] >= b0[1] - pad) & (b_mins[:, 1] <= b1[1] + pad)
        ov_z = (b_maxs[:, 2] >= b0[2] - pad) & (b_mins[:, 2] <= b1[2] + pad)
        ov_mask = (ov_x & ov_y) | (ov_x & ov_z) | (ov_y & ov_z)
        ov_mask[b_idx] = False
        cand_obs = set(int(x) for x in np.where(ov_mask)[0])
        for d in axes_6:
            blks = _find_blocking_obstacles_for_dir(
                b_idx, d, cand_obs, pts_list, unit_leaf_records, boxes,
                geom.model_diag, tolerance_mm, mesh_cache, intersector_cache, stop_after=6,
            )
            for a_idx in blks:
                # Only count traps where A is non-base or traps an inner/deck/same-phase sibling
                if tiers[a_idx] == TIER_BASE:
                    continue
                traps[a_idx].add(b_idx)
                trapped_by[b_idx].add(a_idx)

    closing_by_tier: dict[int, int] = {}
    by_tier: dict[int, list[int]] = {}
    for i, t in enumerate(tiers):
        if t != TIER_BASE:
            by_tier.setdefault(t, []).append(i)
    for t, cands in by_tier.items():
        best = max(cands, key=lambda i: (len(traps[i]), geom.units[i].volume, -i))
        if len(traps[best]) >= 2:
            closing_by_tier[t] = best

    if completed_all:
        with _EXPOSURE_CACHE_LOCK:
            _TRAP_GRAPH_CACHE[trap_key] = (
                {k: set(v) for k, v in traps.items()},
                {k: set(v) for k, v in trapped_by.items()},
                dict(closing_by_tier),
            )
            while len(_TRAP_GRAPH_CACHE) > 16:
                _TRAP_GRAPH_CACHE.popitem(last=False)

    return traps, trapped_by, closing_by_tier


def _build_blocking_graph(
    units,
    ctx,
    holders,
    tolerance_mm: float,
    max_units: int = 160,
    cancel_check: Optional[Callable[[], bool]] = None,
    time_budget_s: Optional[float] = None,
) -> dict:
    """26-direction blocking graph over top-level units (report-only; no solver effect).

    Reuses CANDIDATE_DIRS (the same 26 directions the solver tests) via
    _find_blocking_obstacles_for_dir against the full assembly. For each unit b we
    record, per direction, which other units block b's straight-line approach.

    Forced precedence (disjunctive minimum-blocker rule): for each b, take the
    direction(s) with the fewest distinct blockers. If that minimum is 1-2 parts
    and none of them is a gravity holder of b, emit soft edges "b before blocker".
    This captures the closing-upright case (different parts block different axes)
    that a strict all-directions intersection rule would miss.

    Deadlock SCCs are computed (iterative Tarjan) ONLY over these necessary
    forced edges: a cycle among necessary edges cannot be ordered by straight
    moves. Scope guard: above `max_units` the build is skipped and flagged
    incomplete rather than silently truncated.
    """
    n = len(units)
    if n < 2 or n > max_units:
        return {"complete": False, "reason": f"skipped (n={n}, max={max_units})",
                "forced_precedence": [], "deadlock_sccs": [], "blocking": {},
                "onion_layers": [], "unit_layer": {}, "non_separable_groups": []}
    try:
        (mesh_cache, intersector_cache, boxes, _centers, geom, _adj, _enclosed_by,
         _encloses, pts_list, unit_leaf_records, _principal_axes) = ctx
    except Exception:
        return {"complete": False, "reason": "unsupported solver context",
                "forced_precedence": [], "deadlock_sccs": [], "blocking": {},
                "onion_layers": [], "unit_layer": {}, "non_separable_groups": []}

    holders_sig = tuple(tuple(sorted(h or ())) for h in holders) if holders is not None else ()
    geom_sig = getattr(geom, "geom_digest", "") or (
        round(float(getattr(geom, "model_diag", 0.0)), 4),
        tuple(round(float(x), 3) for x in getattr(geom, "model_center", (0.0, 0.0, 0.0))),
    )
    bg_key = (
        SEQUENCER_VERSION,
        PROXY_MAX_TRIS,
        DIRECTIONS_HASH,
        geom_sig,
        round(float(tolerance_mm), 4),
        tuple(u.id for u in units),
        holders_sig,
        max_units,
    )
    with _EXPOSURE_CACHE_LOCK:
        cached_bg = _BLOCKING_GRAPH_CACHE.get(bg_key)
        if cached_bg is not None:
            _BLOCKING_GRAPH_CACHE.move_to_end(bg_key)
            return cached_bg

    dir_labels = ["+X", "-X", "+Y", "-Y", "+Z", "-Z"] + [f"d{i}" for i in range(6, len(CANDIDATE_DIRS))]
    blocking: dict[str, dict[str, list[str]]] = {lab: {} for lab in dir_labels}
    forced: list[list] = []
    forced_adj: dict[int, set[int]] = {i: set() for i in range(n)}
    all_idx = set(range(n))
    dir_vecs = [np.asarray(d, dtype=np.float64) for d in CANDIDATE_DIRS]
    bg_t0 = time.time()

    def _scan_unit(bi: int) -> tuple[int, list[list[str]], int, set[int]]:
        per_dir: list[list[str]] = []
        best_count: Optional[int] = None
        best_blockers: set[int] = set()
        for d_vec in dir_vecs:
            if cancel_check and cancel_check():
                raise RuntimeError("Cancelled by user.")
            if time_budget_s is not None and (time.time() - bg_t0) > time_budget_s:
                raise TimeoutError("blocking_graph_budget_exceeded")
            blockers = _find_blocking_obstacles_for_dir(
                bi, d_vec, all_idx, pts_list,
                unit_leaf_records, boxes, geom.model_diag, tolerance_mm,
                mesh_cache, intersector_cache, stop_after=6,
            )
            bset = {int(x) for x in blockers}
            per_dir.append(sorted(units[j].id for j in bset))
            if best_count is None or len(bset) < best_count:
                best_count = len(bset)
                best_blockers = bset
        return bi, per_dir, (best_count if best_count is not None else 0), best_blockers

    try:
        if n >= 8:
            workers = min(6, max(2, os.cpu_count() or 4))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                scan_rows = list(pool.map(_scan_unit, range(n)))
        else:
            scan_rows = [_scan_unit(bi) for bi in range(n)]
    except TimeoutError:
        return {"complete": False, "reason": "time_budget_exceeded",
                "forced_precedence": [], "deadlock_sccs": [], "blocking": {},
                "onion_layers": [], "unit_layer": {}, "non_separable_groups": []}
    except Exception as exc:
        if cancel_check and cancel_check():
            raise
        return {"complete": False, "reason": f"worker_error: {exc}",
                "forced_precedence": [], "deadlock_sccs": [], "blocking": {},
                "onion_layers": [], "unit_layer": {}, "non_separable_groups": []}

    unit_exposures: list[float] = [0.0] * n
    inv_dirs = 1.0 / float(max(1, len(dir_labels)))
    for bi, per_dir, best_count, best_blockers in scan_rows:
        b = units[bi]
        holders_b = set(holders[bi] or set()) if holders is not None and bi < len(holders) else set()
        open_cnt = 0
        for di, blk_list in enumerate(per_dir):
            blocking[dir_labels[di]][b.id] = blk_list
            if not blk_list:
                open_cnt += 1
        unit_exposures[bi] = open_cnt * inv_dirs
        # Minimum-blocker forced edges (1-2 blockers, none a gravity holder of b).
        if best_count in (1, 2) and not (best_blockers & holders_b):
            for aj in sorted(best_blockers):
                if aj == bi:
                    continue
                forced.append([b.id, units[aj].id, "min_blocker"])
                forced_adj[bi].add(aj)

    # Iterative Tarjan SCC over necessary forced edges only.
    index_counter = [0]
    indices_t: dict[int, int] = {}
    lowlink: dict[int, int] = {}
    onstack: set[int] = set()
    stack: list[int] = []
    sccs: list[list[int]] = []

    def _strongconnect(root: int) -> None:
        work = [(root, iter(sorted(forced_adj.get(root, ()))))]
        indices_t[root] = lowlink[root] = index_counter[0]
        index_counter[0] += 1
        stack.append(root)
        onstack.add(root)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in indices_t:
                    indices_t[w] = lowlink[w] = index_counter[0]
                    index_counter[0] += 1
                    stack.append(w)
                    onstack.add(w)
                    work.append((w, iter(sorted(forced_adj.get(w, ())))))
                    advanced = True
                    break
                elif w in onstack:
                    lowlink[v] = min(lowlink[v], indices_t[w])
            if advanced:
                continue
            work.pop()
            if work:
                p = work[-1][0]
                lowlink[p] = min(lowlink[p], lowlink[v])
            if lowlink[v] == indices_t[v]:
                comp: list[int] = []
                while True:
                    w = stack.pop()
                    onstack.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) >= 2:
                    sccs.append(sorted(comp))

    for start in range(n):
        if start not in indices_t:
            _strongconnect(start)

    deadlock_sccs = [sorted(units[i].id for i in comp) for comp in sorted(sccs, key=lambda c: units[c[0]].id if c else "")]

    # NDBG Onion-Peeling Layers (STAAT / Archimedes / US6725184):
    # Iteratively peel units that have at least one straight-line collision-free
    # direction against the remaining assembly. Stalled remainder = non-separable core.
    remaining_ids: set[str] = {u.id for u in units}
    onion_layers: list[list[str]] = []
    unit_layer: dict[str, int] = {}
    layer_idx = 0
    while remaining_ids:
        peeled = [
            uid for uid in sorted(remaining_ids)
            if any(len(set(blocking[dl].get(uid, ())) & remaining_ids) == 0 for dl in dir_labels)
        ]
        if not peeled:
            break
        onion_layers.append(peeled)
        for uid in peeled:
            unit_layer[uid] = layer_idx
        remaining_ids -= set(peeled)
        layer_idx += 1

    non_separable_groups: list[list[str]] = []
    if remaining_ids:
        # Partition stalled core into connected blocking components and merge into deadlock_sccs
        undir: dict[str, set[str]] = {uid: set() for uid in remaining_ids}
        for uid in remaining_ids:
            unit_layer[uid] = layer_idx
            for dl in dir_labels:
                for blk_id in blocking[dl].get(uid, ()):
                    if blk_id in remaining_ids and blk_id != uid:
                        undir[uid].add(blk_id)
                        undir[blk_id].add(uid)
        seen_core: set[str] = set()
        for uid in sorted(remaining_ids):
            if uid in seen_core:
                continue
            comp_ids: list[str] = []
            q_core = [uid]
            seen_core.add(uid)
            while q_core:
                cur_id = q_core.pop()
                comp_ids.append(cur_id)
                for nb_id in sorted(undir.get(cur_id, ())):
                    if nb_id not in seen_core:
                        seen_core.add(nb_id)
                        q_core.append(nb_id)
            comp_ids.sort()
            non_separable_groups.append(comp_ids)
            if len(comp_ids) >= 2 and comp_ids not in deadlock_sccs:
                deadlock_sccs.append(comp_ids)

    bg_out = {
        "complete": True,
        "reason": "",
        "forced_precedence": forced,
        "deadlock_sccs": deadlock_sccs,
        "blocking": blocking,
        "onion_layers": onion_layers,
        "unit_layer": unit_layer,
        "non_separable_groups": non_separable_groups,
        "unit_exposures": unit_exposures,
    }
    with _EXPOSURE_CACHE_LOCK:
        _BLOCKING_GRAPH_CACHE[bg_key] = bg_out
        if len(_BLOCKING_GRAPH_CACHE) > 16:
            _BLOCKING_GRAPH_CACHE.popitem(last=False)
    return bg_out


def _load_or_build_model_analysis(units, ctx, holders, cache_dir: Path, file_hash: str,
                                  tolerance_mm: float = 2.0, up_axis: str = "+Y",
                                  granularity: str = "units", suppressed_ids=None,
                                  category_profile: str = "generic",
                                  fastener_order: str = "after_host",
                                  confirmed_joint_ids=None,
                                  force_refresh: bool = False) -> dict:
    """Test-only loader for cache/<hash>/model_analysis.json (never used by production).

    On fingerprint match the JSON is returned as-is (no ray-casting); otherwise the
    blocking graph + exposures are rebuilt and persisted via atomic_write_text.
    """
    fingerprint = _settings_fingerprint(units, tolerance_mm, up_axis, granularity,
                                         suppressed_ids, category_profile, fastener_order,
                                         confirmed_joint_ids)
    target = Path(cache_dir) / file_hash / "model_analysis.json"
    if not force_refresh and target.exists():
        try:
            cached = json.loads(target.read_text(encoding="utf-8"))
            if cached.get("cache_key") == fingerprint:
                return cached
        except Exception:
            pass
    bg = _build_blocking_graph(units, ctx, holders, tolerance_mm)
    exposures = _compute_unit_exposures(units, ctx, tolerance_mm)
    payload = {
        "cache_key": fingerprint,
        "complete": bool(bg.get("complete")),
        "forced_precedence": bg.get("forced_precedence") or [],
        "deadlock_sccs": bg.get("deadlock_sccs") or [],
        "blocking_6dir": bg.get("blocking") or {},
        "exposures": {units[i].id: round(float(exposures[i]), 4) for i in range(len(units))},
    }
    try:
        atomic_write_text(target, json.dumps(payload))
    except Exception:
        pass
    return payload


def _load_or_build_routes_benchmark(cache_dir: Path, file_hash: str, strategy_id: str,
                                    fingerprint: dict, builder: Callable[[], dict],
                                    force_refresh: bool = False) -> dict:
    """Test-only per-strategy route cache: one file per strategy (atomic writes).

    Concurrent runs therefore cannot lose another strategy's entry. The builder
    callback produces the route payload; production endpoints never read these files.
    """
    target = Path(cache_dir) / file_hash / f"routes_{strategy_id}.json"
    if not force_refresh and target.exists():
        try:
            cached = json.loads(target.read_text(encoding="utf-8"))
            if cached.get("cache_key") == fingerprint and cached.get("strategy_id") == strategy_id:
                return cached
        except Exception:
            pass
    payload = dict(builder() or {})
    payload["cache_key"] = fingerprint
    payload["strategy_id"] = strategy_id
    try:
        atomic_write_text(target, json.dumps(payload))
    except Exception:
        pass
    return payload


def _apply_sequence_constraints(
    units: list[AssemblyNode],
    holders: list[set[int]],
    holds: list[set[int]],
    constraints: list[SequenceConstraint],
) -> list[set[int]]:
    """Apply user ordering rules to the physical support DAG and return co-batch groups."""
    def resolve(reference: str) -> set[int]:
        matches: set[int] = set()
        for idx, unit in enumerate(units):
            candidates = {unit.id, unit.part_no, unit.step_name, unit.instance_path or ""}
            candidates.update(
                value
                for leaf in _collect_leaves(unit)
                for value in (leaf.id, leaf.part_no, leaf.step_name, leaf.instance_path or "")
            )
            if reference in candidates:
                matches.add(idx)
        if not matches:
            raise ValueError(f"Sequence constraint reference '{reference}' does not match any assembly unit.")
        return matches

    work_holders = [set(s) for s in holders]
    work_holds = [set(s) for s in holds]
    grouped_units: list[set[int]] = []
    for constraint in constraints:
        if constraint.kind == "before":
            earlier = resolve(constraint.a_part_or_unit or "")
            later = resolve(constraint.b_part_or_unit or "")
            if earlier & later:
                raise ValueError("A 'before' rule cannot refer to overlapping parts or units.")
            for earlier_idx in earlier:
                for later_idx in later:
                    work_holds[earlier_idx].add(later_idx)
                    work_holders[later_idx].add(earlier_idx)
        elif constraint.kind == "last":
            last_units = set().union(*(resolve(reference) for reference in constraint.unit_or_part_nos))
            for earlier_idx in range(len(units)):
                if earlier_idx in last_units:
                    continue
                for last_idx in last_units:
                    work_holds[earlier_idx].add(last_idx)
                    work_holders[last_idx].add(earlier_idx)
        else:
            group_units = set().union(*(resolve(reference) for reference in constraint.unit_or_part_nos))
            if len(group_units) < 2:
                raise ValueError("A 'keep together' rule must match at least two distinct assembly units.")
            grouped_units.append(group_units)

    indegree = [len(edges) for edges in work_holders]
    ready = deque(idx for idx, degree in enumerate(indegree) if degree == 0)
    visited = 0
    while ready:
        current = ready.popleft()
        visited += 1
        for dependent in work_holds[current]:
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                ready.append(dependent)
    if visited != len(units):
        raise ValueError("Sequence constraints conflict with physical support requirements (cycle detected).")

    for i in range(len(units)):
        holders[i] = work_holders[i]
        holds[i] = work_holds[i]
    return grouped_units


def _apply_constraints_safe(
    units: list[AssemblyNode],
    holders: list[set[int]],
    holds: list[set[int]],
    constraints: list[SequenceConstraint],
) -> tuple[list[set[int]], list[str]]:
    """Apply constraints one-by-one without polluting `holders`/`holds` on stale/cyclic rules."""
    grouped: list[set[int]] = []
    warnings: list[str] = []
    for c in constraints:
        try:
            g = _apply_sequence_constraints(units, holders, holds, [c])
            grouped.extend(g)
        except ValueError as exc:
            warnings.append(str(exc))
    return grouped, warnings


def cluster_tightly_coupled_units(
    units: list[AssemblyNode],
    adj: dict[int, list[int]],
    geom,
    tolerance_mm: float = 2.0,
) -> list[set[int]]:
    """Cluster mutually compact liaison groups for hierarchical macro-unit solving."""
    n = len(units)
    if n < 3:
        return [{i} for i in range(n)]
    clusters: list[set[int]] = []
    visited: set[int] = set()
    for start in range(n):
        if start in visited:
            continue
        component = {start}
        stack = [start]
        while stack:
            u = stack.pop()
            if u in visited:
                continue
            visited.add(u)
            for v in adj.get(u, []):
                if v in visited or v not in range(n):
                    continue
                gu = geom.units[u]
                gv = geom.units[v]
                distance = float(np.linalg.norm(
                    np.asarray(gu.center if hasattr(gu, "center") else [0, 0, 0])
                    - np.asarray(gv.center if hasattr(gv, "center") else [0, 0, 0])
                ))
                liaison_span = max(1.0, float(gu.dims_sorted[0] + gv.dims_sorted[0]))
                if distance <= liaison_span + tolerance_mm:
                    component.add(v)
                    stack.append(v)
        clusters.append(component)
    return [c for c in clusters if c]


def _removed_shadow_placeholder():
    return None


def topological_linearize_dag(dag: dict, units: list[AssemblyNode], cache_dir: Optional[Path] = None) -> list[str]:
    """Choose a minimum-cost topological linearization using the local sequence scorer."""
    nodes = list(dag.get("nodes", []))
    indegree = {node: 0 for node in nodes}
    adjacency: dict[str, list[str]] = {node: [] for node in nodes}
    for edge in dag.get("edges", []):
        before = edge["before_unit_id"]
        after = edge["after_unit_id"]
        if before in adjacency and after in adjacency:
            adjacency[before].append(after)
            indegree[after] += 1
    unit_idx_by_id = {u.id: i for i, u in enumerate(units)}
    out: list[str] = []
    while indegree:
        ready = [node for node, degree in indegree.items() if degree == 0]
        if not ready:
            # Break cycle deterministically by minimum indegree then original unit order
            min_deg = min(indegree.values())
            ready = [node for node, degree in indegree.items() if degree == min_deg]
        ready.sort(key=lambda node: (
            score_candidate({
                "role_tier_delta": float(unit_idx_by_id.get(node, 0)),
                "travel": 0.0,
            }, cache_dir=cache_dir),
            node,
        ))
        node = ready[0]
        out.append(node)
        del indegree[node]
        for nxt in adjacency[node]:
            if nxt in indegree:
                indegree[nxt] -= 1
    return out

