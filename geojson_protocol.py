"""GeoGround GeoJSON layer: polygon validation, rasterisation, polygon scoring.

This is the bridge between what miners actually return (GeoJSON building /
road-change outlines) and what the validator scores (raster masks, see
``protocol.py``).  Pure standard library -- no shapely / GDAL dependency, so
it runs anywhere the protocol core runs.

Conventions (read before scoring anything)
------------------------------------------
* GeoJSON is WGS 84 longitude/latitude per RFC 7946, so validation defaults
  to ``coordinate_system="geographic"`` (lon in [-180, 180], lat in
  [-90, 90]).  Pass ``coordinate_system="planar"`` only for local tile
  coordinates that are deliberately not lon/lat.
* No reprojection is performed.  The geometry's coordinates and the
  ``RasterGrid`` bounding box must already be in the same CRS / units.
  Scoring a UTM polygon against a lon/lat grid silently produces garbage,
  which is why the miner-response validator can check the geometry against
  the tile bounds (it catches the classic swapped lat/lon submission).
* Rasterisation uses the pixel-centre rule: a pixel is 1 iff its centre is
  inside the polygon, with points exactly on a boundary counting as inside.
  ``supersample > 1`` samples an NxN sub-grid per pixel and sets the pixel
  when at least half the samples are inside, which reduces aliasing on
  diagonal edges at quadratic cost.
* Row 0 of a mask is the northernmost row (max y), matching image/tile
  convention and ``protocol.Mask``.
* Empty prediction is canonicalised as ``{"type": "MultiPolygon",
  "coordinates": []}`` -- "no buildings found" is a legitimate answer and
  scores IoU/F1 = 1.0 against an equally empty truth, 0.0 otherwise.
* Polygons crossing the antimeridian are rejected: split them at +/-180
  first (RFC 7946 section 3.1.9).  A ring segment jumping more than 180
  degrees of longitude is the tell-tale sign.

Validation strictness
---------------------
Structural problems (unclosed ring, non-finite coordinate, bow-tie
self-intersection, hole outside its exterior, ...) are errors.  Two things
are warnings by default because real-world producers emit them constantly
and they do not change raster semantics:

* winding order that violates the RFC 7946 right-hand rule
  (``strict_winding=True`` to make it an error; ``normalize_winding`` fixes
  it), and
* overlapping interiors inside a MultiPolygon when rasterising/scoring
  (union semantics handle it; ``validate_geometry`` errors by default so a
  miner response can be held to OGC validity).
"""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field

try:  # same-directory import when run as a loose module (tests do this)
    from protocol import Mask, empty_mask
except ImportError:  # pragma: no cover - standalone fallback
    Mask = list[list[int]]  # type: ignore[assignment,misc]

    def empty_mask(h: int, w: int) -> Mask:  # type: ignore[no-redef]
        return [[0] * w for _ in range(h)]


__all__ = [
    "GeoJSONValidationError",
    "ValidationResult",
    "RasterGrid",
    "PolygonScore",
    "MinerResponse",
    "MINER_RESPONSE_SCHEMA",
    "EMPTY_GEOMETRY",
    "validate_geometry",
    "validate_geojson",
    "assert_valid_geometry",
    "normalize_winding",
    "geometry_bbox",
    "ring_signed_area",
    "polygon_area",
    "point_in_ring",
    "point_in_polygon",
    "point_in_geometry",
    "rasterise_geometry",
    "score_polygons",
    "validate_miner_response",
    "parse_miner_response",
    "make_miner_response",
]

_EPS = 1e-12

EMPTY_GEOMETRY: dict = {"type": "MultiPolygon", "coordinates": []}

Position = tuple[float, float]
Ring = list[Position]
# A polygon is [exterior_ring, hole_ring, ...]; a multipolygon is a list of
# polygons.  Parsed forms use tuples so accidental mutation is impossible.
ParsedPolygon = list[Ring]
ParsedMultiPolygon = list[ParsedPolygon]


class GeoJSONValidationError(ValueError):
    """Raised when GeoJSON / a miner response fails validation.

    ``errors`` carries every problem found, not just the first, so a miner
    can fix its output in one round-trip.
    """

    def __init__(self, errors: list[str] | tuple[str, ...]):
        self.errors: tuple[str, ...] = tuple(errors)
        super().__init__("; ".join(self.errors))


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    geometry_type: str | None = None
    polygon_count: int = 0
    ring_count: int = 0
    vertex_count: int = 0
    bbox: tuple[float, float, float, float] | None = None  # minx, miny, maxx, maxy

    @property
    def ok(self) -> bool:
        return self.valid

    def raise_if_invalid(self) -> "ValidationResult":
        if not self.valid:
            raise GeoJSONValidationError(self.errors)
        return self


# --------------------------------------------------------------------------
# Low-level geometry predicates
# --------------------------------------------------------------------------

def _cross(o: Position, a: Position, b: Position) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _on_segment(p: Position, a: Position, b: Position) -> bool:
    if abs(_cross(a, b, p)) > _EPS:
        return False
    return (min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
            and min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS)


def _segments_intersect(p1: Position, p2: Position,
                        p3: Position, p4: Position) -> bool:
    """True if segments share any point (crossing, touching, overlapping)."""
    d1, d2 = _cross(p3, p4, p1), _cross(p3, p4, p2)
    d3, d4 = _cross(p1, p2, p3), _cross(p1, p2, p4)
    if ((d1 > _EPS and d2 < -_EPS) or (d1 < -_EPS and d2 > _EPS)) and \
       ((d3 > _EPS and d4 < -_EPS) or (d3 < -_EPS and d4 > _EPS)):
        return True
    return ((abs(d1) <= _EPS and _on_segment(p1, p3, p4))
            or (abs(d2) <= _EPS and _on_segment(p2, p3, p4))
            or (abs(d3) <= _EPS and _on_segment(p3, p1, p2))
            or (abs(d4) <= _EPS and _on_segment(p4, p1, p2)))


def _segments_properly_cross(p1: Position, p2: Position,
                             p3: Position, p4: Position) -> bool:
    """True only for a crossing at interior points of both segments."""
    d1, d2 = _cross(p3, p4, p1), _cross(p3, p4, p2)
    d3, d4 = _cross(p1, p2, p3), _cross(p1, p2, p4)
    return ((d1 > _EPS and d2 < -_EPS) or (d1 < -_EPS and d2 > _EPS)) and \
           ((d3 > _EPS and d4 < -_EPS) or (d3 < -_EPS and d4 > _EPS))


def ring_signed_area(ring: list) -> float:
    """Shoelace signed area.  Positive = counter-clockwise (x east, y north).

    Units are square coordinate units (square degrees for lon/lat -- useful
    for winding/degeneracy checks, NOT a ground area; use a projected CRS
    or geodesic formula for real-world area).
    """
    total = 0.0
    pts = [(float(p[0]), float(p[1])) for p in ring]
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        total += x1 * y2 - x2 * y1
    if pts and pts[0] != pts[-1]:  # tolerate unclosed input here
        total += pts[-1][0] * pts[0][1] - pts[0][0] * pts[-1][1]
    return total / 2.0


def polygon_area(polygon_coords: list) -> float:
    """Planar area of one GeoJSON polygon (exterior minus holes), >= 0."""
    if not polygon_coords:
        return 0.0
    area = abs(ring_signed_area(polygon_coords[0]))
    for hole in polygon_coords[1:]:
        area -= abs(ring_signed_area(hole))
    return max(0.0, area)


def point_in_ring(point: Position, ring: Ring) -> str:
    """``"inside"`` / ``"outside"`` / ``"boundary"`` for a closed ring.

    Ray casting to +x with the half-open edge rule, so a ray through a
    vertex is counted exactly once.
    """
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if _on_segment(point, (x1, y1), (x2, y2)):
            return "boundary"
        if (y1 > y) != (y2 > y):
            x_hit = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x_hit > x:
                inside = not inside
    return "inside" if inside else "outside"


def _point_in_parsed_polygon(point: Position, polygon: ParsedPolygon) -> str:
    outer = point_in_ring(point, polygon[0])
    if outer != "inside":
        return outer  # "outside" or "boundary" of the exterior
    for hole in polygon[1:]:
        where = point_in_ring(point, hole)
        if where == "inside":
            return "outside"
        if where == "boundary":
            return "boundary"
    return "inside"


def point_in_polygon(point: Position, polygon_coords: list) -> str:
    """Point vs one GeoJSON Polygon's coordinates (holes honoured)."""
    parsed = [[(float(p[0]), float(p[1])) for p in ring]
              for ring in polygon_coords]
    return _point_in_parsed_polygon((float(point[0]), float(point[1])), parsed)


def point_in_geometry(point: Position, geometry: dict) -> str:
    """Point vs a Polygon/MultiPolygon geometry dict (validated first)."""
    polys = _parse_geometry(geometry)
    pt = (float(point[0]), float(point[1]))
    boundary = False
    for poly in polys:
        where = _point_in_parsed_polygon(pt, poly)
        if where == "inside":
            return "inside"
        boundary = boundary or where == "boundary"
    return "boundary" if boundary else "outside"


# --------------------------------------------------------------------------
# Parsing + validation
# --------------------------------------------------------------------------

@dataclass
class _Collector:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    polygon_count: int = 0
    ring_count: int = 0
    vertex_count: int = 0
    bbox: list[float] | None = None

    def extend_bbox(self, x: float, y: float) -> None:
        if self.bbox is None:
            self.bbox = [x, y, x, y]
        else:
            self.bbox[0] = min(self.bbox[0], x)
            self.bbox[1] = min(self.bbox[1], y)
            self.bbox[2] = max(self.bbox[2], x)
            self.bbox[3] = max(self.bbox[3], y)


def _is_number(v: object) -> bool:
    # bool is a subclass of int; True is not a coordinate.
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _parse_position(raw: object, where: str, geographic: bool,
                    c: _Collector) -> Position | None:
    if not isinstance(raw, (list, tuple)) or not 2 <= len(raw) <= 3:
        c.errors.append(f"{where}: position must be [x, y] or [x, y, z]")
        return None
    if not all(_is_number(v) and math.isfinite(v) for v in raw):
        c.errors.append(f"{where}: coordinates must be finite numbers "
                        "(no NaN/infinity/strings/booleans)")
        return None
    x, y = float(raw[0]), float(raw[1])
    if geographic and not (-180.0 <= x <= 180.0 and -90.0 <= y <= 90.0):
        c.errors.append(
            f"{where}: ({x}, {y}) outside lon/lat range -- GeoJSON order "
            "is [longitude, latitude]; check for swapped coordinates")
        return None
    c.extend_bbox(x, y)
    return (x, y)


def _parse_ring(raw: object, where: str, geographic: bool,
                max_positions: int, c: _Collector) -> Ring | None:
    if not isinstance(raw, (list, tuple)):
        c.errors.append(f"{where}: ring must be an array of positions")
        return None
    if len(raw) > max_positions:
        c.errors.append(f"{where}: ring has {len(raw)} positions, "
                        f"limit is {max_positions} (simplify the outline)")
        return None
    if len(raw) < 4:
        c.errors.append(f"{where}: linear ring needs at least 4 positions "
                        "(3 distinct vertices + closing position)")
        return None
    ring: Ring = []
    ok = True
    for i, pos in enumerate(raw):
        parsed = _parse_position(pos, f"{where}[{i}]", geographic, c)
        if parsed is None:
            ok = False
        else:
            ring.append(parsed)
    if not ok:
        return None
    c.vertex_count += len(ring)
    if ring[0] != ring[-1]:
        c.errors.append(f"{where}: ring is not closed "
                        "(first and last positions must be identical)")
        return None
    for i, (a, b) in enumerate(zip(ring, ring[1:])):
        if a == b:
            c.errors.append(f"{where}: duplicate consecutive position at index {i}")
            return None
        if geographic and abs(b[0] - a[0]) > 180.0:
            c.errors.append(f"{where}: segment jumps {abs(b[0]-a[0]):.1f} degrees "
                            "of longitude -- antimeridian-crossing polygons "
                            "must be split at +/-180")
            return None
    if len(set(ring[:-1])) < 3:
        c.errors.append(f"{where}: ring has fewer than 3 distinct vertices")
        return None
    # Self-intersection first: a bow-tie's signed area is also zero, and
    # "self-intersects" is the actionable message for the miner.
    # Non-adjacent segments must not touch at all;
    # adjacent segments must not fold back over each other (a spike).
    segs = list(zip(ring, ring[1:]))
    n = len(segs)
    for i in range(n):
        a, b = segs[i]
        for j in range(i + 1, n):
            d, e = segs[j]
            adjacent = (j == i + 1) or (i == 0 and j == n - 1)
            if adjacent:
                shared = b if j == i + 1 else a
                other1 = a if j == i + 1 else b
                other2 = e if j == i + 1 else d
                if _on_segment(other2, shared, other1) or \
                        _on_segment(other1, shared, other2):
                    c.errors.append(f"{where}: ring folds back on itself "
                                    f"near {shared} (spike)")
                    return None
            elif _segments_intersect(a, b, d, e):
                c.errors.append(f"{where}: ring self-intersects "
                                f"(segments {i} and {j})")
                return None
    if abs(ring_signed_area(ring)) <= 1e-18:
        c.errors.append(f"{where}: ring has zero area (collinear or degenerate)")
        return None
    return ring


def _check_winding(ring: Ring, is_exterior: bool, where: str,
                   strict: bool, c: _Collector) -> None:
    # RFC 7946 right-hand rule: exterior CCW (positive area), holes CW.
    area = ring_signed_area(ring)
    wrong = (area < 0) if is_exterior else (area > 0)
    if wrong:
        msg = (f"{where}: {'exterior' if is_exterior else 'hole'} ring winding "
               "violates the RFC 7946 right-hand rule")
        (c.errors if strict else c.warnings).append(msg)


def _parse_polygon(raw: object, where: str, geographic: bool,
                   max_rings: int, max_positions: int,
                   strict_winding: bool, c: _Collector) -> ParsedPolygon | None:
    if not isinstance(raw, (list, tuple)) or len(raw) == 0:
        c.errors.append(f"{where}: polygon must contain at least an exterior ring "
                        "(use an empty MultiPolygon for 'nothing found')")
        return None
    if len(raw) > max_rings:
        c.errors.append(f"{where}: polygon has {len(raw)} rings, limit is {max_rings}")
        return None
    rings: ParsedPolygon = []
    ok = True
    for i, raw_ring in enumerate(raw):
        ring = _parse_ring(raw_ring, f"{where}[{i}]", geographic,
                           max_positions, c)
        if ring is None:
            ok = False
        else:
            rings.append(ring)
            c.ring_count += 1
            _check_winding(ring, i == 0, f"{where}[{i}]", strict_winding, c)
    if not ok:
        return None
    exterior, holes = rings[0], rings[1:]
    for hi, hole in enumerate(holes, start=1):
        for vertex in hole[:-1]:
            where_pt = point_in_ring(vertex, exterior)
            if where_pt != "inside":
                c.errors.append(f"{where}[{hi}]: hole vertex {vertex} is "
                                f"{where_pt} the exterior ring")
                return None
        for hs in zip(hole, hole[1:]):
            for es in zip(exterior, exterior[1:]):
                if _segments_intersect(*hs, *es):
                    c.errors.append(f"{where}[{hi}]: hole crosses the exterior ring")
                    return None
    for i in range(len(holes)):
        for j in range(i + 1, len(holes)):
            nested = point_in_ring(holes[j][0], holes[i]) == "inside" or \
                     point_in_ring(holes[i][0], holes[j]) == "inside"
            crossing = any(_segments_intersect(*s1, *s2)
                           for s1 in zip(holes[i], holes[i][1:])
                           for s2 in zip(holes[j], holes[j][1:]))
            if nested or crossing:
                c.errors.append(f"{where}: holes {i+1} and {j+1} overlap or nest")
                return None
    return rings


def _interior_samples(polygon: ParsedPolygon) -> list[Position]:
    """Points just inside the exterior edge -- catches coincident-boundary
    overlaps that vertex/crossing tests miss (e.g. identical polygons)."""
    ring = polygon[0]
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    diag = math.hypot(max(xs) - min(xs), max(ys) - min(ys)) or 1.0
    ccw = ring_signed_area(ring) > 0
    samples = []
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        if length == 0:
            continue
        # Inward normal: left of travel if CCW, right if CW.
        nx, ny = (-dy / length, dx / length) if ccw else (dy / length, -dx / length)
        delta = min(length, diag) * 1e-6
        pt = ((x1 + x2) / 2 + nx * delta, (y1 + y2) / 2 + ny * delta)
        if _point_in_parsed_polygon(pt, polygon) == "inside":
            samples.append(pt)
    return samples


def _ring_bbox(ring: Ring) -> tuple[float, float, float, float]:
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def _bboxes_near(a: ParsedPolygon, b: ParsedPolygon) -> bool:
    """Exterior bboxes overlap with positive area (touching is not near)."""
    aminx, aminy, amaxx, amaxy = _ring_bbox(a[0])
    bminx, bminy, bmaxx, bmaxy = _ring_bbox(b[0])
    return not (amaxx <= bminx or bmaxx <= aminx
                or amaxy <= bminy or bmaxy <= aminy)


def _polygons_overlap(a: ParsedPolygon, b: ParsedPolygon,
                      samples_a: list[Position] | None = None,
                      samples_b: list[Position] | None = None) -> bool:
    """True if interiors overlap (touching boundaries are allowed)."""
    # Bbox prefilter: on a real tile most building pairs are disjoint, and
    # without this the pairwise check is quadratic in polygon count with a
    # heavy constant (segment crossings + point-in-polygon probes).
    if not _bboxes_near(a, b):
        return False
    for s1 in zip(a[0], a[0][1:]):
        for s2 in zip(b[0], b[0][1:]):
            if _segments_properly_cross(*s1, *s2):
                return True
    probes_a = list(a[0][:-1]) + (samples_a if samples_a is not None
                                   else _interior_samples(a))
    probes_b = list(b[0][:-1]) + (samples_b if samples_b is not None
                                   else _interior_samples(b))
    return (any(_point_in_parsed_polygon(p, b) == "inside" for p in probes_a)
            or any(_point_in_parsed_polygon(p, a) == "inside" for p in probes_b))


def _validate_geometry(geometry: object, *, geographic: bool,
                       strict_winding: bool, strict_topology: bool,
                       max_polygons: int, max_rings: int,
                       max_positions_per_ring: int,
                       max_total_positions: int) -> tuple[ValidationResult,
                                                           ParsedMultiPolygon]:
    c = _Collector()
    polys: ParsedMultiPolygon = []
    gtype: str | None = None
    if not isinstance(geometry, dict):
        c.errors.append("geometry must be a GeoJSON geometry object")
    else:
        gtype = geometry.get("type")
        coords = geometry.get("coordinates")
        if gtype == "Polygon":
            poly = _parse_polygon(coords, "coordinates", geographic, max_rings,
                                  max_positions_per_ring, strict_winding, c)
            if poly is not None:
                polys = [poly]
                c.polygon_count = 1
        elif gtype == "MultiPolygon":
            if not isinstance(coords, (list, tuple)):
                c.errors.append("coordinates: MultiPolygon coordinates must be an array")
            elif len(coords) == 0:
                c.warnings.append("empty MultiPolygon: no detections")
            elif len(coords) > max_polygons:
                c.errors.append(f"MultiPolygon has {len(coords)} polygons, "
                                f"limit is {max_polygons}")
            else:
                ok = True
                for i, raw_poly in enumerate(coords):
                    poly = _parse_polygon(raw_poly, f"coordinates[{i}]", geographic,
                                          max_rings, max_positions_per_ring,
                                          strict_winding, c)
                    if poly is None:
                        ok = False
                    else:
                        polys.append(poly)
                if ok:
                    c.polygon_count = len(polys)
                    samples: list[list[Position] | None] = [None] * len(polys)

                    def get_samples(k: int) -> list[Position]:
                        if samples[k] is None:
                            samples[k] = _interior_samples(polys[k])
                        return samples[k]  # type: ignore[return-value]

                    for i in range(len(polys)):
                        for j in range(i + 1, len(polys)):
                            # Interior samples are only computed for
                            # bbox-near pairs; disjoint pairs skip them.
                            near = _bboxes_near(polys[i], polys[j])
                            if near and _polygons_overlap(
                                    polys[i], polys[j],
                                    get_samples(i), get_samples(j)):
                                msg = (f"coordinates[{i}] and coordinates[{j}] "
                                       "interiors overlap (invalid MultiPolygon; "
                                       "union them or use separate features)")
                                (c.errors if strict_topology
                                 else c.warnings).append(msg)
                else:
                    polys = []
        else:
            c.errors.append(f"geometry type must be Polygon or MultiPolygon, "
                            f"got {gtype!r}")
    if c.vertex_count > max_total_positions:
        c.errors.append(f"geometry has {c.vertex_count} positions, "
                        f"limit is {max_total_positions}")
    result = ValidationResult(
        valid=not c.errors,
        errors=tuple(c.errors),
        warnings=tuple(c.warnings),
        geometry_type=gtype if isinstance(gtype, str) else None,
        polygon_count=c.polygon_count,
        ring_count=c.ring_count,
        vertex_count=c.vertex_count,
        bbox=tuple(c.bbox) if c.bbox is not None else None,  # type: ignore[arg-type]
    )
    return result, polys


def validate_geometry(geometry: object, *,
                      coordinate_system: str = "geographic",
                      strict_winding: bool = False,
                      strict_topology: bool = True,
                      max_polygons: int = 1000,
                      max_rings_per_polygon: int = 64,
                      max_positions_per_ring: int = 2000,
                      max_total_positions: int = 20000) -> ValidationResult:
    """Validate a Polygon/MultiPolygon geometry dict; never raises.

    Limits bound validator CPU: ring self-intersection is O(n^2) per ring,
    hence the per-ring cap.  Building outlines are far below these limits;
    anything hitting them is either unsimplified or hostile.
    """
    if coordinate_system not in ("geographic", "planar"):
        raise ValueError("coordinate_system must be 'geographic' or 'planar'")
    result, _ = _validate_geometry(
        geometry, geographic=coordinate_system == "geographic",
        strict_winding=strict_winding, strict_topology=strict_topology,
        max_polygons=max_polygons, max_rings=max_rings_per_polygon,
        max_positions_per_ring=max_positions_per_ring,
        max_total_positions=max_total_positions)
    return result


def assert_valid_geometry(geometry: object, **kwargs) -> ValidationResult:
    """``validate_geometry`` that raises ``GeoJSONValidationError``."""
    return validate_geometry(geometry, **kwargs).raise_if_invalid()


def _parse_geometry(geometry: object, *, coordinate_system: str = "planar",
                    strict_topology: bool = False) -> ParsedMultiPolygon:
    result, polys = _validate_geometry(
        geometry, geographic=coordinate_system == "geographic",
        strict_winding=False, strict_topology=strict_topology,
        max_polygons=1000, max_rings=64, max_positions_per_ring=2000,
        max_total_positions=20000)
    result.raise_if_invalid()
    return polys


def _extract_geometries(obj: object) -> list[dict]:
    """Geometry dicts from a geometry / Feature / FeatureCollection."""
    if not isinstance(obj, dict):
        raise GeoJSONValidationError(["expected a GeoJSON object"])
    gtype = obj.get("type")
    if gtype in ("Polygon", "MultiPolygon"):
        return [obj]
    if gtype == "Feature":
        geom = obj.get("geometry")
        return [] if geom is None else _extract_geometries(geom)
    if gtype == "FeatureCollection":
        features = obj.get("features")
        if not isinstance(features, list):
            raise GeoJSONValidationError(
                ["FeatureCollection.features must be an array"])
        out: list[dict] = []
        for feature in features:
            out.extend(_extract_geometries(feature))
        return out
    raise GeoJSONValidationError(
        [f"unsupported GeoJSON type {gtype!r}; expected Polygon, "
         "MultiPolygon, Feature or FeatureCollection"])


def validate_geojson(obj: object, **kwargs) -> ValidationResult:
    """Validate a geometry, Feature, or FeatureCollection of polygons."""
    try:
        geometries = _extract_geometries(obj)
    except GeoJSONValidationError as exc:
        return ValidationResult(valid=False, errors=exc.errors)
    if not geometries:
        return ValidationResult(valid=True,
                                warnings=("no geometry present",),
                                geometry_type=obj.get("type") if isinstance(obj, dict) else None)
    errors: list[str] = []
    warnings: list[str] = []
    polys = rings = vertices = 0
    bbox: list[float] | None = None
    for i, geom in enumerate(geometries):
        r = validate_geometry(geom, **kwargs)
        errors.extend(f"geometry {i}: {e}" for e in r.errors)
        warnings.extend(f"geometry {i}: {w}" for w in r.warnings)
        polys += r.polygon_count
        rings += r.ring_count
        vertices += r.vertex_count
        if r.bbox is not None:
            bbox = list(r.bbox) if bbox is None else [
                min(bbox[0], r.bbox[0]), min(bbox[1], r.bbox[1]),
                max(bbox[2], r.bbox[2]), max(bbox[3], r.bbox[3])]
    return ValidationResult(
        valid=not errors, errors=tuple(errors), warnings=tuple(warnings),
        geometry_type=obj.get("type") if isinstance(obj, dict) else None,
        polygon_count=polys, ring_count=rings, vertex_count=vertices,
        bbox=tuple(bbox) if bbox is not None else None)  # type: ignore[arg-type]


def geometry_bbox(geometry: object, **kwargs) -> tuple[float, float, float, float] | None:
    """(minx, miny, maxx, maxy) of a geometry/Feature/FeatureCollection."""
    return validate_geojson(geometry, **kwargs).raise_if_invalid().bbox


def normalize_winding(geometry: dict) -> dict:
    """Copy of the geometry with RFC 7946 right-hand-rule winding."""
    assert_valid_geometry(geometry, coordinate_system="planar",
                          strict_topology=False)
    out = copy.deepcopy(geometry)

    def fix(polygon: list) -> list:
        fixed = []
        for i, ring in enumerate(polygon):
            area = ring_signed_area(ring)
            want_positive = i == 0  # exterior CCW, holes CW
            if (area > 0) != want_positive:
                ring = list(reversed(ring))
            fixed.append(ring)
        return fixed

    if out["type"] == "Polygon":
        out["coordinates"] = fix(out["coordinates"])
    elif out["type"] == "MultiPolygon":
        out["coordinates"] = [fix(p) for p in out["coordinates"]]
    return out


# --------------------------------------------------------------------------
# Rasterisation + scoring
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class RasterGrid:
    """A tile raster: ``width`` x ``height`` pixels over ``bbox``.

    ``bbox`` is (minx, miny, maxx, maxy) in the same CRS/units as the
    geometry being rasterised.  Row 0 is the top (max y) row.
    """
    width: int
    height: int
    bbox: tuple[float, float, float, float]

    def __post_init__(self) -> None:
        if not (isinstance(self.width, int) and isinstance(self.height, int)
                and self.width > 0 and self.height > 0):
            raise ValueError("grid width/height must be positive integers")
        minx, miny, maxx, maxy = self.bbox
        if not all(math.isfinite(v) for v in self.bbox) or \
                not (maxx > minx and maxy > miny):
            raise ValueError("grid bbox must be finite with maxx>minx, maxy>miny")

    @property
    def pixel_width(self) -> float:
        return (self.bbox[2] - self.bbox[0]) / self.width

    @property
    def pixel_height(self) -> float:
        return (self.bbox[3] - self.bbox[1]) / self.height

    def pixel_center(self, col: int, row: int) -> Position:
        minx, _miny, _maxx, maxy = self.bbox
        return (minx + (col + 0.5) * self.pixel_width,
                maxy - (row + 0.5) * self.pixel_height)


def rasterise_geometry(obj: object, grid: RasterGrid, *,
                       supersample: int = 1,
                       coordinate_system: str = "planar") -> Mask:
    """Rasterise Polygon/MultiPolygon/Feature/FeatureCollection to a mask.

    Pixel-centre rule, boundary counts as inside; holes cut out; multiple
    polygons/features union.  Only pixels under each polygon's bbox are
    tested.  ``coordinate_system`` defaults to planar because the grid --
    not RFC 7946 -- defines the CRS here; pass ``"geographic"`` to also
    enforce lon/lat ranges when rasterising onto a lon/lat tile.
    """
    if not 1 <= supersample <= 8:
        raise ValueError("supersample must be between 1 and 8")
    polys: ParsedMultiPolygon = []
    for geom in _extract_geometries(obj):
        polys.extend(_parse_geometry(geom, coordinate_system=coordinate_system))
    mask = empty_mask(grid.height, grid.width)
    minx, miny, maxx, maxy = grid.bbox
    pw, ph = grid.pixel_width, grid.pixel_height
    for poly in polys:
        xs = [p[0] for p in poly[0]]
        ys = [p[1] for p in poly[0]]
        col0 = max(0, int(math.floor((min(xs) - minx) / pw)))
        col1 = min(grid.width - 1, int(math.floor((max(xs) - minx) / pw)))
        row0 = max(0, int(math.floor((maxy - max(ys)) / ph)))
        row1 = min(grid.height - 1, int(math.floor((maxy - min(ys)) / ph)))
        for row in range(row0, row1 + 1):
            for col in range(col0, col1 + 1):
                if mask[row][col]:
                    continue
                hits = 0
                for sy in range(supersample):
                    y = maxy - (row + (sy + 0.5) / supersample) * ph
                    for sx in range(supersample):
                        x = minx + (col + (sx + 0.5) / supersample) * pw
                        if _point_in_parsed_polygon((x, y), poly) != "outside":
                            hits += 1
                if hits * 2 >= supersample * supersample:
                    mask[row][col] = 1
    return mask


@dataclass(frozen=True)
class PolygonScore:
    iou: float
    f1: float
    tp: int
    fp: int
    fn: int
    tn: int
    predicted_pixels: int
    truth_pixels: int


def score_polygons(predicted: object, truth: object, grid: RasterGrid, *,
                   supersample: int = 1,
                   coordinate_system: str = "planar") -> PolygonScore:
    """IoU/F1 of a predicted geometry against hidden-truth geometry.

    Both sides are rasterised on the same grid, so the score is exactly the
    ``protocol.iou`` / ``protocol.f1`` of the two masks.  Both-empty scores
    1.0 (correctly reporting "nothing there"); empty-vs-nonempty scores 0.0.
    """
    pred = rasterise_geometry(predicted, grid, supersample=supersample,
                              coordinate_system=coordinate_system)
    true = rasterise_geometry(truth, grid, supersample=supersample,
                              coordinate_system=coordinate_system)
    tp = fp = fn = tn = 0
    for pred_row, true_row in zip(pred, true):
        for p, t in zip(pred_row, true_row):
            if p and t:
                tp += 1
            elif p:
                fp += 1
            elif t:
                fn += 1
            else:
                tn += 1
    union = tp + fp + fn
    iou = tp / union if union else 1.0
    denom = 2 * tp + fp + fn
    f1 = 2 * tp / denom if denom else 1.0
    return PolygonScore(iou=iou, f1=f1, tp=tp, fp=fp, fn=fn, tn=tn,
                        predicted_pixels=tp + fp, truth_pixels=tp + fn)


# --------------------------------------------------------------------------
# Miner response schema
# --------------------------------------------------------------------------

_POSITION_SCHEMA = {
    "type": "array",
    "items": {"type": "number"},
    "minItems": 2,
    "maxItems": 3,
    "description": "[longitude, latitude] (optional altitude third).",
}
_RING_SCHEMA = {
    "type": "array",
    "items": _POSITION_SCHEMA,
    "minItems": 4,
    "description": "Closed linear ring: first position repeats as last. "
                   "Closure, self-intersection and hole placement cannot be "
                   "expressed in JSON Schema and are enforced by "
                   "validate_miner_response().",
}
_POLYGON_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["type", "coordinates"],
    "properties": {
        "type": {"const": "Polygon"},
        "coordinates": {"type": "array", "minItems": 1, "items": _RING_SCHEMA},
    },
}
_MULTIPOLYGON_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["type", "coordinates"],
    "properties": {
        "type": {"const": "MultiPolygon"},
        "coordinates": {
            "type": "array",
            "description": "Empty array is the canonical 'nothing found'.",
            "items": {"type": "array", "minItems": 1, "items": _RING_SCHEMA},
        },
    },
}
_GEOMETRY_SCHEMA = {"oneOf": [_POLYGON_SCHEMA, _MULTIPOLYGON_SCHEMA]}
_TILE_ID_SCHEMA = {"type": "string", "minLength": 1, "maxLength": 128}
_CONFIDENCE_SCHEMA = {"type": "number", "minimum": 0, "maximum": 1}
_MODEL_ID_SCHEMA = {"type": "string", "minLength": 1, "maxLength": 128}

#: JSON Schema (draft 2020-12) for a miner response.  Two accepted shapes:
#: the plain envelope and an equivalent GeoJSON Feature.  The schema covers
#: structure only; semantic rules (closed rings, holes, tile-bounds overlap,
#: expected tile id) are enforced by validate_miner_response().
MINER_RESPONSE_SCHEMA: dict = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://geoground.example/schemas/miner-response.json",
    "title": "GeoGround miner response",
    "oneOf": [
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["tile_id", "geometry"],
            "properties": {
                "tile_id": _TILE_ID_SCHEMA,
                "geometry": _GEOMETRY_SCHEMA,
                "confidence": _CONFIDENCE_SCHEMA,
                "model_id": _MODEL_ID_SCHEMA,
            },
        },
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["type", "geometry", "properties"],
            "properties": {
                "type": {"const": "Feature"},
                "geometry": _GEOMETRY_SCHEMA,
                "properties": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["tile_id"],
                    "properties": {
                        "tile_id": _TILE_ID_SCHEMA,
                        "confidence": _CONFIDENCE_SCHEMA,
                        "model_id": _MODEL_ID_SCHEMA,
                    },
                },
            },
        },
    ],
}


@dataclass(frozen=True)
class MinerResponse:
    tile_id: str
    geometry: dict
    confidence: float | None = None
    model_id: str | None = None
    validation: ValidationResult | None = None


def _check_tile_id(value: object, errors: list[str]) -> str | None:
    if not isinstance(value, str) or not 1 <= len(value) <= 128:
        errors.append("tile_id must be a string of 1-128 characters")
        return None
    if any(ord(ch) < 32 for ch in value):
        errors.append("tile_id must not contain control characters")
        return None
    return value


def _check_optional_fields(fields: dict, errors: list[str]) -> tuple[float | None, str | None]:
    confidence = fields.get("confidence")
    if confidence is not None:
        if not _is_number(confidence) or not math.isfinite(confidence) \
                or not 0.0 <= float(confidence) <= 1.0:
            errors.append("confidence must be a number in [0, 1]")
            confidence = None
        else:
            confidence = float(confidence)
    model_id = fields.get("model_id")
    if model_id is not None and (not isinstance(model_id, str)
                                 or not 1 <= len(model_id) <= 128):
        errors.append("model_id must be a string of 1-128 characters")
        model_id = None
    return confidence, model_id


def validate_miner_response(response: object, *,
                            expected_tile_id: str | None = None,
                            tile_bbox: tuple[float, float, float, float] | None = None,
                            ) -> ValidationResult:
    """Validate a miner response (envelope or GeoJSON Feature); never raises.

    ``expected_tile_id`` binds the answer to the tile that was issued.
    ``tile_bbox`` is the tile's (minlon, minlat, maxlon, maxlat): a
    non-empty geometry that does not intersect it is rejected, with a
    swapped-lat/lon hint when the transposed geometry would intersect.
    Geometry must be valid lon/lat GeoJSON with non-overlapping
    MultiPolygon interiors.
    """
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(response, dict):
        return ValidationResult(valid=False,
                                errors=("response must be a JSON object",))
    if response.get("type") == "Feature":
        allowed = {"type", "geometry", "properties"}
        fields = response.get("properties")
        if not isinstance(fields, dict):
            errors.append("Feature.properties must be an object")
            fields = {}
        else:
            unknown = set(fields) - {"tile_id", "confidence", "model_id"}
            if unknown:
                errors.append(f"unknown properties: {sorted(unknown)}")
    else:
        allowed = {"tile_id", "geometry", "confidence", "model_id"}
        fields = response
    unknown = set(response) - allowed
    if unknown:
        errors.append(f"unknown top-level fields: {sorted(unknown)}")

    tile_id = _check_tile_id(fields.get("tile_id"), errors)
    if expected_tile_id is not None and tile_id is not None \
            and tile_id != expected_tile_id:
        errors.append(f"tile_id {tile_id!r} does not match issued tile "
                      f"{expected_tile_id!r}")
    _check_optional_fields(fields, errors)

    geometry = response.get("geometry")
    if geometry is None:
        errors.append("geometry is required; use an empty MultiPolygon "
                      "for 'nothing found'")
        return ValidationResult(valid=False, errors=tuple(errors),
                                warnings=tuple(warnings))
    result = validate_geometry(geometry, coordinate_system="geographic",
                               strict_topology=True)
    errors.extend(result.errors)
    warnings.extend(result.warnings)

    if tile_bbox is not None and result.valid and result.bbox is not None:
        minx, miny, maxx, maxy = result.bbox
        tminx, tminy, tmaxx, tmaxy = tile_bbox
        intersects = not (maxx < tminx or minx > tmaxx
                          or maxy < tminy or miny > tmaxy)
        if not intersects:
            swapped_intersects = not (maxy < tminx or miny > tmaxx
                                      or maxx < tminy or minx > tmaxy)
            hint = ("; coordinates look like [latitude, longitude] -- "
                    "GeoJSON order is [longitude, latitude]"
                    if swapped_intersects else "")
            errors.append(f"geometry bbox {result.bbox} does not intersect "
                          f"tile bbox {tile_bbox}{hint}")
    return ValidationResult(
        valid=not errors, errors=tuple(errors), warnings=tuple(warnings),
        geometry_type=result.geometry_type,
        polygon_count=result.polygon_count, ring_count=result.ring_count,
        vertex_count=result.vertex_count, bbox=result.bbox)


def parse_miner_response(response: object, **kwargs) -> MinerResponse:
    """Validate and unpack a miner response; raises on any error."""
    result = validate_miner_response(response, **kwargs)
    result.raise_if_invalid()
    assert isinstance(response, dict)
    fields = response["properties"] if response.get("type") == "Feature" \
        else response
    confidence, model_id = _check_optional_fields(fields, [])
    return MinerResponse(tile_id=fields["tile_id"],
                         geometry=response["geometry"],
                         confidence=confidence, model_id=model_id,
                         validation=result)


def make_miner_response(tile_id: str, geometry: dict, *,
                        confidence: float | None = None,
                        model_id: str | None = None) -> dict:
    """Build a canonical envelope response, validated before returning."""
    response: dict = {"tile_id": tile_id, "geometry": geometry}
    if confidence is not None:
        response["confidence"] = confidence
    if model_id is not None:
        response["model_id"] = model_id
    validate_miner_response(response, expected_tile_id=tile_id).raise_if_invalid()
    return response
