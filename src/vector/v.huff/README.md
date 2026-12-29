# v.huff — Huff Gravity Model

GRASS GIS add-on for estimating facility choice probabilities from demand
locations, based on the Huff gravity model.

## Algorithm

For demand location `i` and competing facility `j`:

```
P_ij = ( A_j · d_ij^(-β) ) / Σ_k ( A_k · d_ik^(-β) )
```

- `A_j`: facility attractiveness (capacity/size)
- `d_ij`: distance between `i` and `j`
- `β`: friction-of-distance exponent

The module writes the most likely chosen facility and its probability back to
the demand map.

## Usage

```
v.huff demand=pop_points supply=poi \
       supply_attr=capacity beta=1.5 threshold=0 \
       output=huff_result prob_column=huff_prob choice_column=huff_choice
```

## Parameters

| Option | Description |
|---|---|
| `demand` | Vector map of demand units. |
| `supply` | Vector map of competing facilities. |
| `supply_attr` | Attractiveness/capacity column on the supply map. |
| `beta` | Distance decay exponent (typical 1.0–2.0). |
| `threshold` | Optional distance cutoff in meters; 0 = no cutoff. |
| `output` | Output demand map with Huff result columns. |
| `prob_column` | Column for the chosen-facility probability. |
| `choice_column` | Column for the chosen facility category. |
| `network_dist` | Optional pickle of a precomputed walking-network distance matrix (`{supply_idx: {demand_idx: dist_m}}`). Both maps must carry a stable `idx` column matching the matrix indices; unreachable pairs stay infinite. Omit to use Euclidean distances. |

## Notes

- Input maps must be in a projected CRS (meters); without `network_dist`, distances are Euclidean.
- Network-distances come from a precomputed matrix; pairs unreachable on the network are treated as inaccessible (no Euclidean fallback).
- If real attractiveness is unavailable, use a category proxy weight and
  document the approximation in the report.

## Reference

Huff, D. L. (1964). Defining and estimating a trading area. *Journal of
Marketing*, 28(3), 34–38.
