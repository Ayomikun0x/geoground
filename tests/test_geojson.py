import copy
import math
import os
import sys

try:
    import pytest
except ModuleNotFoundError:  # direct-run shim: raises/approx/parametrize
    import contextlib as _ctx

    class _Approx:
        def __init__(self, expected): self.expected = expected
        def __eq__(self, actual): return abs(actual - self.expected) < 1e-9
        __repr__ = lambda self: f"approx({self.expected})"

    class _Mark:
        @staticmethod
        def parametrize(arg, cases):
            def deco(fn):
                fn._parametrize = (arg, cases)
                return fn
            return deco

    class _PytestShim:
        mark = _Mark()
        approx = staticmethod(_Approx)

        @staticmethod
        @_ctx.contextmanager
        def raises(exc):
            try:
                yield
            except exc:
                return
            raise AssertionError(f"expected {exc.__name__} to be raised")

    pytest = _PytestShim()  # type: ignore[assignment]

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from geojson_protocol import (
    EMPTY_GEOMETRY,
    MINER_RESPONSE_SCHEMA,
    GeoJSONValidationError,
    RasterGrid,
    geometry_bbox,
    make_miner_response,
    normalize_winding,
    parse_miner_response,
    point_in_geometry,
    point_in_polygon,
    polygon_area,
    rasterise_geometry,
    ring_signed_area,
    score_polygons,
    validate_geojson,
    validate_geometry,
    validate_miner_response,
)
from protocol import f1 as mask_f1
from protocol import iou as mask_iou


def square(x0, y0, x1, y1):
    """CCW square ring (RFC 7946 exterior winding)."""
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]


def polygon(*rings):
    return {"type": "Polygon", "coordinates": [list(r) for r in rings]}


def multipolygon(*polygons):
    return {"type": "MultiPolygon",
            "coordinates": [[list(r) for r in p] for p in polygons]}


GRID4 = RasterGrid(width=4, height=4, bbox=(0.0, 0.0, 4.0, 4.0))


# --- validation: structure -------------------------------------------------

def test_valid_polygon_and_multipolygon_with_hole():
    hole = list(reversed(square(1, 1, 3, 3)))  # CW hole
    result = validate_geometry(polygon(square(0, 0, 4, 4), hole))
    assert result.valid and result.warnings == ()
    assert (result.polygon_count, result.ring_count, result.vertex_count) == (1, 2, 10)
    assert result.bbox == (0.0, 0.0, 4.0, 4.0)

    result = validate_geometry(multipolygon((square(0, 0, 1, 1),),
                                            (square(2, 2, 3, 3),)))
    assert result.valid and result.polygon_count == 2


def test_empty_multipolygon_is_valid_nothing_found():
    result = validate_geometry(EMPTY_GEOMETRY)
    assert result.valid and result.polygon_count == 0 and result.bbox is None
    assert any("empty" in w for w in result.warnings)
    # ...but an empty Polygon is not the canonical form.
    assert not validate_geometry({"type": "Polygon", "coordinates": []}).valid


@pytest.mark.parametrize("geometry", [
    {"type": "Point", "coordinates": [0, 0]},
    {"type": "Polygon"},                                   # no coordinates
    "not a dict",
    polygon([[0, 0], [1, 0], [1, 1]]),                     # ring too short
    polygon([[0, 0], [2, 0], [2, 2], [0, 2]]),            # unclosed ring
    polygon([[0, 0], [0, 0], [2, 0], [2, 2], [0, 0]]),    # duplicate vertex
    polygon([[0, 0], [1, 1], [2, 2], [0, 0]]),            # zero-area collinear
    polygon(square(0, 0, 2, 2)[:-1] + [[float("nan"), 0]]),
    polygon([[0, 0], [True, 0], [2, 2], [0, 2], [0, 0]]),  # bool is not a number
    polygon([["0", 0], [2, 0], [2, 2], [0, 2], [0, 0]]),   # string coordinate
])
def test_structurally_invalid_geometries_rejected(geometry):
    result = validate_geometry(geometry)
    assert not result.valid and result.errors


def test_geographic_range_checked_but_planar_allows_local_coords():
    utm = polygon(square(500000, 700000, 500100, 700100))
    assert not validate_geometry(utm).valid  # default: lon/lat
    assert validate_geometry(utm, coordinate_system="planar").valid
    swapped_hint = validate_geometry(polygon(square(0, 95, 2, 97)))
    assert any("swapped" in e for e in swapped_hint.errors)


def test_antimeridian_jump_rejected():
    ring = [[179, 0], [-179, 0], [-179, 2], [179, 2], [179, 0]]
    result = validate_geometry(polygon(ring))
    assert not result.valid
    assert any("antimeridian" in e for e in result.errors)


def test_bowtie_self_intersection_and_spike_rejected():
    bowtie = polygon([[0, 0], [2, 2], [2, 0], [0, 2], [0, 0]])
    assert any("self-intersects" in e for e in validate_geometry(bowtie).errors)
    spike = polygon([[0, 0], [2, 0], [1, 0], [1, 2], [0, 2], [0, 0]])
    assert not validate_geometry(spike).valid


def test_hole_outside_crossing_and_nested_rejected():
    exterior = square(0, 0, 4, 4)
    outside = polygon(exterior, list(reversed(square(5, 5, 6, 6))))
    assert not validate_geometry(outside).valid
    crossing = polygon(exterior, list(reversed(square(3, 3, 5, 5))))
    assert not validate_geometry(crossing).valid
    on_boundary = polygon(exterior, list(reversed(square(0, 1, 2, 3))))
    assert not validate_geometry(on_boundary).valid
    nested = polygon(exterior,
                     list(reversed(square(1, 1, 3, 3))),
                     list(reversed(square(1.5, 1.5, 2.5, 2.5))))
    assert any("overlap or nest" in e for e in validate_geometry(nested).errors)


def test_overlapping_multipolygon_rejected_unless_lenient():
    overlapping = multipolygon((square(0, 0, 2, 2),), (square(1, 1, 3, 3),))
    assert not validate_geometry(overlapping).valid
    lenient = validate_geometry(overlapping, strict_topology=False)
    assert lenient.valid and lenient.warnings
    identical = multipolygon((square(0, 0, 2, 2),), (square(0, 0, 2, 2),))
    assert not validate_geometry(identical).valid  # coincident boundaries
    touching = multipolygon((square(0, 0, 2, 2),), (square(2, 0, 4, 2),))
    assert validate_geometry(touching).valid  # shared edge is legal


def test_winding_warning_strict_mode_and_normalize():
    cw_exterior = polygon(list(reversed(square(0, 0, 2, 2))))
    result = validate_geometry(cw_exterior)
    assert result.valid and any("right-hand" in w for w in result.warnings)
    assert not validate_geometry(cw_exterior, strict_winding=True).valid

    fixed = normalize_winding(cw_exterior)
    assert ring_signed_area(fixed["coordinates"][0]) > 0
    assert validate_geometry(fixed, strict_winding=True).valid
    assert cw_exterior["coordinates"][0][1] == [0, 2]  # input untouched


def test_size_limits_bound_validator_work():
    many = multipolygon(*[(square(i * 3, 0, i * 3 + 1, 1),) for i in range(5)])
    assert not validate_geometry(many, max_polygons=4).valid
    assert not validate_geometry(polygon(square(0, 0, 1, 1)),
                                 max_positions_per_ring=4).valid


def test_validate_geojson_feature_and_collection():
    feature = {"type": "Feature", "geometry": polygon(square(0, 0, 1, 1)),
               "properties": {}}
    collection = {"type": "FeatureCollection", "features": [
        feature,
        {"type": "Feature", "geometry": polygon(square(2, 2, 3, 3)),
         "properties": {}},
        {"type": "Feature", "geometry": None, "properties": {}},
    ]}
    result = validate_geojson(collection)
    assert result.valid and result.polygon_count == 2
    assert result.bbox == (0.0, 0.0, 3.0, 3.0)
    assert geometry_bbox(feature) == (0.0, 0.0, 1.0, 1.0)
    assert not validate_geojson({"type": "LineString",
                                 "coordinates": [[0, 0], [1, 1]]}).valid


def test_polygon_area_subtracts_holes():
    hole = list(reversed(square(1, 1, 3, 3)))
    assert polygon_area([square(0, 0, 4, 4), hole]) == 12.0


# --- point in polygon -------------------------------------------------------

def test_point_in_polygon_inside_outside_boundary_hole():
    hole = list(reversed(square(1, 1, 3, 3)))
    coords = [square(0, 0, 4, 4), hole]
    assert point_in_polygon((0.5, 0.5), coords) == "inside"
    assert point_in_polygon((5, 5), coords) == "outside"
    assert point_in_polygon((0, 2), coords) == "boundary"     # exterior edge
    assert point_in_polygon((2, 2), coords) == "outside"      # inside the hole
    assert point_in_polygon((1, 2), coords) == "boundary"     # hole edge
    # Ray exactly through vertices must not double-count.
    assert point_in_polygon((-1, 0), coords) == "outside"
    assert point_in_polygon((2, 0), coords) == "boundary"


def test_point_in_multipolygon_geometry():
    geom = multipolygon((square(0, 0, 1, 1),), (square(2, 2, 3, 3),))
    assert point_in_geometry((2.5, 2.5), geom) == "inside"
    assert point_in_geometry((1.5, 1.5), geom) == "outside"
    assert point_in_geometry((9, 9), EMPTY_GEOMETRY) == "outside"


# --- rasterisation ----------------------------------------------------------

def test_rasterise_square_pixel_centre_rule():
    # Centres at 0.5/1.5/2.5/3.5; square [1,3]x[1,3] covers centres 1.5, 2.5.
    # Row 0 is northernmost (y=3.5), so filled rows are 1 and 2.
    mask = rasterise_geometry(polygon(square(1, 1, 3, 3)), GRID4)
    assert mask == [[0, 0, 0, 0],
                    [0, 1, 1, 0],
                    [0, 1, 1, 0],
                    [0, 0, 0, 0]]


def test_rasterise_hole_cuts_out_interior():
    hole = list(reversed(square(1, 1, 3, 3)))
    mask = rasterise_geometry(polygon(square(0, 0, 4, 4), hole), GRID4)
    assert mask == [[1, 1, 1, 1],
                    [1, 0, 0, 1],
                    [1, 0, 0, 1],
                    [1, 1, 1, 1]]


def test_rasterise_multipolygon_and_feature_collection_union():
    geom = multipolygon((square(0, 3, 1, 4),), (square(3, 0, 4, 1),))
    mask = rasterise_geometry(geom, GRID4)
    assert mask[0][0] == 1 and mask[3][3] == 1
    assert sum(map(sum, mask)) == 2

    collection = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": polygon(square(0, 0, 2, 2)),
         "properties": {}},
        {"type": "Feature", "geometry": polygon(square(1, 0, 3, 2)),
         "properties": {}},
    ]}
    mask = rasterise_geometry(collection, GRID4)  # overlapping features union
    assert sum(map(sum, mask)) == 6


def test_rasterise_triangle_boundary_counts_inside():
    triangle = polygon([[0, 0], [4, 0], [0, 4], [0, 0]])
    mask = rasterise_geometry(triangle, GRID4)
    # Centres with x + y <= 4 (boundary included): 1 + 2 + 3 + 4 pixels.
    assert [sum(row) for row in mask] == [1, 2, 3, 4]


def test_rasterise_clips_to_grid_and_rejects_invalid():
    mask = rasterise_geometry(polygon(square(-10, -10, 2, 2)), GRID4)
    assert sum(map(sum, mask)) == 4  # only the in-grid quadrant
    with pytest.raises(GeoJSONValidationError):
        rasterise_geometry(polygon([[0, 0], [2, 2], [2, 0], [0, 2], [0, 0]]),
                           GRID4)
    with pytest.raises(ValueError):
        RasterGrid(width=0, height=4, bbox=(0, 0, 4, 4))
    with pytest.raises(ValueError):
        rasterise_geometry(EMPTY_GEOMETRY, GRID4, supersample=0)


def test_supersampling_reduces_diagonal_aliasing():
    # Thin diagonal sliver no pixel centre hits, but sub-samples do.
    sliver = polygon([[0, 0.9], [4, 4.9 - 4], [4, 1.1], [0, 1.1], [0, 0.9]])
    coarse = rasterise_geometry(sliver, GRID4)
    fine = rasterise_geometry(sliver, GRID4, supersample=4)
    assert sum(map(sum, fine)) >= sum(map(sum, coarse))


# --- polygon IoU / F1 --------------------------------------------------------

def test_score_identical_empty_and_disjoint():
    truth = polygon(square(0, 0, 2, 2))
    score = score_polygons(truth, truth, GRID4)
    assert (score.iou, score.f1, score.tp, score.fp, score.fn) == (1.0, 1.0, 4, 0, 0)

    both_empty = score_polygons(EMPTY_GEOMETRY, EMPTY_GEOMETRY, GRID4)
    assert both_empty.iou == 1.0 and both_empty.f1 == 1.0

    missed = score_polygons(EMPTY_GEOMETRY, truth, GRID4)
    assert missed.iou == 0.0 and missed.f1 == 0.0 and missed.fn == 4

    disjoint = score_polygons(polygon(square(2, 2, 4, 4)), truth, GRID4)
    assert disjoint.iou == 0.0 and disjoint.tp == 0


def test_score_half_overlap_known_values_and_matches_protocol_masks():
    truth = polygon(square(0, 0, 2, 2))
    predicted = polygon(square(1, 0, 3, 2))  # shifted 1px: tp=2, fp=2, fn=2
    score = score_polygons(predicted, truth, GRID4)
    assert score.iou == pytest.approx(1 / 3)
    assert score.f1 == pytest.approx(0.5)
    pred_mask = rasterise_geometry(predicted, GRID4)
    truth_mask = rasterise_geometry(truth, GRID4)
    assert score.iou == mask_iou(pred_mask, truth_mask)
    assert score.f1 == mask_f1(pred_mask, truth_mask)


def test_score_hole_aware():
    hole = list(reversed(square(1, 1, 3, 3)))
    truth = polygon(square(0, 0, 4, 4), hole)       # 12 px ring
    predicted = polygon(square(0, 0, 4, 4))          # fills the hole: fp=4
    score = score_polygons(predicted, truth, GRID4)
    assert (score.tp, score.fp, score.fn) == (12, 4, 0)
    assert score.iou == pytest.approx(12 / 16)
    assert score.f1 == pytest.approx(24 / 28)


# --- miner response schema ----------------------------------------------------

LAGOS_TILE = (3.30, 6.45, 3.40, 6.55)  # minlon, minlat, maxlon, maxlat
LAGOS_BUILDING = polygon(square(3.33, 6.48, 3.34, 6.49))


def test_miner_response_envelope_roundtrip():
    response = make_miner_response("tile-42", LAGOS_BUILDING,
                                   confidence=0.87, model_id="seg-v3")
    assert validate_miner_response(response, expected_tile_id="tile-42",
                                   tile_bbox=LAGOS_TILE).valid
    parsed = parse_miner_response(response, expected_tile_id="tile-42",
                                  tile_bbox=LAGOS_TILE)
    assert parsed.tile_id == "tile-42" and parsed.confidence == 0.87
    assert parsed.geometry == LAGOS_BUILDING


def test_miner_response_feature_form_and_empty_prediction():
    feature = {"type": "Feature", "geometry": EMPTY_GEOMETRY,
               "properties": {"tile_id": "tile-7"}}
    parsed = parse_miner_response(feature, tile_bbox=LAGOS_TILE)
    assert parsed.tile_id == "tile-7" and parsed.confidence is None


@pytest.mark.parametrize("response", [
    {"geometry": LAGOS_BUILDING},                                   # no tile_id
    {"tile_id": "tile-42"},                                         # no geometry
    {"tile_id": "tile-42", "geometry": None},                       # null geometry
    {"tile_id": "", "geometry": LAGOS_BUILDING},
    {"tile_id": "tile-42", "geometry": LAGOS_BUILDING, "confidence": 1.5},
    {"tile_id": "tile-42", "geometry": LAGOS_BUILDING, "confidence": True},
    {"tile_id": "tile-42", "geometry": LAGOS_BUILDING, "surprise": 1},
    {"tile_id": "tile-42", "geometry": polygon(
        [[3.33, 6.48], [3.34, 6.49], [3.34, 6.48], [3.33, 6.49],
         [3.33, 6.48]])},                                          # bow-tie
    {"type": "Feature", "geometry": LAGOS_BUILDING,
     "properties": {"tile_id": "tile-42", "hidden_truth": []}},     # smuggled field
])
def test_miner_response_rejects_bad_shapes(response):
    assert not validate_miner_response(response).valid
    with pytest.raises(GeoJSONValidationError):
        parse_miner_response(response)


def test_miner_response_tile_binding_and_bounds():
    response = make_miner_response("tile-42", LAGOS_BUILDING)
    assert not validate_miner_response(response,
                                       expected_tile_id="tile-99").valid
    # Same building with lat/lon swapped lands outside the tile: rejected
    # with a hint, not silently scored zero.
    swapped = polygon(square(6.48, 3.33, 6.49, 3.34))
    result = validate_miner_response(
        {"tile_id": "tile-42", "geometry": swapped}, tile_bbox=LAGOS_TILE)
    assert not result.valid
    assert any("latitude, longitude" in e for e in result.errors)
    # A genuinely elsewhere building is rejected without the swap hint.
    elsewhere = polygon(square(0.0, 0.0, 0.01, 0.01))
    result = validate_miner_response(
        {"tile_id": "tile-42", "geometry": elsewhere}, tile_bbox=LAGOS_TILE)
    assert not result.valid
    assert not any("latitude, longitude" in e for e in result.errors)


def test_miner_response_schema_document_shape():
    schema = copy.deepcopy(MINER_RESPONSE_SCHEMA)
    assert schema["$schema"].endswith("2020-12/schema")
    envelope, feature = schema["oneOf"]
    assert envelope["required"] == ["tile_id", "geometry"]
    assert envelope["additionalProperties"] is False
    assert feature["properties"]["type"] == {"const": "Feature"}
    geometry_types = {branch["properties"]["type"]["const"]
                      for branch in envelope["properties"]["geometry"]["oneOf"]}
    assert geometry_types == {"Polygon", "MultiPolygon"}


def test_lonlat_tile_scoring_end_to_end():
    grid = RasterGrid(width=10, height=10, bbox=LAGOS_TILE)
    response = parse_miner_response(
        make_miner_response("tile-42", LAGOS_BUILDING), tile_bbox=LAGOS_TILE)
    score = score_polygons(response.geometry, LAGOS_BUILDING, grid,
                           coordinate_system="geographic")
    assert score.iou == 1.0 and score.truth_pixels > 0
    assert math.isfinite(score.f1)


if __name__ == "__main__":
    passed = 0
    for name, fn in sorted(globals().items()):
        if not (name.startswith("test_") and callable(fn)):
            continue
        cases = getattr(fn, "_parametrize", None)
        if cases:
            for case in cases[1]:
                fn(case)
                passed += 1
        else:
            fn()
            passed += 1
        print(f"PASS {name}")
    print(f"{passed}/{passed} geojson tests passed (incl. parametrised)")
