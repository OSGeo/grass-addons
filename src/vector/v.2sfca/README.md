# v.2sfca — Two-Step Floating Catchment Area (2SFCA)

GRASS GIS add-on for measuring spatial accessibility to public service
facilities, based on the classic two-step floating catchment area method.

## Algorithm

**Step 1 — facility supply-demand ratio**

For each facility `j` with capacity `S_j`:

```
R_j = S_j / Σ_{i : d_ij ≤ d0} w_ij · P_i
```

where `P_i` is the population (demand) of demand unit `i`, `d_ij` the
distance between `i` and `j`, `d0` the catchment radius, and `w_ij` the
optional distance-decay weight.

**Step 2 — accessibility at each demand unit**

```
A_i = Σ_{j : d_ij ≤ d0} w_ij · R_j
```

`A_i` is written to a new column on the output demand map.

## Usage

```
v.2sfca demand=pop_points supply=poi \
        demand_pop=pop supply_cap=capacity \
        threshold=1000 decay=none \
        output=access_2sfca suffix=accessibility
```

## Parameters

| Option | Description |
|---|---|
| `demand` | Vector map of demand units (population points/centroids). |
| `supply` | Vector map of facilities. |
| `demand_pop` | Population/weight column on the demand map. |
| `supply_cap` | Capacity column on the supply map. |
| `threshold` | Catchment radius in meters (15-min circle: 800–1000 m, GB 50180-2018). |
| `decay` | Distance decay: `none` (hard cutoff) or `gravity` (`1/d²`). |
| `output` | Output demand map with the accessibility column. |
| `suffix` | Name of the output accessibility column. |
| `network_dist` | Optional pickle of a precomputed walking-network distance matrix (`{supply_idx: {demand_idx: dist_m}}`). Both maps must carry a stable `idx` column matching the matrix indices; unreachable pairs stay infinite. Omit to use Euclidean distances. |

## Notes

- Input maps must be in a projected CRS (meters); without `network_dist`, distances are Euclidean.
- Network-distances come from a precomputed matrix; pairs unreachable on the network are treated as inaccessible (no Euclidean fallback).
- If real facility capacity is unavailable, use a category-based proxy weight and
  document the approximation in the report.
- Population from a raster grid is an estimate, not a census headcount.

## Reference

Luo, W., & Wang, F. (2003). Spatial accessibility to primary care in
Illinois: A two-step floating catchment area method. *Environment and
Planning B*, 30(4), 537–551.
