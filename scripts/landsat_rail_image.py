"""Align two Landsat TM acquisitions, learn a local rail appearance, and trace between endpoints."""
import json

import numpy as np
import rasterio
from rasterio.features import rasterize
from scipy import ndimage as nd
from shapely.geometry import LineString
from skimage.feature import match_template
from skimage.graph import route_through_array
from skimage.measure import ransac
from skimage.transform import AffineTransform
from sklearn.ensemble import RandomForestClassifier

from fetch_landsat_rail_pilot import BANDS, ITEM, digest, scene_path

REFERENCE = "LT05_L2SP_116029_19851106_02_T1"
PIXEL = 30


def load_scene(item):
    path = scene_path(item)
    info = json.loads(path.with_suffix(".source.json").read_text())
    if info["item"] != item or digest(path) != info["sha256"]:
        raise ValueError(f"Unexpected input for {item}")
    with rasterio.open(path) as ds:
        if ds.descriptions != BANDS or ds.crs.to_epsg() != 32652 or ds.res != (PIXEL, PIXEL):
            raise ValueError("Expected native UTM 52N surface reflectance and QA bands")
        raw = ds.read()
        transform = ds.transform
    # Landsat 4–7 QA_PIXEL: fill, dilated cloud, cloud, shadow, snow.
    # QA_RADSAT: saturation in reflective bands 1–5,7 or a dropped detector pixel.
    valid = (raw[6] & 59 == 0) & (raw[7] & 607 == 0) & (raw[:6] != 0).all(axis=0)
    bands = raw[:6].astype("float32") * np.float32(info["reflectance_mult"]) + np.float32(info["reflectance_add"])
    return bands, valid, transform


def texture(red):
    local = nd.gaussian_filter(red, 5)
    scale = np.sqrt(np.maximum(nd.gaussian_filter((red-local)**2, 5), .00005))
    return np.clip((nd.gaussian_filter(red, .75) - local) / scale, -3, 3)


def register(may, nov, may_valid, nov_valid, *, keep_native=False):
    """Map reference pixel centres to May pixel centres. Every third patch is held out."""
    first, ref = texture(may[2]), texture(nov[2])
    ties = []
    half, radius = 36, 50
    for i, y in enumerate(range(100, ref.shape[0]-100, 165)):
        for j, x in enumerate(range(100, ref.shape[1]-100, 175)):
            fy, fx = slice(y-half, y+half+1), slice(x-half, x+half+1)
            if not nov_valid[fy, fx].all():
                continue
            around = first[y-half-radius:y+half+radius+1, x-half-radius:x+half+radius+1]
            corr = match_template(around, ref[fy, fx])
            dy, dx = np.unravel_index(corr.argmax(), corr.shape)
            peak = corr[dy, dx]
            corr[max(0, dy-4):dy+5, max(0, dx-4):dx+5] = -2
            if peak < .40 or peak-corr.max() < .04 or min(dx, dy, 2*radius-dx, 2*radius-dy) == 0:
                continue
            sx, sy = x + dx - radius, y + dy - radius
            if may_valid[sy-half:sy+half+1, sx-half:sx+half+1].all():
                ties.append([x, y, sx, sy, (i+j)%3 == 0])
    ties = np.asarray(ties, dtype=float)
    if len(ties) < 12:
        raise ValueError("Too few optical patches for independent registration checks")
    test = ties[:, 4].astype(bool)
    xy, matching = ties[:, :2], ties[:, 2:4]
    model, support = ransac((xy[~test], matching[~test]), AffineTransform, min_samples=3,
                            residual_threshold=2, max_trials=200, rng=1985)
    if model is None or support.sum() < 6 or test.sum() < 4:
        raise ValueError("Insufficient registration coverage")
    # Keep the third, independently georeferenced T1 acquisition on its native
    # grid; use the patches only to measure its registration against November.
    if keep_native:
        model = AffineTransform()
    delta = matching[test] - xy[test]
    residual = np.linalg.norm(matching[test] - model(xy[test]), axis=1) * PIXEL
    stat = dict(fit_patches=int(support.sum()), validation_patches=int(test.sum()),
                alignment="native" if keep_native else "affine",
                before_median_m=round(float(np.median(np.linalg.norm(delta, axis=1))*PIXEL), 1),
                after_median_m=round(float(np.median(residual)), 1),
                after_p90_m=round(float(np.quantile(residual, .9)), 1),
                median_source_offset_pixels=np.median(delta, axis=0).tolist(),
                reference_to_source_pixel_affine=model.params.tolist())
    if keep_native:
        return may, may_valid, stat
    M = model.params
    # scipy indexes row,column; the fitted transform indexes column,row.
    matrix, offset = M[:2, :2][::-1, ::-1], M[:2, 2][::-1]
    out = np.stack([nd.affine_transform(b, matrix, offset, order=1, prefilter=False) for b in may])
    valid = nd.affine_transform(may_valid.astype("float32"), matrix, offset, order=1, prefilter=False) > .999
    return out, valid, stat


def mask(geometries, shape, transform):
    geometries = list(geometries)
    if not geometries:
        return np.zeros(shape, bool)
    return rasterize(((g, 1) for g in geometries), out_shape=shape, transform=transform,
                     all_touched=False, dtype="uint8").astype(bool)


def features(bands):
    blue, green, red, near, swir, _ = bands
    def ratio(a, b):
        return np.clip((a-b) / np.maximum(a+b, .015), -1, 1)
    lum = (red+green+blue)/3
    layers = [*bands, ratio(near, red), ratio(green, swir)]
    for image in (lum, near, swir):
        fine = nd.gaussian_filter(image, .8)
        layers.extend([fine-nd.gaussian_filter(image, 3), fine-nd.gaussian_filter(image, 7),
                       nd.gaussian_gradient_magnitude(image, 1.1)])
    return np.stack(layers, axis=-1)


def fit_scores(bands, valid, train_rail, eligible_area, road_water):
    dist = nd.distance_transform_edt(~train_rail) * PIXEL
    good = eligible_area & valid
    positive = np.flatnonzero(good & (dist <= PIXEL))
    nearby = np.flatnonzero(good & (dist >= 120) & (dist <= 500))
    hard = np.flatnonzero(good & road_water & (dist >= 120))
    if min(len(positive), len(nearby), len(hard)) < 100:
        raise ValueError("Not enough separated training samples in one of the classes")
    rng = np.random.default_rng(1985)
    def sample(options, n):
        return rng.choice(options, min(n, len(options)), replace=False)
    pos = sample(positive, 4000)
    neg = np.union1d(sample(nearby, len(pos)), sample(hard, len(pos)))
    cube = features(bands)
    flat = cube.reshape(-1, cube.shape[-1])
    idx = np.concatenate([pos, neg])
    clf = RandomForestClassifier(n_estimators=80, max_depth=9, min_samples_leaf=6,
                                 class_weight="balanced", n_jobs=4, random_state=1985)
    clf.fit(flat[idx], np.arange(len(idx)) < len(pos))
    score = np.empty(flat.shape[0], dtype="float32")
    for start in range(0, len(score), 100000):
        stop = min(start+100000, len(score))
        score[start:stop] = clf.predict_proba(flat[start:stop])[:, 1]
    score = nd.gaussian_filter(score.reshape(valid.shape), .65)
    score[~valid] = np.nan
    return score, {"train_rail_pixels": len(pos), "train_background_pixels": len(neg)}


def trace(start, end, score, grid):
    """Find a connected image-supported path using only the two endpoint locations."""
    (ca, ra), (cb, rb) = ((~grid) * p for p in (start, end))
    pad = max(50, int(np.ceil(.45*np.hypot(ca-cb, ra-rb))))
    x0, y0 = max(0, int(min(ca, cb))-pad), max(0, int(min(ra, rb))-pad)
    x1, y1 = min(score.shape[1], int(max(ca, cb))+pad+1), min(score.shape[0], int(max(ra, rb))+pad+1)
    patch = score[y0:y1, x0:x1]
    cost = np.where(np.isfinite(patch), .06 + np.exp(-3 * patch), np.inf)
    a, b = (int(ra)-y0, int(ca)-x0), (int(rb)-y0, int(cb)-x0)
    if not (np.isfinite(cost[a]) and np.isfinite(cost[b])):
        return None
    try:
        path, total = route_through_array(cost, a, b, fully_connected=True, geometric=True)
    except ValueError as e:
        if "no minimum-cost path" in str(e).lower():
            return None
        raise
    if not np.isfinite(total):
        return None
    points = [grid * (x0+c+.5, y0+r+.5) for r, c in path]
    points[0], points[-1] = start, end
    # One-pixel generalisation removes raster stair steps before measuring UTM lengths.
    return LineString(points).simplify(PIXEL, preserve_topology=False)


def samples(line):
    # Endpoints are supplied to both dates. Exclude the first/last 60 metres from comparisons.
    return np.arange(60, line.length-59, PIXEL)


def fraction_near(line, other, metres=60):
    points = samples(line)
    return float(np.mean([line.interpolate(m).distance(other) <= metres for m in points])) if len(points) else 0.


def overlap(left, right):
    return min(fraction_near(left, right), fraction_near(right, left))


def cross_support(line, score, grid):
    """At 30 m intervals compare the other date's score with four local off-line samples."""
    wins = []
    for m in samples(line):
        p = np.asarray(line.interpolate(m).coords[0])
        tangent = np.asarray(line.interpolate(m+30).coords[0])-np.asarray(line.interpolate(m-30).coords[0])
        norm = np.linalg.norm(tangent)
        if norm == 0:
            continue
        normal = np.array([-tangent[1], tangent[0]])/norm
        xy = p + np.outer([0, -240, -120, 120, 240], normal)
        cols, rows = (~grid) * (xy[:, 0], xy[:, 1])
        vals = score[np.floor(rows).astype(int), np.floor(cols).astype(int)]
        if np.isfinite(vals).all():
            wins.append(vals[0] > np.median(vals[1:]))
    return float(np.mean(wins)) if len(wins) >= 5 else 0.
