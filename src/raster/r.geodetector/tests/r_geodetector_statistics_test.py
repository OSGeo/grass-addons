"""Unit tests for the GRASS-independent statistical core of r.geodetector."""

import importlib.util
import math
import pathlib

import pytest

MODULE = pathlib.Path(__file__).resolve().parents[1] / "r.geodetector.py"
spec = importlib.util.spec_from_file_location("r_geodetector", MODULE)
gdet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gdet)


def make_accumulator(groups):
    """Build a StreamAccumulator from a mapping of stratum key to values."""
    acc = gdet.StreamAccumulator()
    for key, values in groups.items():
        for value in values:
            acc.add(key, value)
    return acc


def test_accumulator_welford_matches_direct_variance():
    """Welford accumulation and Chan merge match direct moment computations."""
    values = [1.0, 2.0, 3.0, 4.0, 5.0]
    acc = gdet.Accumulator()
    for value in values:
        acc.add(value)
    mean = sum(values) / len(values)
    m2 = sum((value - mean) ** 2 for value in values)
    assert acc.n == 5
    assert acc.mean == pytest.approx(mean)
    assert acc.m2 == pytest.approx(m2)
    assert acc.variance_sample() == pytest.approx(m2 / 4)

    left = gdet.Accumulator()
    right = gdet.Accumulator()
    for value in values[:2]:
        left.add(value)
    for value in values[2:]:
        right.add(value)
    left.merge(right)
    assert left.n == acc.n
    assert left.mean == pytest.approx(acc.mean)
    assert left.m2 == pytest.approx(acc.m2)


def test_accumulator_is_stable_for_large_offsets():
    """Online moments remain accurate when values have a large offset."""
    values = [1e9 + delta for delta in (-2.0, -1.0, 0.0, 1.0, 2.0)]
    acc = gdet.Accumulator()
    for value in values:
        acc.add(value)
    assert acc.m2 == pytest.approx(10.0, abs=1e-3)


def test_q_statistic_perfect_and_null_stratification():
    """Perfect stratification yields q=1 and random split yields q near 0."""
    perfect = make_accumulator({1: [10.0, 10.0], 2: [20.0, 20.0]})
    stats = gdet.q_statistics(perfect, test="central")
    assert stats["q"] == pytest.approx(1.0)
    assert stats["sst"] == pytest.approx(100.0)
    assert stats["ssw"] == pytest.approx(0.0)
    assert stats["ssb"] == pytest.approx(100.0)
    assert stats["p_value"] is None

    random_split = make_accumulator({1: [10.0, 20.0], 2: [10.0, 20.0]})
    stats = gdet.q_statistics(random_split, test="central")
    assert stats["q"] == pytest.approx(0.0)
    assert stats["f_stat"] == pytest.approx(0.0)
    assert stats["p_value"] == pytest.approx(1.0)


def test_q_statistic_matches_hand_computed_example():
    """The synthetic 10x10 example gives q = 25/66."""
    acc = gdet.StreamAccumulator()
    for row in range(1, 11):
        for col in range(1, 11):
            acc.add(1 if row <= 5 else 2, row + col)
    stats = gdet.q_statistics(acc, test="central")
    expected_q = 25.0 / 66.0
    assert stats["n"] == 100
    assert stats["layers"] == 2
    assert stats["q"] == pytest.approx(expected_q, abs=1e-12)
    assert stats["f_stat"] == pytest.approx((98 / 1) * expected_q / (1 - expected_q))
    assert stats["p_value"] < 1e-10


def test_noncentral_parameter_identity_and_tail():
    """Non-centrality equals N*q and the tail is a valid probability."""
    acc = make_accumulator({1: [1.0, 2.0, 3.0], 2: [10.0, 11.0, 12.0]})
    stats = gdet.q_statistics(acc, test="noncentral")
    assert stats["ncp"] == pytest.approx(acc.total.n * stats["q"])
    assert 0.0 < stats["p_value"] < 1.0
    central = gdet.q_statistics(acc, test="central")
    assert stats["p_value"] != pytest.approx(central["p_value"])


def test_noncentral_f_handles_large_noncentrality():
    """Mode-centered Poisson summation does not underflow for large N*q."""
    p = gdet.noncentral_f_sf(2.0, 3.0, 10000.0, 30000.0)
    assert math.isfinite(p)
    assert 0.0 <= p <= 1.0
    assert gdet.noncentral_f_sf(2.0, 3.0, 100.0, 0.0) == pytest.approx(
        gdet.f_sf(2.0, 3.0, 100.0)
    )


def test_incomplete_beta_and_f_reference_values():
    """Special functions match known analytical and tabulated values."""
    assert gdet.betainc(1.0, 1.0, 0.37) == pytest.approx(0.37)
    assert gdet.betainc(2.0, 3.0, 0.5) == pytest.approx(0.6875)
    assert gdet.f_sf(3.3258, 5.0, 10.0) == pytest.approx(0.05, abs=1e-4)
    assert gdet.t_two_sided_sf(2.228, 10.0) == pytest.approx(0.05, abs=1e-3)


def test_welch_t_and_multiple_testing_adjustments():
    """Welch t-test and Holm/Bonferroni adjustments match reference values."""
    first = make_accumulator({1: [float(v) for v in range(1, 6)] * 10}).strata[1]
    second = make_accumulator({1: [float(v) for v in range(6, 11)] * 10}).strata[1]
    t_stat, df, p_value = gdet.welch_t(first, second)
    assert t_stat == pytest.approx(-17.5, abs=1e-9)
    assert df == pytest.approx(98.0)
    assert 0.0 < p_value < 1e-25

    pvalues = [0.01, 0.04, 0.03]
    assert gdet.adjust_pvalues(pvalues, "none") == pvalues
    assert gdet.adjust_pvalues(pvalues, "bonferroni") == pytest.approx(
        [0.03, 0.12, 0.09]
    )
    assert gdet.adjust_pvalues(pvalues, "holm") == pytest.approx([0.03, 0.06, 0.06])


@pytest.mark.parametrize(
    ("q1", "q2", "q12", "expected"),
    [
        (0.3, 0.6, 0.2, "nonlinear_weaken"),
        (0.3, 0.6, 0.45, "single_factor_nonlinear_weaken"),
        (0.3, 0.6, 0.7, "bi_factor_enhance"),
        (0.2, 0.3, 0.5, "independent"),
        (0.2, 0.3, 0.8, "nonlinear_enhance"),
    ],
)
def test_classify_interaction_five_types(q1, q2, q12, expected):
    """All five interaction classes are distinguished."""
    code, _, _ = gdet.classify_interaction(q1, q2, q12)
    assert code == expected


def test_ecological_f_equal_and_unequal_power():
    """Equal within-stratum sums of squares give F=1 and p=1."""
    acc1 = make_accumulator({1: [1.0, 2.0], 2: [10.0, 11.0]})
    acc2 = make_accumulator({10: [1.0, 2.0], 20: [10.0, 11.0]})
    f_stat, df1, df2, p_value = gdet.ecological_f(acc1, acc2)
    assert (df1, df2) == (3.0, 3.0)
    assert f_stat == pytest.approx(1.0)
    assert p_value == pytest.approx(1.0)

    acc3 = make_accumulator({1: [1.0, 11.0], 2: [2.0, 10.0]})
    f_stat, _, _, p_value = gdet.ecological_f(acc1, acc3)
    assert f_stat < 1.0
    assert p_value < 1.0


@pytest.mark.parametrize(
    "method",
    ["quantile", "equal", "natural", "geometric", "stddev"],
)
def test_discretization_methods_produce_ordered_breaks(method):
    """Every continuous method yields strictly increasing finite bounds."""
    values = [float(i) for i in range(1, 101)]
    breaks = gdet.compute_breaks(values, method, 5)
    assert len(breaks) == 4
    assert breaks == sorted(set(breaks))
    assert all(math.isfinite(value) for value in breaks)
    assert values[0] < breaks[0] < breaks[-1] < values[-1]


def test_jenks_finds_two_natural_clusters():
    """Fisher-Jenks separates two well-separated value clusters."""
    values = [1.0, 2.0, 3.0, 100.0, 101.0, 102.0]
    breaks = gdet.compute_breaks(values, "natural", 2)
    assert len(breaks) == 1
    assert breaks[0] == pytest.approx(3.0)


def test_geometric_requires_positive_values():
    """Non-positive values return no geometric breaks."""
    assert gdet.compute_breaks([-1.0, 1.0, 10.0], "geometric", 3) == []


def test_encode_expression_handles_null_and_breaks():
    """Mapcalc expression assigns codes in ascending order and preserves NULL."""
    expression = gdet.encode_expression("dem", [100.0, 200.0])
    assert expression.startswith("if(isnull(dem), null(), ")
    assert "dem <= 100" in expression
    assert "dem <= 200" in expression
    assert expression.count("if(") == 3
    assert gdet.encode_expression("landuse", []) == "if(isnull(landuse), null(), 1)"


def test_report_formats_and_json_safety():
    """CSV, JSON, and Markdown reports are well formed with infinities."""
    acc = make_accumulator({1: [1.0, 2.0], 2: [10.0, 11.0]})
    stats = gdet.q_statistics(acc, test="central")
    results = {
        "alpha": 0.05,
        "test": "central",
        "padjust": "holm",
        "factor": [
            {
                **stats,
                "factor": "X1",
                "method": "categorical",
                "breaks": [],
                "low_support_strata": 0,
            }
        ],
        "interaction": [],
        "risk": [],
        "ecological": [
            {
                "factor_1": "X1",
                "factor_2": "X2",
                "f_stat": float("inf"),
                "df1": 3.0,
                "df2": 3.0,
                "p_value": 0.0,
                "significant": True,
                "different": True,
            }
        ],
    }
    csv_text = gdet.report_csv(results)
    assert csv_text.splitlines()[0].startswith("detector,factor")
    assert "factor,X1" in csv_text
    assert "ecological,X1,X2" in csv_text
    assert '"inf"' in gdet.report_json(results)
    assert "## Factor detector" in gdet.report_markdown(results)
    assert (
        gdet.json_safe({"a": [float("nan"), float("-inf")]})["a"][0] is None
    )
