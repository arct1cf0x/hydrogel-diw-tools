"""
FullControl Solid Generator
===========================
A branch of shape_tool.py that treats the whole print as ONE part. Bodies are
combined into a real 3D solid (with manifold3d), some of them can be holes cut
into the others, and the finished solid is sliced layer by layer like a slicer
would. The infill orientation is set once for the whole part, by layer number.

Exports G-code for the Hyrel System 30M (unheated head in T1/T12), an STL of the
combined solid, and a slicer-style layer preview.

Requires: pip install fullcontrol manifold3d shapely

How it works
------------
    job = PrintJob(layer_height=0.2, line_width=0.45, fill_angle=45,
                   layers=[1, 26], angles=[0, 90])        # whole-part layer angles
    job.add_rectangle(x=100, y=100, width=60, length=40, height=5)
    job.add_cylinder(x=110, y=100, diameter=10, height=5, hole=True)   # off-center hole
    job.add_cone(x=80, y=100, z=5, base_diameter=20, height=10)
    job.gcode(save_as="my_part")
    job.preview("3d")
    job.export_stl("my_part.stl")

- x, y : center of the body on the bed (mm). The bed is 275 x 225 mm and (0, 0)
         is the homed corner. Seen from the front of the printer, Y0 is the back
         of the bed and +Y runs towards you; X0 is the RIGHT edge of the bed (the
         bed is all the way left, under the nozzle) and +X runs to the left. That
         is the usual X/Y picture turned 180 degrees, so the previews are drawn
         turned the same way: they show the bed as you see it from the front.
- z    : height of the body's bottom (mm). 0 = on the bed.
- hole : True makes the body a hole. A hole removes material from every body
         added BEFORE it. Bodies added after it are not cut, so they can fill the
         space again (for example a roof added after hollowing out a house).

Bodies are combined in the order they are added: solid bodies are merged
together (overlapping bodies are printed once, not twice), holes cut away
material. The result is sliced at the middle of each layer.

Each layer is printed island by island (each separate piece of material): its
perimeters first (outer walls, then the walls around any holes), then
rectilinear infill in whatever space the perimeters leave. Walls narrower than
the full number of perimeters get fewer loops, and the gap left between them is
filled with infill. Regions narrower than one line width (like the tip of a cone)
are skipped.

Dimensions are measured to the centerline of the outermost wall, and holes to
the centerline of the wall lining them, same as shape_tool.py.

All settings are for the whole part: layer_height, line_width, num_perimeters,
infill_density, fill_angle, and the layers / angles lists (layer 1 is the first
layer on the bed; each listed angle holds until the next listed layer).

flow is an extrusion multiplier: the volume extruded per mm of path is
line_width x layer_height x flow. Set line_width and layer_height to the real
bead size (about the nozzle ID, and ~0.75 x ID) first, then tune flow for what
the ink loses to syringe compliance, trapped air and shear thinning.

Raster grid (optional): grid_x and grid_y split the part into columns of cells
that run straight up through every layer, so each cell can have its own infill
angle. As seen from the front of the printer, grid_x lists the column widths
from LEFT to RIGHT (+X to -X) and grid_y lists the row depths from the BACK row
to the FRONT row (-Y to +Y), so a grid of angles reads the same way the part
looks on the bed and in the top-down 2D preview. The grid is centered on the
part unless grid_origin is given: the (x, y) of its lowest-X, lowest-Y corner,
which is its back-right corner. If the grid is smaller than the part, the outer
cells are extended to cover the rest.

Angles are measured counterclockwise as seen from above, from the X axis. Turning
the picture 180 degrees doesn't change a line's direction, so an angle reads the
same on the bed as in the preview: 0 runs left-right, 90 front-back, and 45 from
front-left to back-right.

With a grid, any angle (fill_angle or an entry in angles) can be either one
number for the whole layer, or a grid of angles with one row per grid_y entry
and one value per grid_x entry:

    job = PrintJob(grid_x=[10, 10, 10], grid_y=[15, 15],
                   layers=[1, 21], angles=[0, [[0, 45, 90],      # back row
                                               [90, 45, 0]]])    # front row

Perimeters still follow the part's outline; only the infill changes per cell.
Infill lines that run along a boundary between two cells stay half a line width
back from it, so neighbouring cells don't put a line in the same place.

When the part is sliced, it warns about islands with nothing underneath them
(printed in midair) and about holes that don't cut anything.
"""

import math
import os
from datetime import datetime
import fullcontrol as fc
import manifold3d as mf
import numpy as np
import shapely
import shapely.ops
from shapely.geometry import LineString, LinearRing, Polygon, Point as ShapelyPoint
from shapely.ops import unary_union


def main():
    # ------------------------- EDIT THESE PARAMETERS -------------------------
    SIDE = 20               # mm, side of the square
    # Nozzle: 20G dispensing tip (pink hub), OD 0.91 mm, ID ~0.60 mm. For DIW the
    # bead is about as wide as the nozzle ID and ~0.75 x ID tall.
    LAYER_HEIGHT = 0.45     # mm; the part is one layer thick

    # Raster grid: 2 x 2 cells of equal size. Rows of an angle grid run back to
    # front, columns left to right, as seen from the front of the printer and in
    # the 2D preview. Angles are measured counterclockwise from the X axis as
    # seen from above (45 = front-left to back-right), so each quadrant's infill lines run
    # along its diagonal, pointing at the center of the square.
    TOWARDS_CENTER = [[135, 45],    # back-left, back-right
                      [45, 135]]    # front-left, front-right

    job = PrintJob(
        layer_height=LAYER_HEIGHT,  # mm
        line_width=0.6,         # mm, ~ nozzle ID
        flow=3.4,               # extrusion multiplier; 1 = exactly line_width x layer_height.
                                # Raise if lines are thin or broken, lower if they blob.
                                # 3.4 = 2 x 1.7, found on the printer 2026-11-18.
        prime_length=30,        # mm, line printed behind the part first to get
                                # ink flowing; 0 = no prime line
        prime_gap=5,            # mm, gap between the prime line and the part
        num_perimeters=3,
        infill_density=1,       # 0 = no infill, 1 = fully solid
        fill_angle=TOWARDS_CENTER,  # degrees, used before the first listed layer
        # Infill angle for the whole part. Layer 1 is the first layer on the bed;
        # each angle holds until the next listed layer. An angle can be one number
        # for the whole layer, or a grid of angles (one per raster grid cell).
        layers=None,
        angles=None,
        grid_x=[SIDE / 2, SIDE / 2],   # mm, column widths, left to right
        grid_y=[SIDE / 2, SIDE / 2],   # mm, row depths, back to front
        grid_origin=None,            # (x, y) of the grid's back-right corner; None = centered on the part
        print_speed=1500,       # mm/min (25 mm/s, as in the PrusaSlicer profile)
        travel_speed=1500,      # mm/min
        nozzle_temp=None,       # degC for the head (T12), or None to leave the heater off
        bed_temp=None,          # degC for the bed, or None to leave the heater off
    )

    # Bodies, combined in the order they are added. x, y = center on the bed
    # (bed is 275 x 225 mm), z = height of the body's bottom (0 = on the bed).
    # hole=True cuts the body out of everything added before it.

    # Single-layer square centered at X 120, Y 115.
    X, Y = 120, 115         # mm, center of the square on the bed
    job.add_rectangle(x=X, y=Y, width=SIDE, length=SIDE, height=LAYER_HEIGHT, name="square")

    SAVE_AS = "square_quadrants"   # G-code file name (FullControl adds a timestamp)
    EXPORT_STL = None       # e.g. "square_quadrants.stl" to save the combined 3D solid
    PREVIEW = "2d"          # "3d" = stacked layers with slider, "2d" = single layer top-down, None = off
    # ---------------------------------------------------------------------

    gcode = job.gcode(save_as=SAVE_AS)
    print(f"Generated {len(gcode.splitlines())} lines of gcode")

    if EXPORT_STL:
        job.export_stl(EXPORT_STL)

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


# --------------------------- 2D cross-sections -------------------------------
# Outlines used to build the 3D bodies, centered on the origin.

CIRCLE_MAX_ERROR = 0.01   # mm, how far a circle's straight segments may stray from the true circle


def circle_segments(radius, max_error=CIRCLE_MAX_ERROR):
    if radius <= max_error:
        return 24
    return max(24, math.ceil(math.pi / math.acos(1 - max_error / radius)))


def rect_outline(width, length):
    w, l = width / 2, length / 2
    return [(-w, -l), (w, -l), (w, l), (-w, l)]


def circle_outline(diameter):
    r = diameter / 2
    n = circle_segments(r)
    return [(r * math.cos(2 * math.pi * k / n), r * math.sin(2 * math.pi * k / n))
            for k in range(n)]


def polygon_outline(sides, side_length=None, diameter=None, across_flats=None, rotation=0):
    """Regular polygon from exactly one size: side_length, diameter (vertex to
    opposite vertex) or across_flats (twice the center-to-edge distance). With
    rotation=0 one edge is flat along the bottom; rotation turns it counterclockwise."""
    if not isinstance(sides, int) or sides < 3:
        raise ValueError(f"a polygon needs a whole number of sides, at least 3; got {sides}")
    if sum(v is not None for v in (side_length, diameter, across_flats)) != 1:
        raise ValueError("give exactly one of side_length, diameter or across_flats")
    if side_length is not None:
        apothem = side_length / (2 * math.tan(math.pi / sides))
    elif diameter is not None:
        apothem = diameter / 2 * math.cos(math.pi / sides)
    else:
        apothem = across_flats / 2
    r = apothem / math.cos(math.pi / sides)
    out = []
    for k in range(sides):
        phi = math.radians(rotation - 90 + 360 * k / sides) + math.pi / sides
        out.append((r * math.cos(phi), r * math.sin(phi)))
    return out


def extrude(outline, height, top_scale=1.0):
    """3D body from a 2D outline, extruded from z = 0 to z = height. top_scale < 1
    tapers it (0 = a point at the top, for cones and pyramids)."""
    if height <= 0:
        raise ValueError(f"height must be positive, got {height}")
    return mf.Manifold.extrude(mf.CrossSection([outline]), height,
                               scale_top=(top_scale, top_scale))


# ------------------------------- bodies -------------------------------------

class Body:
    def __init__(self, name, solid, hole):
        self.name, self.solid, self.hole = name, solid, hole

    def __repr__(self):
        return f"{'hole' if self.hole else 'body'} {self.name!r}"


class PrintJob:
    """One part: bodies combined into a single solid, sliced with whole-part settings."""

    def __init__(self, layer_height=0.2, line_width=0.45, num_perimeters=3,
                 infill_density=0.25, fill_angle=45, layers=None, angles=None,
                 grid_x=None, grid_y=None, grid_origin=None,
                 print_speed=1500, travel_speed=1500, nozzle_temp=None, bed_temp=None,
                 flow=1.0, prime_length=30, prime_gap=5):
        if flow <= 0:
            raise ValueError(f"flow must be positive, got {flow}")
        if prime_length < 0 or prime_gap < 0:
            raise ValueError("prime_length and prime_gap must be 0 or higher")
        self.layer_height, self.line_width = layer_height, line_width
        self.flow = flow
        self.prime_length, self.prime_gap = prime_length, prime_gap
        self.num_perimeters, self.infill_density = num_perimeters, infill_density
        self.fill_angle, self.layers, self.angles = fill_angle, layers, angles
        self.grid = None
        if grid_x or grid_y:
            self.grid = RasterGrid(grid_x or [], grid_y or [], grid_origin)
        for value in [fill_angle] + list(angles or []):
            check_angle(value, self.grid)
        self.print_speed, self.travel_speed = print_speed, travel_speed
        self.nozzle_temp, self.bed_temp = nozzle_temp, bed_temp
        self.bodies = []
        self._cache = None
        self._steps = None

    # ---- adding bodies ----

    def add_solid(self, solid, x, y, z=0, hole=False, name=None):
        """Add any manifold3d solid. Its origin (0, 0, 0) is placed at (x, y, z)."""
        if not hole and z < 0:
            raise ValueError(f"{name}: z must be 0 or higher, got {z}")
        name = name or f"{'hole' if hole else 'body'} {len(self.bodies) + 1}"
        body = Body(name, solid.translate((x, y, z)), hole)
        self.bodies.append(body)
        self._cache = None
        self._steps = None
        return body

    def add_rectangle(self, x, y, width, length, height, z=0, hole=False, name=None):
        """Rectangular prism centered at (x, y), bottom at z."""
        return self.add_solid(extrude(rect_outline(width, length), height), x, y, z, hole,
                              name or self._name("rectangle", hole))

    def add_cylinder(self, x, y, diameter, height, z=0, hole=False, name=None):
        """Cylinder centered at (x, y), bottom at z."""
        return self.add_solid(extrude(circle_outline(diameter), height), x, y, z, hole,
                              name or self._name("cylinder", hole))

    def add_polygon_prism(self, x, y, sides, height, side_length=None, diameter=None,
                          across_flats=None, rotation=0, z=0, hole=False, name=None):
        """Right prism with a regular polygon cross-section, centered at (x, y),
        bottom at z. Give exactly one size: side_length, diameter (vertex to opposite
        vertex) or across_flats (twice the center-to-edge distance). With rotation=0
        one edge is flat along the bottom; rotation turns it counterclockwise (degrees)."""
        outline = polygon_outline(sides, side_length, diameter, across_flats, rotation)
        return self.add_solid(extrude(outline, height), x, y, z, hole,
                              name or self._name(f"{sides}-sided prism", hole))

    def add_square_pyramid(self, x, y, base_side, height, top_side=0, z=0, hole=False,
                           name=None):
        """Square pyramid centered at (x, y), bottom at z, edges along X and Y.
        top_side > 0 makes a frustum (flat top)."""
        if base_side <= 0 or top_side < 0:
            raise ValueError("base_side must be positive and top_side 0 or more")
        kind = "square frustum" if top_side > 0 else "square pyramid"
        return self.add_solid(extrude(rect_outline(base_side, base_side), height,
                                      top_side / base_side), x, y, z, hole,
                              name or self._name(kind, hole))

    def add_cone(self, x, y, base_diameter, height, top_diameter=0, z=0, hole=False,
                 name=None):
        """Right circular cone centered at (x, y), bottom at z. top_diameter > 0
        makes a frustum (flat top)."""
        if base_diameter <= 0 or top_diameter < 0:
            raise ValueError("base_diameter must be positive and top_diameter 0 or more")
        kind = "conical frustum" if top_diameter > 0 else "cone"
        return self.add_solid(extrude(circle_outline(base_diameter), height,
                                      top_diameter / base_diameter), x, y, z, hole,
                              name or self._name(kind, hole))

    def add_rectangular_tube(self, x, y, width, length, inner_width, inner_length, height,
                             z=0, name=None):
        """Rectangular tube as ONE body: its hole only cuts the tube itself, not
        other bodies."""
        outer = extrude(rect_outline(width, length), height)
        inner = extrude(rect_outline(inner_width, inner_length), height + 2).translate((0, 0, -1))
        return self.add_solid(outer - inner, x, y, z, False,
                              name or self._name("rectangular tube", False))

    def add_circular_tube(self, x, y, diameter, inner_diameter, height, z=0, name=None):
        """Circular tube as ONE body: its hole only cuts the tube itself, not
        other bodies."""
        outer = extrude(circle_outline(diameter), height)
        inner = extrude(circle_outline(inner_diameter), height + 2).translate((0, 0, -1))
        return self.add_solid(outer - inner, x, y, z, False,
                              name or self._name("circular tube", False))

    def _name(self, kind, hole):
        return f"{kind} {'hole ' if hole else ''}{len(self.bodies) + 1}"

    # ---- the combined solid ----

    def solid(self):
        """The combined 3D solid: bodies merged and holes cut, in the order added."""
        return self._compose()[0]

    def _compose(self):
        if not self.bodies:
            raise ValueError("no bodies added")
        result, warnings = mf.Manifold(), []
        for b in self.bodies:
            if b.hole:
                cut = (result ^ b.solid).volume()
                if cut < 1e-9:
                    warnings.append(f"{b.name} doesn't cut into anything added before it, "
                                    f"so it has no effect")
                result = result - b.solid
            else:
                result = result + b.solid
        if result.is_empty():
            raise ValueError("the holes remove all of the material; nothing to print")
        return result, warnings

    def export_stl(self, path):
        """Save the combined solid as a binary STL (e.g. to compare in PrusaSlicer).
        A plain file name is saved in the exports folder (see export_path)."""
        mesh = self.solid().to_mesh()
        verts = np.asarray(mesh.vert_properties, dtype=np.float64)[:, :3]
        tris = verts[np.asarray(mesh.tri_verts)]
        normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        lengths = np.linalg.norm(normals, axis=1, keepdims=True)
        normals = np.divide(normals, lengths, out=np.zeros_like(normals), where=lengths > 0)
        rec = np.zeros(len(tris), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
        rec["n"], rec["v"] = normals, tris
        path = export_path(path)
        with open(path, "wb") as f:
            f.write(b"solid_tool.py export".ljust(80, b" "))
            f.write(np.uint32(len(tris)).tobytes())
            f.write(rec.tobytes())
        print(f"saved {len(tris)} triangles to {path}")

    # ---- slicing ----

    def _slice(self):
        """Slice the solid at the middle of every layer. Returns (layers, warnings),
        where layers is a list of (layer index, shapely geometry)."""
        if self._cache is not None:
            return self._cache
        solid, warnings = self._compose()
        lh, lw = self.layer_height, self.line_width

        x0, y0, z0, x1, y1, z1 = solid.bounding_box()
        h = lw / 2
        if x0 - h < 0 or y0 - h < 0 or x1 + h > BED_SIZE[0] or y1 + h > BED_SIZE[1]:
            raise ValueError(
                f"the part spans X {x0 - h:.2f} to {x1 + h:.2f} and Y {y0 - h:.2f} to "
                f"{y1 + h:.2f} mm, outside the {BED_SIZE[0]} x {BED_SIZE[1]} mm bed")

        # layer k is printed at Z = (k + 1) * lh and sliced at its middle, (k + 0.5) * lh
        num_layers = max(0, math.ceil(z1 / lh - 0.5 - 1e-9))
        layers, floating, below = [], [], None
        for k in range(num_layers):
            section = cross_section_to_shapely(solid.slice((k + 0.5) * lh))
            if section.is_empty:
                below = None
                continue
            material = section.buffer(lw / 2, join_style="mitre", mitre_limit=10)
            if k > 0:   # layer 0 sits on the bed
                for island in polygons_of(material):
                    if below is None or island.intersection(below).area < 1e-6:
                        c = island.centroid
                        floating.append((k, c.x, c.y))
            layers.append((k, section))
            below = material
        for k, cx, cy in floating[:5]:
            warnings.append(f"layer {k + 1} (Z {(k + 1) * lh:g} mm): the island around "
                            f"X {cx:.1f}, Y {cy:.1f} has nothing underneath it, so it "
                            f"would be printed in midair")
        if len(floating) > 5:
            warnings.append(f"... and {len(floating) - 5} more islands printed in midair")
        self._cache = (layers, warnings)
        return self._cache

    def check(self):
        """Warnings about holes that cut nothing and islands printed in midair."""
        return self._slice()[1]

    # ---- output ----

    def build(self, check=True):
        """Assemble the FullControl steps for the whole part, layer by layer."""
        if self._steps is not None:
            return self._steps
        layers, warnings = self._slice()
        if not layers:
            raise ValueError("the part has no layers to print")
        if check:
            for w in warnings:
                print(f"warning: {w}")

        lh, lw = self.layer_height, self.line_width
        num_layers = layers[-1][0] + 1
        angle_per_layer = layer_angle_map(num_layers, self.fill_angle, self.layers, self.angles)
        grid = None
        if self.grid is not None:
            x0, y0, _, x1, y1, _ = self.solid().bounding_box()
            grid = self.grid.placed((x0, y0, x1, y1), note=check)
        spacing = lw / self.infill_density if self.infill_density and self.infill_density > 0 else None

        steps = [
            fc.ManualGcode(text=hyrel_start_gcode(self.nozzle_temp, self.bed_temp)),
            fc.Printer(print_speed=self.print_speed, travel_speed=self.travel_speed),
            # volumetric E (mm^3), to match M229 E1 D1 in the Hyrel start G-code
            fc.Extruder(units="mm3", relative_gcode=False),
            # E per mm of path = bead cross-section (line_width x layer_height) x flow.
            # flow only scales the extruded volume; line spacing still uses line_width.
            fc.ExtrusionGeometry(area_model="manual", area=lw * lh * self.flow),
        ]
        pos = (0.0, 0.0)       # nozzle XY; the start G-code homes X and Y
        skipped = []
        for k, section in layers:
            z = (k + 1) * lh
            # layer_num counts from 0, as PrusaSlicer's [layer_num] does
            steps.append(fc.ManualGcode(text=HYREL_LAYER_GCODE.format(
                layer_num=k, layer_height=f"{lh:g}")))
            if k == layers[0][0] and self.prime_length > 0:
                steps.extend(self._prime_line(z))
                pos = (steps[-1].x, steps[-1].y)
            islands = polygons_of(section)
            while islands:
                # print the island nearest the nozzle next
                island = min(islands, key=lambda p: p.distance(ShapelyPoint(pos)))
                islands.remove(island)
                island_steps, pos, too_thin = island_paths(
                    island, lw, self.num_perimeters, spacing, angle_per_layer[k], z, pos,
                    grid=grid)
                steps.extend(island_steps)
                if too_thin:
                    skipped.append(k)
        if skipped and check:
            ks = sorted(set(skipped))
            print(f"note: skipped islands narrower than one line width ({lw} mm) on "
                  f"{len(ks)} layer(s), between Z {(ks[0] + 1) * lh:g} and "
                  f"{(ks[-1] + 1) * lh:g} mm (e.g. the tip of a cone or pyramid)")
        steps.append(fc.ManualGcode(text=HYREL_END_GCODE))
        self._steps = steps
        return steps

    def _prime_line(self, z):
        """A straight line printed on the bed before the part, so the syringe has
        built up pressure and ink is flowing steadily when the part starts. It runs
        along +X from the part's lowest-X edge (its right edge, seen from the front),
        prime_gap mm behind the part (-Y, the side the nozzle comes from after
        homing), or in front of it (+Y) if there is no room behind. It is printed at the first
        layer's height z with the same flow as the part, and is shown in the preview."""
        x0, y0, _, x1, y1, _ = self.solid().bounding_box()
        y = y0 - self.prime_gap
        if y < 0:
            y = y1 + self.prime_gap
        if y > BED_SIZE[1]:
            raise ValueError(f"no room on the bed for the prime line {self.prime_gap} mm "
                             f"behind or in front of the part; set prime_gap lower or "
                             f"prime_length=0")
        # keep the line on the bed: shift it towards X0 if it would run off the +X edge
        start = max(0.0, min(x0, BED_SIZE[0] - self.prime_length))
        end = min(start + self.prime_length, BED_SIZE[0])
        pt = lambda x: fc.Point(x=x, y=y, z=z, color=PERIMETER_COLOR)
        # midpoint only so FullControl's preview can draw it (see island_paths)
        return [*fc.travel_to(pt(start)), pt((start + end) / 2), pt(end)]

    def gcode(self, save_as=None):
        """G-code for the whole part. Also saves it to the exports folder if save_as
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
        """Slicer-style layer preview with a slider (see preview_layers). With a
        raster grid, the cell boundaries are drawn as dashed gray lines."""
        guides = None
        if self.grid is not None:
            x0, y0, _, x1, y1, _ = self.solid().bounding_box()
            guides = self.grid.placed((x0, y0, x1, y1), note=False).guide_lines((x0, y0, x1, y1))
        return preview_layers(self.build(), mode=mode, guides=guides, **kwargs)


# ------------------------------ geometry helpers -----------------------------

def cross_section_to_shapely(cross_section):
    """manifold3d slice -> shapely geometry. Outer outlines run counterclockwise
    and holes clockwise, so XOR-ing all the outlines together gives the right
    shape, including islands inside holes."""
    geom = Polygon()
    for ring in cross_section.to_polygons():
        if len(ring) >= 3:
            geom = geom.symmetric_difference(Polygon(ring))
    return shapely.make_valid(geom) if not geom.is_valid else geom


def polygons_of(geom):
    """All the Polygons in a shapely geometry (Polygon, MultiPolygon or collection)."""
    if geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    if hasattr(geom, "geoms"):
        return [p for g in geom.geoms for p in polygons_of(g)]
    return []


def lines_of(geom):
    if geom.is_empty:
        return []
    if geom.geom_type == "LineString":
        return [geom]
    if hasattr(geom, "geoms"):
        return [l for g in geom.geoms for l in lines_of(g)]
    return []


def offset(geom, distance):
    """Grow (distance > 0) or shrink every edge by distance, keeping sharp corners."""
    if distance == 0:
        return geom
    return geom.buffer(distance, join_style="mitre", mitre_limit=10)


def opening(geom, radius):
    """Remove the parts of a region narrower than 2 * radius."""
    return offset(offset(geom, -radius), radius)


# ------------------------------ raster grid ---------------------------------

def is_angle_grid(value):
    return isinstance(value, (list, tuple))


def check_angle(value, grid):
    """Check that an angle is a number, or a grid of numbers matching the raster grid."""
    if not is_angle_grid(value):
        if not isinstance(value, (int, float)):
            raise ValueError(f"an angle must be a number or a grid of numbers, got {value!r}")
        return
    if grid is None:
        raise ValueError("a grid of angles needs grid_x and/or grid_y to define the cells")
    rows, cols = len(grid.y_sizes), len(grid.x_sizes)
    ok = (len(value) == rows and all(is_angle_grid(r) and len(r) == cols for r in value)
          and all(isinstance(a, (int, float)) for r in value for a in r))
    if not ok:
        raise ValueError(f"angle grid {value!r} should have {rows} row(s) (one per grid_y "
                         f"entry, back to front) of {cols} number(s) (one per grid_x entry, "
                         f"left to right)")


class RasterGrid:
    """Columns of cells, running straight up through the part, each with its own
    infill angle. Seen from the front of the printer, x_sizes run left to right
    (+X to -X) and y_sizes run from the back row to the front row (-Y to +Y).
    origin is the (x, y) of the grid's lowest-X, lowest-Y corner (its back-right
    corner), or None to center the grid on the part."""

    def __init__(self, x_sizes, y_sizes, origin=None):
        x_sizes, y_sizes = list(x_sizes) or [1.0], list(y_sizes) or [1.0]
        if any(v <= 0 for v in x_sizes + y_sizes):
            raise ValueError("grid_x and grid_y sizes must all be positive")
        self.x_sizes, self.y_sizes, self.origin = x_sizes, y_sizes, origin
        self.single_x = len(x_sizes) == 1
        self.single_y = len(y_sizes) == 1

    def placed(self, part_box, note=True):
        """A copy with its cut lines placed on the bed, for a part whose bounding box
        is (xmin, ymin, xmax, ymax)."""
        g = RasterGrid(self.x_sizes, self.y_sizes, self.origin)
        bx0, by0, bx1, by1 = part_box
        wx, wy = sum(self.x_sizes), sum(self.y_sizes)
        if self.origin is None:
            ox = (bx0 + bx1) / 2 - wx / 2
            oy = (by0 + by1) / 2 - wy / 2
        else:
            ox, oy = self.origin
        # internal cut positions; the outer cells extend to cover the whole part
        # columns start at the left (highest X), rows at the back (lowest Y)
        left = ox + wx
        g.x_cuts = [left - sum(self.x_sizes[:i]) for i in range(1, len(self.x_sizes))]
        g.y_cuts = [oy + sum(self.y_sizes[:i]) for i in range(1, len(self.y_sizes))]
        if note and self.origin is None:
            for axis, size, span, single in (("X", wx, bx1 - bx0, self.single_x),
                                             ("Y", wy, by1 - by0, self.single_y)):
                if not single and abs(size - span) > 1e-6:
                    print(f"note: the raster grid is {size:g} mm wide in {axis} but the part "
                          f"is {span:g} mm; the grid is centered on the part and its outer "
                          f"cells are {'extended' if size < span else 'cut short'} to fit")
        return g

    def cell_box(self, row, col, angle_deg=0, line_width=0, far=1e5):
        """The area of one cell. Outer cells reach `far` beyond the cuts. With a
        line width, edges shared with another cell are pulled in by up to half a
        line width, depending on how parallel infill lines at angle_deg are to them;
        lines are spaced to fit this smaller box, so a line running along a shared
        edge sits half a line width from it and neighbouring cells don't put a line
        in the same place. Lines crossing the edge still run up to the edge itself."""
        a = math.radians(angle_deg)
        dx, dy = abs(round(math.cos(a), 12)), abs(round(math.sin(a), 12))
        h = line_width / 2
        xs = [far] + self.x_cuts + [-far]          # left to right = +X to -X
        ys = [-far] + self.y_cuts + [far]          # back to front = -Y to +Y
        x1, x0 = xs[col], xs[col + 1]
        y0, y1 = ys[row], ys[row + 1]
        if col > 0:
            x1 -= h * dy           # vertical edge: lines along Y are parallel to it
        if col < len(xs) - 2:
            x0 += h * dy
        if row > 0:
            y0 += h * dx           # horizontal edge: lines along X are parallel to it
        if row < len(ys) - 2:
            y1 -= h * dx
        return shapely.box(x0, y0, x1, y1)

    def guide_lines(self, part_box, margin=2.0):
        """The cut lines as ((x0, y0), (x1, y1)) segments across the part, for previews."""
        bx0, by0, bx1, by1 = part_box
        lines = [((x, by0 - margin), (x, by1 + margin)) for x in self.x_cuts]
        lines += [((bx0 - margin, y), (bx1 + margin, y)) for y in self.y_cuts]
        return lines


def grid_infill(cavity, grid, angle_grid, line_width, spacing, z, pos, min_length):
    """Infill a region cell by cell, each cell at its own angle. Cells are visited
    nearest first."""
    pieces = []
    for r, row in enumerate(angle_grid):
        for c, angle in enumerate(row):
            sub = opening(cavity.intersection(grid.cell_box(r, c)), 1e-4)
            fit = opening(cavity.intersection(grid.cell_box(r, c, angle, line_width)), 1e-4)
            if not sub.is_empty and not fit.is_empty:
                pieces.append((sub, fit, angle))
    steps = []
    while pieces:
        piece = min(pieces, key=lambda p: p[0].distance(ShapelyPoint(pos)))
        pieces.remove(piece)
        sub, fit, angle = piece
        s, pos = rectilinear_infill(sub, angle, spacing, z, pos, min_length, fit_region=fit)
        steps.extend(s)
    return steps, pos


# ------------------------------ toolpaths -----------------------------------

def _path_points(coords, closed, z, start):
    """FullControl points for one perimeter path. Closed loops run counterclockwise
    and start at the vertex nearest `start`; open paths start at whichever end is
    nearer."""
    coords = list(coords)
    if closed:
        coords = coords[:-1]
        if not LinearRing(coords).is_ccw:
            coords.reverse()
        i = min(range(len(coords)), key=lambda j: (coords[j][0] - start[0]) ** 2
                + (coords[j][1] - start[1]) ** 2)
        coords = coords[i:] + coords[:i] + [coords[i]]
    else:
        if math.dist(coords[-1], start) < math.dist(coords[0], start):
            coords.reverse()
        if len(coords) == 2:
            # FullControl's 'tube' plot can't draw a 2-point path; a midpoint
            # doesn't change the G-code's geometry
            (ax, ay), (bx, by) = coords
            coords = [coords[0], ((ax + bx) / 2, (ay + by) / 2), coords[1]]
    return [fc.Point(x=cx, y=cy, z=z, color=PERIMETER_COLOR) for cx, cy in coords]


def _loop_paths(ring, keep_zone):
    """The parts of a perimeter ring that lie in keep_zone, as (coords, closed)."""
    if keep_zone.contains(ring):
        return [(list(ring.coords), True)]
    pieces = shapely.ops.linemerge(lines_of(ring.intersection(keep_zone)))
    return [(list(l.coords), l.is_closed) for l in lines_of(pieces) if l.length > 1e-3]


def island_paths(island, line_width, num_perimeters, spacing, angle_deg, z, pos,
                 min_length=1e-3, grid=None):
    """Perimeters and infill for one island of a layer. angle_deg is one number, or
    a grid of angles (one per raster grid cell). Returns (steps, new nozzle
    position, skipped) where skipped is True if the island was too thin to print."""
    lw = line_width
    r = lw / 2 - 1e-6
    if island.buffer(-r).is_empty:
        return [], pos, True

    # Perimeter loop i follows the island shrunk by i line widths. Where that
    # region is narrower than one line width, the loop would run on top of itself,
    # so it's cut there and left as an open path; infill fills the space instead.
    # "Wide enough" = within reach of a circle one line width across that fits
    # inside the region. The reach of 1.05 half-widths keeps sharp corners of 60
    # degrees or more (every shape in this tool) intact.
    outer_paths, hole_paths = [], []
    for i in range(num_perimeters):
        region = offset(island, -i * lw)
        wide = region.buffer(-r).buffer(r)     # round corners: only the wide parts
        if wide.is_empty:
            break
        keep_zone = wide.buffer(1.05 * lw / 2)
        for poly in polygons_of(region):
            outer_paths += _loop_paths(poly.exterior, keep_zone)
            for hole in poly.interiors:
                hole_paths += _loop_paths(hole, keep_zone)

    steps, bands = [], []
    for coords, closed in outer_paths + hole_paths:
        pts = _path_points(coords, closed, z, pos)
        steps.extend(fc.travel_to(pts[0]))
        steps.extend(pts[1:])
        pos = (pts[-1].x, pts[-1].y)
        line = LinearRing(coords[:-1]) if closed else LineString(coords)
        bands.append(line.buffer(lw / 2, cap_style="flat", join_style="mitre", mitre_limit=10))

    if spacing:
        # infill goes everywhere inside the island's material that the perimeters
        # don't cover; tiny slivers from rounding are removed
        cavity = offset(island, lw / 2)
        if bands:
            cavity = cavity.difference(unary_union(bands))
        cavity = opening(cavity, 1e-4)
        if not cavity.is_empty:
            if is_angle_grid(angle_deg):
                infill_steps, pos = grid_infill(cavity, grid, angle_deg, lw, spacing, z, pos,
                                                min_length)
            else:
                infill_steps, pos = rectilinear_infill(cavity, angle_deg, spacing, z, pos,
                                                       min_length)
            steps.extend(infill_steps)
    return steps, pos, False


def rectilinear_infill(region, angle_deg, spacing, z, pos, min_length=1e-3, fit_region=None):
    """Boustrophedon (back-and-forth) rectilinear infill at angle_deg, clipped to
    `region` (a shapely area, which may have holes or several parts). The lines
    are spaced to fit `fit_region` (default: region) from edge to edge."""
    fit = region if fit_region is None else fit_region
    angle = math.radians(angle_deg)
    # round away floating-point noise so e.g. cos(90 deg) is exactly 0 instead of 6e-17;
    # otherwise infill lines lying exactly on the boundary get clipped to half length
    c, s_ = round(math.cos(angle), 12), round(math.sin(angle), 12)
    dir_vec = (c, s_)
    perp_vec = (-s_, c)

    # Fit lines exactly between the region's two extremes (rather than centering them
    # with a half-spacing margin) so the outermost lines touch the perimeter walls
    # instead of leaving a gap. This adjusts the actual spacing very slightly to fit.
    coords = [xy for poly in polygons_of(fit) for xy in poly.exterior.coords]
    if not coords:
        return [], pos
    proj = [x * perp_vec[0] + y * perp_vec[1] for x, y in coords]
    along = [x * dir_vec[0] + y * dir_vec[1] for x, y in coords]
    lo, hi = min(proj), max(proj)
    a0, a1 = min(along) - 1, max(along) + 1
    span = hi - lo
    n_lines = max(1, round(span / spacing) + 1)
    offsets = [lo] if n_lines == 1 else [lo + i * span / (n_lines - 1) for i in range(n_lines)]

    # Lines lying exactly on an edge (the first and last line, usually) need a tiny
    # nudge inward or the clipping can drop them.
    nudge = 1e-9 * max(1.0, span)
    lines = []
    for i, d in enumerate(offsets):
        dd = d + nudge if i == 0 else d - nudge if i == len(offsets) - 1 else d
        px, py = dd * perp_vec[0], dd * perp_vec[1]
        scan = LineString([(px + a0 * dir_vec[0], py + a0 * dir_vec[1]),
                           (px + a1 * dir_vec[0], py + a1 * dir_vec[1])])
        pieces = []
        for seg in lines_of(region.intersection(scan)):
            (sx, sy), (ex, ey) = seg.coords[0], seg.coords[-1]
            s0 = sx * dir_vec[0] + sy * dir_vec[1]
            s1 = ex * dir_vec[0] + ey * dir_vec[1]
            if abs(s1 - s0) > min_length:
                pieces.append((min(s0, s1), max(s0, s1)))
        if pieces:
            lines.append((d, sorted(pieces)))

    steps = []
    for i, (d, pieces) in enumerate(lines):
        if i % 2 == 1:  # alternate direction each pass to minimise travel moves
            pieces = [(b, a) for a, b in reversed(pieces)]
        px, py = d * perp_vec[0], d * perp_vec[1]
        for a, b in pieces:
            pt = lambda s: fc.Point(x=px + s * dir_vec[0], y=py + s * dir_vec[1], z=z,
                                    color=INFILL_COLOR)
            steps.extend(fc.travel_to(pt(a)))
            # a midpoint is included (rather than just start+end) purely so each extrusion
            # path has 3 points - FullControl's default 'tube' plot style can't render a
            # bare 2-point straight-line path. This doesn't change the gcode's geometry.
            steps.append(pt((a + b) / 2))
            steps.append(pt(b))
            pos = (px + b * dir_vec[0], py + b * dir_vec[1])
    return steps, pos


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


def preview_layers(steps, mode="3d", line_width=4, save_html=None, guides=None):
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

    guides: optional ((x0, y0), (x1, y1)) segments drawn as dashed gray lines
    (on the bed, in 3D), e.g. raster grid boundaries.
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

    # raster grid guide lines: one trace, always visible, added last
    guide_color = "rgb(120,120,120)"
    if guides:
        gx, gy = [], []
        for (ax_, ay_), (bx_, by_) in guides:
            gx += [ax_, bx_, None]
            gy += [ay_, by_, None]
        if mode == "3d":
            fig.add_trace(go.Scatter3d(x=gx, y=gy, z=[0 if v is not None else None for v in gx],
                                       mode="lines", hoverinfo="skip", showlegend=False,
                                       line=dict(color=guide_color, width=2, dash="dash")))
        else:
            fig.add_trace(go.Scatter(x=gx, y=gy, mode="lines", hoverinfo="skip",
                                     showlegend=False,
                                     line=dict(color=guide_color, width=1.5, dash="dash")))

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
        if guides:
            vis.append(True)
            col.append(guide_color)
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
