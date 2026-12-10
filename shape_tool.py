"""
FullControl Multi-Body Generator
================================
Builds layered print paths for one or more bodies placed anywhere on the bed or
stacked on each other, using the FullControl python library
(pip install fullcontrol). Exports G-code for the Hyrel System 30M (unheated head
in T1/T12) and includes a slicer-style layer preview.

Body types: rectangular prisms, cylinders, right prisms of regular polygons,
square pyramids and cones (and their frustums), rectangular tubes and circular
tubes. Any outer cross-section can be combined with any hole through
PrintJob.add_body().

The start, per-layer and end G-code come from the PrusaSlicer printer profile
"30M-ESR_T1_Unheated". Extrusion is volumetric (E in mm^3), matching the
M229 E1 D1 command in the Hyrel start G-code.

How it works
------------
Create a PrintJob with the print-wide settings, then add bodies to it:

    job = PrintJob(layer_height=0.2, line_width=0.45)
    job.add_rectangle(x=90, y=112.5, width=60, length=40, height=5)
    job.add_cylinder(x=90, y=112.5, z=5, diameter=30, height=2)   # stacked on the rectangle
    job.gcode(save_as="my_print")
    job.preview("3d")

- x, y : center of the body on the bed (mm). The bed is 275 x 225 mm and (0, 0)
         is the homed corner. Seen from the front of the printer, Y0 is the back
         of the bed and +Y runs towards you; X0 is the RIGHT edge of the bed (the
         bed is all the way left, under the nozzle) and +X runs to the left. That
         is the usual X/Y picture turned 180 degrees, so the previews are drawn
         turned the same way: they show the bed as you see it from the front.
         Angles (fill_angle, rotation) are counterclockwise as seen from above;
         turning the picture doesn't change them, so 45 runs from front-left to
         back-right on the bed and in the preview.
- z    : height of the body's bottom (mm). 0 = on the bed. To stack a body, set z
         to the top of the body below (its z + height).

Layers are printed bed-wide, like a slicer: at each Z height, every body with
material there is printed (in the order the bodies were added), then Z moves up.

Every layer of a body is an outer cross-section plus an optional hole. It gets
perimeters around the outer shape (and around the hole, for tubes), then
rectilinear infill between them. Dimensions are measured to the centerline of the
outermost wall and to the centerline of the wall lining the hole. A pyramid's
or cone's cross-section is taken at the middle of each layer.

Print-wide settings (PrintJob): layer_height, speeds, heater temperatures.
Per-body settings (defaults set on PrintJob, overridable in each add_* call):
- num_perimeters      : concentric walls around the outside (and around the hole)
- line_width          : extrusion line thickness (mm), also the perimeter spacing
- infill_density      : 0-1, fraction of solid coverage (0 = no infill)
- fill_angle          : default orientation of the infill lines, in degrees (0 = along X)
- layers / angles     : optional per-layer angle changes, e.g. layers=[1, 4, 11],
                        angles=[0, 45, 90]; each angle holds until the next listed
                        layer. Layer 1 is the body's own bottom layer.

When the job is built, it warns about bodies that overlap each other and about
stacked bodies with nothing directly underneath them.
"""

import math
import os
from datetime import datetime
import fullcontrol as fc


def main():
    # ------------------------- EDIT THESE PARAMETERS -------------------------
    job = PrintJob(
        # print-wide
        layer_height=0.2,       # mm
        print_speed=1500,       # mm/min (25 mm/s, as in the PrusaSlicer profile)
        travel_speed=1500,      # mm/min
        nozzle_temp=None,       # degC for the head (T12), or None to leave the heater off
        bed_temp=None,          # degC for the bed, or None to leave the heater off
        # defaults for every body (each add_* call can override these)
        num_perimeters=3,
        line_width=0.45,        # mm
        infill_density=0.25,    # 0 = no infill, 1 = fully solid
        fill_angle=45,          # degrees
    )

    # Bodies. x, y = center on the bed (bed is 275 x 225 mm), z = height of the
    # body's bottom (0 = on the bed). layers/angles count from each body's bottom layer.

    # Firecracker: square base, cylinder body, cone tip
    job.add_rectangle(x=85, y=112.5, width=10, length=10, height=20, name="firecracker base")
    job.add_cylinder(x=85, y=112.5, z=20, diameter=20, height=20, name="firecracker body",
                     layers=[1, 26, 51], angles=[0, 45, 90])    # infill angle changes in thirds
    job.add_cone(x=85, y=112.5, z=40, base_diameter=20, height=10, name="firecracker tip")

    # House: square tube walls, square pyramid roof
    job.add_rectangular_tube(x=190, y=112.5, width=40, length=40, inner_width=30,
                             inner_length=30, height=15, name="house walls")
    job.add_square_pyramid(x=190, y=112.5, z=15, base_side=40, height=12, name="house roof")

    SAVE_AS = "multi_body"  # G-code file name (FullControl adds a timestamp)
    PREVIEW = "3d"          # "3d" = stacked layers with slider, "2d" = single layer top-down, None = off
    # ---------------------------------------------------------------------

    gcode = job.gcode(save_as=SAVE_AS)
    print(f"Generated {len(gcode.splitlines())} lines of gcode")

    if PREVIEW:
        job.preview(mode=PREVIEW)

    # FullControl's own 3D preview (no layer slider, but shows simulated line width):
    # fc.transform(job.build(), "plot")


# ------------------------------ output folder --------------------------------
# Generated files (G-code, STL, saved previews) go in an "exports" folder next to
# this file. When the code runs in a notebook, where there is no file path, the
# folder goes next to the notebook instead.
try:
    _HERE = os.path.dirname(os.path.abspath(__file__))
except NameError:
    _HERE = os.getcwd()
EXPORT_DIR = os.path.join(_HERE, "exports")


def export_path(filename):
    """Where to save a generated file. A plain file name goes in EXPORT_DIR
    (created if needed); a name that includes a folder, or a full path, is used
    as given."""
    if os.path.isabs(filename) or os.path.dirname(filename):
        path = filename
    else:
        path = os.path.join(EXPORT_DIR, filename)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    return path


# Preview colors (RGB, 0-1). Stored on each Point's `color` field, which only
# affects previews, never the G-code.
PERIMETER_COLOR = [1.0, 0.55, 0.0]   # orange
INFILL_COLOR = [0.2, 0.5, 1.0]       # blue

# --------------------------- Hyrel 30M printer ------------------------------
# From the PrusaSlicer project's printer profile "30M-ESR_T1_Unheated".
BED_SIZE = (275, 225)            # mm, X and Y travel; (0, 0) is the homed corner
BED_CENTER = (BED_SIZE[0] / 2, BED_SIZE[1] / 2)

# {temp_control} is filled in by hyrel_start_gcode(): the two commented-out lines
# from the PrusaSlicer profile when no temperatures are set, or real heater
# commands when they are.
HYREL_START_GCODE = r"""; ///////////////   BEGIN HYREL HEADER for a 30M/ESR with an Unheated Head in T1/T12 - 2021.02.24   \\\\\\\\\\\\\\\

; GENERAL :

N14                ; set line numbers for error logging - Slic3r version
M772 S1            ; reset metrics and arm automatic reporting 
M627 X0 Y0 Z0 J-500 K5                 ; setup abort action 

M107               ; fans/UV           ; off
M106 C255          ; fans/UV           ; set to 0-255 range

G53                ; clear offsets
G21                ; units             : mm
G91                ; coordinatess      : relative
G0 Z10             ; drop bed 
G90                ; coordinates       : absolute

G28 X0 Y0          ; home, goto        : X and Y

M229 E1 D1         ; enable E-values (volumetric)

; TEMP CONTROL :

{temp_control}

T1                 ; use SECOND tool position from the left    

; \\\\\\\\\\\\\\\   END HYREL HEADER for a 30M/ESR with an Unheated Head in T1/T12 - 2021.02.24   ///////////////"""

# Runs at the start of every layer (PrusaSlicer "before layer change" G-code).
# Tells the Hyrel the layer height and runs any queued new-layer actions.
HYREL_LAYER_GCODE = """;announce new layer <{layer_num}>
;---
M756 S{layer_height}
M790 ;execute any new layer actions
;---"""

# The commands from the PrusaSlicer profile's end G-code, in order.
HYREL_END_GCODE = """; ---- Hyrel end G-code (from PrusaSlicer profile 30M-ESR_T1_Unheated) ----
M107 T100
M620 T100 E0
M104 T100 S0
M140 T90 S0
M5
G91
G0 Z10
G90
G0 Y0
G0 X0
M84
G53
M30"""


def hyrel_start_gcode(nozzle_temp=None, bed_temp=None):
    """Hyrel start G-code. Heaters stay off unless a temperature is given, in which
    case the bed and/or head (T12) heat up and wait before the tool is selected."""
    lines = []
    if bed_temp is None:
        lines.append(";M190 S[bed_temperature]          ; bed temp     : set and wait")
    else:
        lines.append(f"M190 S{bed_temp:g}                ; bed temp     : set and wait")
    if nozzle_temp is None:
        lines.append(";M109 T12 S[temperature]        ; head temp    : set and wait")
    else:
        lines.append(f"M109 T12 S{nozzle_temp:g}            ; head temp    : set and wait")
    return HYREL_START_GCODE.replace("{temp_control}", "\n".join(lines))


# ------------------------------- shapes -------------------------------------
# 2D cross-sections, each centered on the origin; a Body places them on the bed.
# A shape knows how to: offset itself, draw a perimeter loop, report its extent
# across a scan-line direction, and report where a scan line enters/exits it.

class Rect:
    def __init__(self, width, length):
        self.width, self.length = width, length

    def __repr__(self):
        return f"Rect({self.width:g} x {self.length:g})"

    def valid(self):
        return self.width > 1e-9 and self.length > 1e-9

    def min_dim(self):
        """Narrowest width across the shape."""
        return min(self.width, self.length)

    def inradius(self):
        """Shortest distance from the center to the edge."""
        return self.min_dim() / 2

    def offset(self, delta):
        """Grow (delta > 0) or shrink (delta < 0) by delta on every side."""
        return Rect(self.width + 2 * delta, self.length + 2 * delta)

    def vertices(self):
        w, l = self.width / 2, self.length / 2
        return [(-w, -l), (w, -l), (w, l), (-w, l)]

    def loop(self, cx, cy, z):
        start = fc.Point(x=cx - self.width / 2, y=cy - self.length / 2, z=z)
        return fc.rectangleXY(start, self.width, self.length)

    def extent_range(self, perp):
        """(min, max) of the shape's points measured along the direction `perp`."""
        e = abs(self.width / 2 * perp[0]) + abs(self.length / 2 * perp[1])
        return -e, e

    def bbox(self):
        """(xmin, ymin, xmax, ymax) relative to the center."""
        return -self.width / 2, -self.length / 2, self.width / 2, self.length / 2

    def contains(self, x, y):
        """True where the point (relative to the center) is inside. Works on numpy arrays."""
        return (abs(x) <= self.width / 2) & (abs(y) <= self.length / 2)

    def inside_distance(self, x, y):
        """Distance from an inside point to the nearest edge (negative if outside)."""
        return min(self.width / 2 - abs(x), self.length / 2 - abs(y))

    def chord(self, d, dir_vec, perp):
        """The scan line through d*perp, running along dir_vec, enters and exits the
        shape at distances (s_in, s_out) along dir_vec. None if it misses."""
        px, py = d * perp[0], d * perp[1]
        lo, hi = -math.inf, math.inf
        for p, v, half in ((px, dir_vec[0], self.width / 2), (py, dir_vec[1], self.length / 2)):
            if abs(v) < 1e-12:   # line parallel to this pair of edges
                if abs(p) > half + 1e-9:
                    return None
            else:
                s1, s2 = (-half - p) / v, (half - p) / v
                lo, hi = max(lo, min(s1, s2)), min(hi, max(s1, s2))
        return (lo, hi) if hi > lo else None


class Circle:
    def __init__(self, diameter):
        self.diameter = diameter

    def __repr__(self):
        return f"Circle(d={self.diameter:g})"

    @property
    def radius(self):
        return self.diameter / 2

    def valid(self):
        return self.diameter > 1e-9

    def min_dim(self):
        return self.diameter

    def inradius(self):
        return self.radius

    def offset(self, delta):
        return Circle(self.diameter + 2 * delta)

    def loop(self, cx, cy, z, max_error=0.01):
        """Circle as a polygon whose straight segments stray at most max_error (mm)
        from the true circle."""
        r = self.radius
        segments = 24
        if r > max_error:
            segments = max(24, math.ceil(math.pi / math.acos(1 - max_error / r)))
        return fc.circleXY(fc.Point(x=cx, y=cy, z=z), r, 0, segments)

    def extent_range(self, perp):
        return -self.radius, self.radius

    def bbox(self):
        r = self.radius
        return -r, -r, r, r

    def contains(self, x, y):
        return x * x + y * y <= self.radius * self.radius

    def inside_distance(self, x, y):
        return self.radius - math.hypot(x, y)

    def chord(self, d, dir_vec, perp):
        r = self.radius
        if abs(d) >= r:
            return None
        h = math.sqrt(r * r - d * d)
        return (-h, h)


class RegularPolygon:
    """Regular polygon with `sides` sides, sized by its apothem (center to the
    middle of an edge). With rotation=0, one edge sits flat along the bottom
    (parallel to X); rotation (degrees) turns it counterclockwise."""

    def __init__(self, sides, apothem, rotation=0):
        if not isinstance(sides, int) or sides < 3:
            raise ValueError(f"a polygon needs a whole number of sides, at least 3; got {sides}")
        self.sides, self.apothem, self.rotation = sides, apothem, rotation
        # outward edge normals; rounded so axis-aligned edges are exactly axis-aligned
        # (otherwise infill lines along an edge can get clipped short)
        self.normals = []
        for k in range(sides):
            phi = math.radians(rotation - 90 + 360 * k / sides)
            self.normals.append((round(math.cos(phi), 12), round(math.sin(phi), 12)))

    @classmethod
    def from_size(cls, sides, side_length=None, diameter=None, across_flats=None, rotation=0):
        """Build from exactly one size: side_length, diameter (vertex to opposite
        vertex, i.e. the circumscribed circle), or across_flats (twice the apothem;
        for odd sides this is the inscribed circle's diameter)."""
        given = [v is not None for v in (side_length, diameter, across_flats)]
        if sum(given) != 1:
            raise ValueError("give exactly one of side_length, diameter or across_flats")
        if side_length is not None:
            apothem = side_length / (2 * math.tan(math.pi / sides))
        elif diameter is not None:
            apothem = diameter / 2 * math.cos(math.pi / sides)
        else:
            apothem = across_flats / 2
        return cls(sides, apothem, rotation)

    def __repr__(self):
        return f"RegularPolygon({self.sides} sides, apothem {self.apothem:g})"

    @property
    def circumradius(self):
        return self.apothem / math.cos(math.pi / self.sides)

    def valid(self):
        return self.apothem > 1e-9

    def min_dim(self):
        return 2 * self.apothem

    def inradius(self):
        return self.apothem

    def offset(self, delta):
        """Move every edge outward (delta > 0) or inward by delta."""
        return RegularPolygon(self.sides, self.apothem + delta, self.rotation)

    def vertices(self):
        r, n = self.circumradius, self.sides
        out = []
        for k in range(n):
            phi = math.radians(self.rotation - 90 + 360 * k / n) + math.pi / n
            out.append((r * math.cos(phi), r * math.sin(phi)))
        return out

    def loop(self, cx, cy, z):
        pts = [fc.Point(x=cx + vx, y=cy + vy, z=z) for vx, vy in self.vertices()]
        return pts + [fc.Point(x=pts[0].x, y=pts[0].y, z=z)]

    def extent_range(self, perp):
        proj = [vx * perp[0] + vy * perp[1] for vx, vy in self.vertices()]
        return min(proj), max(proj)

    def bbox(self):
        v = self.vertices()
        xs, ys = [p[0] for p in v], [p[1] for p in v]
        return min(xs), min(ys), max(xs), max(ys)

    def contains(self, x, y):
        inside = True
        for nx, ny in self.normals:
            inside = inside & (nx * x + ny * y <= self.apothem + 1e-12)
        return inside

    def inside_distance(self, x, y):
        return min(self.apothem - (nx * x + ny * y) for nx, ny in self.normals)

    def chord(self, d, dir_vec, perp):
        px, py = d * perp[0], d * perp[1]
        lo, hi = -math.inf, math.inf
        for nx, ny in self.normals:
            # points P + s*dir inside this edge's half-plane: n.dir * s <= apothem - n.P
            a = nx * dir_vec[0] + ny * dir_vec[1]
            b = self.apothem - (nx * px + ny * py)
            if abs(a) < 1e-12:
                if b < -1e-9:
                    return None
            elif a > 0:
                hi = min(hi, b / a)
            else:
                lo = max(lo, b / a)
        return (lo, hi) if hi > lo else None


def min_wall(outer, hole):
    """Thinnest distance between the outer shape and a concentric hole
    (centerline to centerline). Negative or zero if the hole doesn't fit."""
    if isinstance(hole, Circle):
        return outer.inradius() - hole.radius
    # for convex shapes the thinnest point is at one of the hole's corners
    return min(outer.inside_distance(vx, vy) for vx, vy in hole.vertices())


def printable(shape, line_width):
    """A perimeter loop is only worth printing if it's at least one line width
    across; anything narrower would extrude on top of itself."""
    return shape is not None and shape.valid() and shape.min_dim() >= line_width - 1e-9


# ------------------------------ toolpaths -----------------------------------

def perimeter_loops(outer, hole, cx, cy, num_perimeters, line_width, z):
    """Concentric perimeter loops: around the outside (outermost first, stepping
    inward) and, for tubes, around the hole (hole edge first, stepping outward)."""
    steps = []
    loops = []
    for i in range(num_perimeters):
        s = outer.offset(-i * line_width)
        if not printable(s, line_width):
            break
        loops.append(s)
    if hole is not None:
        loops += [hole.offset(i * line_width) for i in range(num_perimeters)]
    for s in loops:
        loop = s.loop(cx, cy, z)
        for p in loop:
            p.color = PERIMETER_COLOR
        steps.extend(fc.travel_to(loop[0]))
        steps.extend(loop[1:])
    return steps


def rectilinear_infill(region, hole, cx, cy, angle_deg, spacing, z, min_length=1e-3):
    """Boustrophedon (back-and-forth) rectilinear infill at angle_deg, filling
    `region` minus `hole` (hole may be None). Returns FullControl steps."""
    if region is None or not region.valid() or spacing <= 0:
        return []
    angle = math.radians(angle_deg)
    # round away floating-point noise so e.g. cos(90 deg) is exactly 0 instead of 6e-17;
    # otherwise infill lines lying exactly on the boundary get clipped to half length
    c, s_ = round(math.cos(angle), 12), round(math.sin(angle), 12)
    dir_vec = (c, s_)
    perp_vec = (-s_, c)

    # Fit lines exactly between the region's two extremes (rather than centering them
    # with a half-spacing margin) so the outermost lines touch the perimeter walls
    # instead of leaving a gap. This adjusts the actual spacing very slightly to fit.
    lo, hi = region.extent_range(perp_vec)
    span = hi - lo
    n_lines = max(1, round(span / spacing) + 1)
    offsets = [lo] if n_lines == 1 else [lo + i * span / (n_lines - 1) for i in range(n_lines)]

    lines = []   # each entry: list of (s_start, s_end) segments along one scan line
    for d in offsets:
        ch = region.chord(d, dir_vec, perp_vec)
        if ch is None:
            continue
        pieces = [ch]
        if hole is not None and hole.valid():
            hc = hole.chord(d, dir_vec, perp_vec)
            if hc is not None:
                pieces = [(ch[0], min(ch[1], hc[0])), (max(ch[0], hc[1]), ch[1])]
        # drop degenerate pieces (e.g. a line that only grazes a corner or a circle)
        pieces = [(a, b) for a, b in pieces if b - a > min_length]
        if pieces:
            lines.append((d, pieces))

    steps = []
    for i, (d, pieces) in enumerate(lines):
        if i % 2 == 1:  # alternate direction each pass to minimise travel moves
            pieces = [(b, a) for a, b in reversed(pieces)]
        px, py = cx + d * perp_vec[0], cy + d * perp_vec[1]
        for a, b in pieces:
            pt = lambda s: fc.Point(x=px + s * dir_vec[0], y=py + s * dir_vec[1], z=z,
                                    color=INFILL_COLOR)
            steps.extend(fc.travel_to(pt(a)))
            # a midpoint is included (rather than just start+end) purely so each extrusion
            # path has 3 points - FullControl's default 'tube' plot style can't render a
            # bare 2-point straight-line path. This doesn't change the gcode's geometry.
            steps.append(pt((a + b) / 2))
            steps.append(pt(b))
    return steps


def layer_angle_map(num_layers, default_angle, layers=None, angles=None):
    """Return a list of infill angles, one per layer (index 0 = layer 1).
    Each entry in `layers` sets the angle from that layer onward, until the next
    listed layer. Layers before the first listed layer use default_angle."""
    layers = list(layers or [])
    angles = list(angles or [])
    if len(layers) != len(angles):
        raise ValueError(f"layers ({len(layers)} items) and angles ({len(angles)} items) "
                         f"must be the same length")
    for n in layers:
        if not isinstance(n, int) or n < 1:
            raise ValueError(f"layer numbers must be whole numbers starting from 1, got {n}")
    if len(set(layers)) != len(layers):
        raise ValueError("each layer number can only appear once in layers")
    beyond = [n for n in layers if n > num_layers]
    if beyond:
        print(f"note: layers {beyond} are above the top layer ({num_layers}) and will be ignored")

    changes = dict(zip(layers, angles))
    result, current = [], default_angle
    for n in range(1, num_layers + 1):
        current = changes.get(n, current)
        result.append(current)
    return result


# ------------------------------- bodies -------------------------------------

BODY_SETTINGS = ("num_perimeters", "line_width", "infill_density", "fill_angle",
                 "layers", "angles")


class Body:
    """One body placed on the bed, centered at (x, y) with its bottom at height z.

    `section(t)` returns the (outer, hole) cross-section at fraction t of the body's
    height (0 = bottom, 1 = top); hole may be None. Set constant=True when the
    cross-section is the same at every height (prisms, cylinders, tubes)."""

    def __init__(self, name, section, x, y, z, height, layer_height,
                 num_perimeters, line_width, infill_density, fill_angle,
                 layers=None, angles=None, constant=True):
        self.name, self.x, self.y = name, x, y
        self.line_width, self.infill_density = line_width, infill_density
        self.constant = constant

        if height <= 0:
            raise ValueError(f"{name}: height must be positive, got {height}")
        if z < 0:
            raise ValueError(f"{name}: z must be 0 or higher, got {z}")

        # which bed-wide layers this body occupies. Bed layer k (counting from 0)
        # is printed at Z = (k + 1) * layer_height.
        first_layer = round(z / layer_height)
        num_layers = max(1, round(height / layer_height))
        if abs(first_layer * layer_height - z) > 1e-9:
            print(f"note: {name}: z {z} mm isn't a multiple of layer_height {layer_height} mm; "
                  f"starting at {first_layer * layer_height:.3f} mm")
        if abs(num_layers * layer_height - height) > 1e-9:
            print(f"note: {name}: height {height} mm isn't a multiple of layer_height "
                  f"{layer_height} mm; printing {num_layers} layers = "
                  f"{num_layers * layer_height:.3f} mm")
        angle_per_layer = layer_angle_map(num_layers, fill_angle, layers, angles)

        # Prepare every layer: cross-section, perimeter count, and infill region.
        # Constant bodies share one prepared layer.
        capped = []
        cache = {}
        prepared = []
        for i in range(num_layers):
            key = 0 if constant else i
            if key not in cache:
                cache[key] = self._prepare(section((i + 0.5) / num_layers),
                                           num_perimeters, line_width, capped)
            prepared.append(cache[key])
        if capped:
            print(f"note: {name}: wall is only {min(c[0] for c in capped):.3f} mm thick; "
                  f"using {min(c[1] for c in capped)} perimeter(s) per side instead of "
                  f"{num_perimeters}{'' if constant else ' where needed'}")

        # Drop layers too narrow to print (e.g. the tip of a pyramid)
        keep = [i for i, p in enumerate(prepared) if p is not None]
        if not keep:
            raise ValueError(f"{name}: every layer is narrower than one line width "
                             f"({line_width} mm)")
        lo, hi = keep[0], keep[-1]
        if lo > 0 or hi < num_layers - 1:
            parts = []
            if lo > 0:
                parts.append(f"bottom {lo}")
            if hi < num_layers - 1:
                parts.append(f"top {num_layers - 1 - hi}")
            print(f"note: {name}: skipping the {' and '.join(parts)} layer(s), which are "
                  f"narrower than one line width ({line_width} mm)")
        self.layers = prepared[lo:hi + 1]
        self.angle_per_layer = angle_per_layer[lo:hi + 1]
        self.first_layer = first_layer + lo
        self.num_layers = len(self.layers)
        self.z = self.first_layer * layer_height
        self.height = self.num_layers * layer_height
        self.infill_spacing = (line_width / infill_density
                               if infill_density and infill_density > 0 else None)

    def _prepare(self, section, num_perimeters, line_width, capped):
        """Perimeter count and infill region for one cross-section, or None if it's
        too narrow to print."""
        outer, hole = section
        if not printable(outer, line_width):
            return None
        if hole is not None:
            wall = min_wall(outer, hole)
            if wall <= 0:
                raise ValueError(f"{self.name}: hole {hole} doesn't fit inside {outer}")
            # perimeters from both sides need (2n - 1) line widths of wall between the
            # outermost and hole-side centerlines; cap n so the two sets don't overlap
            max_per_side = max(1, math.floor((wall / line_width + 1) / 2 + 1e-9))
            if num_perimeters > max_per_side:
                capped.append((wall, max_per_side))
                num_perimeters = max_per_side
        # The innermost perimeter's centerline is inset by (n - 1) line widths, and its
        # wall has physical thickness, so the open space for infill starts half a line
        # width beyond that centerline. Same on the hole side, stepping outward.
        inset = (num_perimeters - 0.5) * line_width
        region = outer.offset(-inset)
        region_hole = hole.offset(inset) if hole is not None else None
        return outer, hole, num_perimeters, region, region_hole

    def __repr__(self):
        return f"{self.name} at ({self.x:g}, {self.y:g}, z={self.z:g})"

    @property
    def last_layer(self):
        return self.first_layer + self.num_layers - 1

    @property
    def top(self):
        return self.z + self.height

    def occupies(self, bed_layer):
        return self.first_layer <= bed_layer <= self.last_layer

    def footprint_box(self, bed_layer=None):
        """XY bounding box of the printed material at one bed layer, or over all
        layers if bed_layer is None: (xmin, ymin, xmax, ymax)."""
        if bed_layer is None:
            boxes = [self.footprint_box(self.first_layer + i)
                     for i in range(1 if self.constant else self.num_layers)]
            return (min(b[0] for b in boxes), min(b[1] for b in boxes),
                    max(b[2] for b in boxes), max(b[3] for b in boxes))
        outer = self.layers[bed_layer - self.first_layer][0]
        x0, y0, x1, y1 = outer.bbox()
        h = self.line_width / 2
        return self.x + x0 - h, self.y + y0 - h, self.x + x1 + h, self.y + y1 + h

    def material_at(self, X, Y, bed_layer):
        """True where (X, Y) on the bed is covered by this body's printed material at
        the given bed layer (outer shape plus half a line width, minus the open hole).
        Works on numpy arrays."""
        outer, hole = self.layers[bed_layer - self.first_layer][:2]
        dx, dy = X - self.x, Y - self.y
        inside = outer.offset(self.line_width / 2).contains(dx, dy)
        if hole is not None:
            open_hole = hole.offset(-self.line_width / 2)
            if open_hole.valid():
                inside &= ~open_hole.contains(dx, dy)
        return inside

    def layer_steps(self, bed_layer, layer_height):
        """FullControl steps for this body at the given bed-wide layer index."""
        z = layer_height * (bed_layer + 1)
        i = bed_layer - self.first_layer
        outer, hole, num_perimeters, region, region_hole = self.layers[i]
        steps = perimeter_loops(outer, hole, self.x, self.y, num_perimeters, self.line_width, z)
        if self.infill_spacing:
            steps += rectilinear_infill(region, region_hole, self.x, self.y,
                                        self.angle_per_layer[i], self.infill_spacing, z)
        return steps


def footprint_overlap(a, layer_a, b, layer_b, max_cells=400):
    """Approximate XY area (mm^2) where body a's material at bed layer layer_a
    overlaps body b's material at bed layer layer_b, by sampling a grid over where
    their bounding boxes meet."""
    import numpy as np
    ax0, ay0, ax1, ay1 = a.footprint_box(layer_a)
    bx0, by0, bx1, by1 = b.footprint_box(layer_b)
    x0, y0, x1, y1 = max(ax0, bx0), max(ay0, by0), min(ax1, bx1), min(ay1, by1)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    # sample finely enough to catch overlaps of about a quarter line width,
    # but cap the grid size so huge bodies stay fast
    step = max(min(a.line_width, b.line_width) / 4, (x1 - x0) / max_cells, (y1 - y0) / max_cells)
    xs = np.arange(x0 + step / 2, x1, step)
    ys = np.arange(y0 + step / 2, y1, step)
    if len(xs) == 0 or len(ys) == 0:
        return 0.0
    X, Y = np.meshgrid(xs, ys)
    both = a.material_at(X, Y, layer_a) & b.material_at(X, Y, layer_b)
    return float(both.sum()) * step * step


class PrintJob:
    """A set of bodies printed together, plus the print-wide settings."""

    def __init__(self, layer_height=0.2, print_speed=1500, travel_speed=1500,
                 nozzle_temp=None, bed_temp=None,
                 num_perimeters=3, line_width=0.45, infill_density=0.25, fill_angle=45):
        self.layer_height = layer_height
        self.print_speed, self.travel_speed = print_speed, travel_speed
        self.nozzle_temp, self.bed_temp = nozzle_temp, bed_temp
        self.defaults = dict(num_perimeters=num_perimeters, line_width=line_width,
                             infill_density=infill_density, fill_angle=fill_angle)
        self.bodies = []
        self._steps = None

    # ---- adding bodies ----

    def add_body(self, outer, hole=None, *, x, y, height, z=0, name=None, **settings):
        """Add a straight (constant cross-section) body: any outer shape (Rect,
        Circle or RegularPolygon) with an optional concentric hole of any shape.
        Per-body settings (see BODY_SETTINGS) override the job's defaults."""
        return self._add(lambda t: (outer, hole), True, x, y, z, height, name, settings)

    def add_tapered_body(self, section, *, x, y, height, z=0, name=None, **settings):
        """Add a body whose cross-section changes with height. section(t) returns
        (outer, hole) at fraction t of the height (0 = bottom, 1 = top)."""
        return self._add(section, False, x, y, z, height, name, settings)

    def _add(self, section, constant, x, y, z, height, name, settings):
        unknown = set(settings) - set(BODY_SETTINGS)
        if unknown:
            raise TypeError(f"unknown setting(s) {sorted(unknown)}; "
                            f"per-body settings are {list(BODY_SETTINGS)}")
        name = name or f"body {len(self.bodies) + 1}"
        body = Body(name, section, x, y, z, height, self.layer_height,
                    constant=constant, **{**self.defaults, **settings})
        bx0, by0, bx1, by1 = body.footprint_box()
        if bx0 < 0 or by0 < 0 or bx1 > BED_SIZE[0] or by1 > BED_SIZE[1]:
            raise ValueError(
                f"{name}: spans X {bx0:.2f} to {bx1:.2f} and Y {by0:.2f} to {by1:.2f} mm, "
                f"outside the {BED_SIZE[0]} x {BED_SIZE[1]} mm bed")
        self.bodies.append(body)
        self._steps = None
        return body

    def _name(self, settings, kind):
        settings.setdefault("name", f"{kind} {len(self.bodies) + 1}")
        return settings

    def add_rectangle(self, x, y, width, length, height, z=0, **settings):
        """Solid rectangular prism centered at (x, y), bottom at z."""
        return self.add_body(Rect(width, length), None, x=x, y=y, z=z, height=height,
                             **self._name(settings, "rectangle"))

    def add_cylinder(self, x, y, diameter, height, z=0, **settings):
        """Solid cylinder centered at (x, y), bottom at z."""
        return self.add_body(Circle(diameter), None, x=x, y=y, z=z, height=height,
                             **self._name(settings, "cylinder"))

    def add_polygon_prism(self, x, y, sides, height, side_length=None, diameter=None,
                          across_flats=None, rotation=0, z=0, **settings):
        """Solid right prism with a regular polygon cross-section, centered at (x, y),
        bottom at z. Give exactly one size: side_length, diameter (vertex to opposite
        vertex) or across_flats (twice the center-to-edge distance). With rotation=0
        one edge is flat along the bottom; rotation turns it counterclockwise (degrees)."""
        shape = RegularPolygon.from_size(sides, side_length, diameter, across_flats, rotation)
        return self.add_body(shape, None, x=x, y=y, z=z, height=height,
                             **self._name(settings, f"{sides}-sided prism"))

    def add_square_pyramid(self, x, y, base_side, height, top_side=0, z=0, **settings):
        """Square pyramid centered at (x, y), bottom at z, edges along X and Y.
        top_side > 0 makes a frustum (flat top). Layers near the tip that are
        narrower than one line width are skipped."""
        if base_side <= 0 or top_side < 0:
            raise ValueError("base_side must be positive and top_side 0 or more")

        def section(t):
            s = base_side + (top_side - base_side) * t
            return Rect(s, s), None
        kind = "square frustum" if top_side > 0 else "square pyramid"
        return self.add_tapered_body(section, x=x, y=y, z=z, height=height,
                                     **self._name(settings, kind))

    def add_cone(self, x, y, base_diameter, height, top_diameter=0, z=0, **settings):
        """Right circular cone centered at (x, y), bottom at z. top_diameter > 0 makes
        a frustum (flat top). Layers near the tip that are narrower than one line
        width are skipped."""
        if base_diameter <= 0 or top_diameter < 0:
            raise ValueError("base_diameter must be positive and top_diameter 0 or more")

        def section(t):
            return Circle(base_diameter + (top_diameter - base_diameter) * t), None
        kind = "conical frustum" if top_diameter > 0 else "cone"
        return self.add_tapered_body(section, x=x, y=y, z=z, height=height,
                                     **self._name(settings, kind))

    def add_rectangular_tube(self, x, y, width, length, inner_width, inner_length, height,
                             z=0, **settings):
        """Rectangle with a rectangular hole, centered at (x, y), bottom at z."""
        return self.add_body(Rect(width, length), Rect(inner_width, inner_length),
                             x=x, y=y, z=z, height=height,
                             **self._name(settings, "rectangular tube"))

    def add_circular_tube(self, x, y, diameter, inner_diameter, height, z=0, **settings):
        """Cylinder with a circular hole, centered at (x, y), bottom at z."""
        return self.add_body(Circle(diameter), Circle(inner_diameter),
                             x=x, y=y, z=z, height=height,
                             **self._name(settings, "circular tube"))

    # ---- checks ----

    def check(self):
        """Return warnings about overlapping bodies and stacked bodies with
        nothing directly underneath them."""
        warnings = []
        lh = self.layer_height
        for i, a in enumerate(self.bodies):
            for b in self.bodies[i + 1:]:
                shared = range(max(a.first_layer, b.first_layer),
                               min(a.last_layer, b.last_layer) + 1)
                if not shared:
                    continue
                # straight bodies look the same on every layer, so one check covers
                # them; anything tapered is checked layer by layer
                to_check = [shared[0]] if (a.constant and b.constant) else shared
                hits = [(k, footprint_overlap(a, k, b, k)) for k in to_check]
                hits = [(k, area) for k, area in hits if area > 0]
                if hits:
                    if a.constant and b.constant:
                        z_lo, z_hi = shared[0] * lh, (shared[-1] + 1) * lh
                    else:
                        z_lo, z_hi = hits[0][0] * lh, (hits[-1][0] + 1) * lh
                    area = max(h[1] for h in hits)
                    warnings.append(
                        f"{a.name} and {b.name} overlap between Z {z_lo:g} and {z_hi:g} mm "
                        f"(up to about {area:.1f} mm^2 in XY); the overlap would be printed twice")
        for b in self.bodies:
            k = b.first_layer
            if k == 0:
                continue
            # supported if some body has material in the layer just below this
            # body's first layer, directly under it
            below = [a for a in self.bodies
                     if a is not b and a.occupies(k - 1) and footprint_overlap(a, k - 1, b, k) > 0]
            if not below:
                warnings.append(f"{b.name} starts at Z {b.z:g} mm with no body directly "
                                f"underneath it, so it would be printed in midair")
        return warnings

    # ---- output ----

    def build(self, check=True):
        """Assemble the FullControl steps for all bodies, layer by layer."""
        if not self.bodies:
            raise ValueError("no bodies added")
        if self._steps is not None:
            return self._steps
        if check:
            for w in self.check():
                print(f"warning: {w}")

        lh = self.layer_height
        steps = [
            fc.ManualGcode(text=hyrel_start_gcode(self.nozzle_temp, self.bed_temp)),
            fc.Printer(print_speed=self.print_speed, travel_speed=self.travel_speed),
            # volumetric E (mm^3), to match M229 E1 D1 in the Hyrel start G-code
            fc.Extruder(units="mm3", relative_gcode=False),
        ]
        current_width = None
        top_layer = max(b.last_layer for b in self.bodies)
        for layer in range(top_layer + 1):
            active = [b for b in self.bodies if b.occupies(layer)]
            if not active:
                continue
            # layer_num counts from 0, as PrusaSlicer's [layer_num] does
            steps.append(fc.ManualGcode(text=HYREL_LAYER_GCODE.format(
                layer_num=layer, layer_height=f"{lh:g}")))
            for b in active:
                if b.line_width != current_width:
                    steps.append(fc.ExtrusionGeometry(area_model="rectangle",
                                                      width=b.line_width, height=lh))
                    current_width = b.line_width
                steps.extend(b.layer_steps(layer, lh))
        steps.append(fc.ManualGcode(text=HYREL_END_GCODE))
        self._steps = steps
        return steps

    def gcode(self, save_as=None):
        """G-code for the whole job. Also saves it to the exports folder if save_as
        is given (see export_path); a timestamp is added to the name."""
        path = None
        if save_as:
            # same timestamped name FullControl would use, but in the exports folder
            path = export_path(save_as + datetime.now().strftime("__%d-%m-%Y__%H-%M-%S"))
        controls = fc.GcodeControls(
            # "custom" adds no heating or setup commands of its own; all printer
            # setup comes from the Hyrel start G-code inside the steps.
            printer_name="custom",
            save_as=path,
            include_date=False,
            initialization_data={"primer": "no_primer",
                                 "print_speed": self.print_speed,
                                 "travel_speed": self.travel_speed},
        )
        gcode = fc.transform(self.build(), "gcode", controls, show_tips=False)
        if path:
            print(f"saved G-code to {path}.gcode")
        return gcode

    def preview(self, mode="3d", **kwargs):
        """Slicer-style layer preview with a slider (see preview_layers)."""
        return preview_layers(self.build(), mode=mode, **kwargs)


# ------------------------------- preview ------------------------------------

def _layers_from_steps(steps):
    """Walk the FullControl steps and collect the extruding moves, grouped by layer.
    Returns a sorted list of (z, polylines), where each polyline is (xs, ys, color)."""
    layers = {}
    extruding = False
    last = None          # last known (x, y, z)
    current = None       # polyline being built
    for step in steps:
        if isinstance(step, fc.Extruder) and step.on is not None:
            extruding = step.on
            if not extruding:
                current = None
        elif isinstance(step, fc.Point):
            x = step.x if step.x is not None else last[0]
            y = step.y if step.y is not None else last[1]
            z = step.z if step.z is not None else last[2]
            if extruding and last is not None:
                color = tuple(step.color) if step.color else (0.5, 0.5, 0.5)
                if current is None or current[2] != color or current[3] != round(z, 6):
                    current = ([last[0]], [last[1]], color, round(z, 6))
                    layers.setdefault(round(z, 6), []).append(current)
                current[0].append(x)
                current[1].append(y)
            last = (x, y, z)
    return [(z, [(xs, ys, c) for xs, ys, c, _ in layers[z]]) for z in sorted(layers)]


def _rgb(color, fade=0.0):
    """Plotly color string, optionally blended toward white by `fade` (0-1)."""
    r, g, b = (c + (1 - c) * fade for c in color)
    return f"rgb({int(r * 255)},{int(g * 255)},{int(b * 255)})"


def _merged_xyz(polylines, z=None):
    """Join several polylines into one trace's coordinates, split with None gaps.
    Returns a dict of color -> (xs, ys, zs)."""
    out = {}
    for xs, ys, color, pz in polylines:
        X, Y, Z = out.setdefault(color, ([], [], []))
        X.extend(xs + [None])
        Y.extend(ys + [None])
        Z.extend([pz] * len(xs) + [None])
    return out


def preview_layers(steps, mode="3d", line_width=4, save_html=None):
    """Slicer-style layer preview with a slider.

    mode="3d": all layers up to the selected one are drawn in 3D. The selected
               layer is in full color, the layers below it are faded.
    mode="2d": top-down view of only the selected layer, with the layer below it
               shown in light gray for reference.

    Perimeters and infill are colored using PERIMETER_COLOR and INFILL_COLOR.
    Travel moves are not drawn. Pass save_html="file.html" to also save the
    preview as a standalone file you can open in a browser (in the exports
    folder, see export_path).

    Each layer's lines are stored once; the slider only changes which layers are
    visible and how they are colored, so tall parts stay fast.
    """
    import plotly.graph_objects as go

    layers = _layers_from_steps(steps)
    if not layers:
        raise ValueError("no extruding moves found in steps")
    colors = [tuple(PERIMETER_COLOR), tuple(INFILL_COLOR)]
    gray = "rgb(210,210,210)"
    n = len(layers)

    # fixed axis ranges so the view doesn't jump around when moving the slider
    all_x = [x for _, pls in layers for xs, _, _ in pls for x in xs]
    all_y = [y for _, pls in layers for _, ys, _ in pls for y in ys]
    pad = 0.05 * max(max(all_x) - min(all_x), max(all_y) - min(all_y), 1)
    xr = [min(all_x) - pad, max(all_x) + pad]
    yr = [min(all_y) - pad, max(all_y) + pad]

    # one trace per layer per color: trace_info[i] = (layer index, color)
    fig = go.Figure()
    trace_info = []
    for k, (z, pls) in enumerate(layers):
        merged = _merged_xyz([(xs, ys, c, z) for xs, ys, c in pls])
        for c in colors:
            X, Y, Z = merged.get(c, ([], [], []))
            if not X:
                continue
            if mode == "3d":
                fig.add_trace(go.Scatter3d(x=X, y=Y, z=Z, mode="lines", hoverinfo="skip",
                                           showlegend=False, visible=False,
                                           line=dict(color=_rgb(c), width=line_width)))
            else:
                fig.add_trace(go.Scatter(x=X, y=Y, mode="lines", hoverinfo="skip",
                                         showlegend=False, visible=False,
                                         line=dict(color=_rgb(c), width=line_width)))
            trace_info.append((k, c))

    def state(k):
        """visible flags and line colors of every trace when layer k is selected"""
        vis, col = [], []
        for layer, c in trace_info:
            if mode == "3d":
                vis.append(layer <= k)
                col.append(_rgb(c) if layer == k else _rgb(c, 0.6))
            else:
                vis.append(layer in (k, k - 1))
                col.append(_rgb(c) if layer == k else gray)
        return vis, col

    def title(k):
        return f"Layer {k + 1} of {n}   (Z = {layers[k][0]:.3f} mm)"

    start = n - 1
    vis, col = state(start)
    for trace, v, c in zip(fig.data, vis, col):
        trace.visible, trace.line.color = v, c

    steps_ = []
    for k in range(n):
        vis, col = state(k)
        steps_.append(dict(label=str(k + 1), method="update",
                           args=[{"visible": vis, "line.color": col}, {"title.text": title(k)}]))
    fig.update_layout(
        title_text=title(start),
        height=700,
        margin=dict(l=10, r=10, t=50, b=10),
        sliders=[dict(active=start, currentvalue=dict(prefix="Layer: "),
                      pad=dict(t=30), steps=steps_)],
    )
    if mode == "3d":
        zmax = layers[-1][0]
        ax = [(xr[1] - xr[0]), (yr[1] - yr[0]), zmax * 1.05]
        m = max(ax)
        fig.update_layout(scene=dict(
            xaxis=dict(range=xr, title="X (mm)"),
            yaxis=dict(range=yr, title="Y (mm)"),
            zaxis=dict(range=[0, zmax * 1.05], title="Z (mm)"),
            aspectmode="manual",
            aspectratio=dict(x=ax[0] / m, y=ax[1] / m, z=ax[2] / m),
            # start looking from the front of the printer (+Y side), from above,
            # so +X is on the left as on the real bed
            camera=dict(eye=dict(x=0, y=1.6, z=1.2)),
        ))
    else:
        # both axes reversed: the back of the bed (Y0) at the top and X0 on the
        # right, as the bed looks from the front of the printer
        fig.update_layout(
            xaxis=dict(range=xr[::-1], title="X (mm)  ← +X"),
            yaxis=dict(range=yr[::-1], title="Y (mm)   back (Y0) at top",
                       scaleanchor="x", scaleratio=1),
            plot_bgcolor="white",
        )

    if save_html:
        path = export_path(save_html)
        fig.write_html(path)
        print(f"saved preview to {path}")
    fig.show()
    return fig


if __name__ == "__main__":
    main()
