# Hydrogel DIW tools

Python tools that generate G-code for direct ink writing (DIW) of hydrogels on a **Hyrel System 30M**. You describe a part in a few lines of Python, set the infill direction layer by layer (or region by region), check the toolpath in an interactive preview, and export G-code for the printer.

The tools were written for printing hydrogel actuators, where the direction of the printed lines matters as much as the shape. They are built on [FullControl](https://github.com/FullControlXYZ/fullcontrol).

> [!IMPORTANT]
> The G-code is specific to the Hyrel 30M with an unheated head in position T1/T12. Don't run it on another printer without replacing the start, layer and end G-code (see [Printer setup](#printer-setup)).

## Which tool to use

| | `solid_tool.py` | `shape_tool.py` |
|---|---|---|
| How bodies are treated | Merged into one solid, then sliced | Printed separately, each with its own settings |
| Overlapping bodies | Merged and printed once | Printed twice (you get a warning) |
| Holes | Any body, anywhere, with `hole=True` | Only concentric holes, as in tubes |
| Infill angle | Per layer, and per region with a raster grid | Per layer, separately for each body |
| Flow multiplier and prime line | Yes | No |
| STL export | Yes | No |

**Start with `solid_tool.py`** for most parts. Use `shape_tool.py` when bodies in the same print need different settings, such as line width or infill density.

## Installation

The tools were developed with Python 3.12.

```bash
git clone https://github.com/arct1cf0x/hydrogel-diw-tools.git
cd hydrogel-diw-tools
pip install fullcontrol manifold3d shapely numpy plotly
```

`shape_tool.py` doesn't need `manifold3d` or `shapely`.

## Quick start

To try a tool, edit the parameters in `main()` at the top of the file and run it:

```bash
python solid_tool.py
```

You can also import it from your own script or notebook in the same folder:

```python
from solid_tool import PrintJob

job = PrintJob(
    layer_height=0.45,
    line_width=0.6,
    infill_density=1,
    layers=[1, 6], angles=[0, 90],    # 0 degrees from layer 1, 90 degrees from layer 6
)
job.add_rectangle(x=120, y=115, width=30, length=20, height=4.5)
job.add_cylinder(x=127, y=115, diameter=8, height=4.5, hole=True)

job.gcode(save_as="my_part")          # exports/my_part__<date>__<time>.gcode
job.export_stl("my_part.stl")         # exports/my_part.stl
job.preview("3d")                     # opens an interactive preview
```

Generated files go in an `exports` folder next to the tool, unless the name you give includes a folder.

## Bed coordinates

All lengths are in mm. `x` and `y` give the **center** of a body, and `z` gives the height of its **bottom** (0 = on the bed). The bed is 275 x 225 mm.

Seen from the front of the printer, the origin is at the **back right**, which is the usual X/Y picture turned 180 degrees:

```text
              back
   +-----------------------+ (0, 0)
   |                       |
   |          bed          |
   |                       |
   +-----------------------+
 (275, 225)   front

   +X runs left, +Y runs towards you
```

The previews are drawn the same way, so they match what you see at the printer.

Angles are in degrees, counterclockwise as seen from above: 0 runs left-right, 90 runs front-back, and 45 runs from front-left to back-right.

## Shapes

Both tools have the same methods for adding bodies:

| Method | Size arguments |
|---|---|
| `add_rectangle` | `width`, `length`, `height` |
| `add_cylinder` | `diameter`, `height` |
| `add_polygon_prism` | `sides`, `height`, and one of `side_length`, `diameter` or `across_flats`; optional `rotation` |
| `add_square_pyramid` | `base_side`, `height`; optional `top_side` for a flat top |
| `add_cone` | `base_diameter`, `height`; optional `top_diameter` for a flat top |
| `add_rectangular_tube` | `width`, `length`, `inner_width`, `inner_length`, `height` |
| `add_circular_tube` | `diameter`, `inner_diameter`, `height` |

All of them also take `x`, `y`, and optionally `z` and `name`. To stack a body on another, set its `z` to the top of the one below.

For other shapes, `solid_tool.py` accepts any `manifold3d` solid through `add_solid()`. `shape_tool.py` has `add_body()` and `add_tapered_body()` for custom cross-sections.

Dimensions are measured to the centerline of the outermost wall, so a printed part is about one line width larger overall than the size you enter, and holes are about one line width smaller.

### Holes in `solid_tool.py`

Bodies are combined in the order you add them. A body with `hole=True` cuts everything added **before** it, and bodies added later can fill that space again. The hole in a tube only cuts the tube itself.

## Settings

Set these when you create a `PrintJob`.

| Setting | Default | Meaning |
|---|---|---|
| `layer_height` | 0.2 | Layer height (mm) |
| `line_width` | 0.45 | Width of a printed line (mm) |
| `num_perimeters` | 3 | Number of walls around the outside and around holes |
| `infill_density` | 0.25 | 0 = no infill, 1 = fully solid |
| `fill_angle` | 45 | Infill angle (degrees) |
| `layers`, `angles` | none | Infill angle changes by layer |
| `print_speed`, `travel_speed` | 1500 | Speeds (mm/min) |
| `nozzle_temp`, `bed_temp` | off | Temperatures (°C) |

With `layers=[1, 26], angles=[0, 90]`, the infill runs at 0 degrees from layer 1 and at 90 degrees from layer 26 upwards. Layer 1 is the bottom layer.

In `shape_tool.py`, `layers` and `angles` are given to each `add_...` method instead, and count from the bottom of that body. Those methods can also override `line_width`, `num_perimeters`, `infill_density` and `fill_angle`.

`solid_tool.py` has these extra settings:

| Setting | Default | Meaning |
|---|---|---|
| `flow` | 1.0 | Multiplier on the extruded volume |
| `prime_length` | 30 | Length of the line printed before the part to get the ink flowing (mm); 0 = none |
| `prime_gap` | 5 | Distance between that line and the part (mm) |
| `grid_x`, `grid_y` | none | Raster grid cell sizes (mm) |
| `grid_origin` | centered | (x, y) of the grid's back-right corner |

### Choosing line width, layer height and flow

1. Set `line_width` to about the inner diameter of the nozzle.
2. Set `layer_height` to about 0.75 times the inner diameter.
3. Adjust `flow` on the printer: raise it if lines are thin or broken, lower it if they blob.

For example, with a 20G tip (inner diameter about 0.6 mm), the values used here are `line_width=0.6`, `layer_height=0.45` and `flow=3.4`. That flow was found by testing on one setup. Expect to tune it again for a different ink, syringe or printer.

## Different infill angles in one layer

In `solid_tool.py`, a raster grid splits the part into cells that can each have their own infill angle. Wherever you would give one angle, you can give a grid of angles instead:

```python
from solid_tool import PrintJob

job = PrintJob(
    layer_height=0.45, line_width=0.6, infill_density=1,
    grid_x=[10, 10],                  # column widths, left to right
    grid_y=[10, 10],                  # row depths, back to front
    fill_angle=[[135, 45],            # back row
                [45, 135]],           # front row
)
job.add_rectangle(x=120, y=115, width=20, length=20, height=0.45)
job.preview("2d")
```

Here the lines in each quarter of the square point towards its center. Rows and columns are listed as you see them from the front of the printer. The walls still follow the outline of the whole part, and the cells run straight up through every layer.

## Several bodies with different settings

`shape_tool.py` lets each body override the job's defaults:

```python
from shape_tool import PrintJob

job = PrintJob(layer_height=0.2, line_width=0.45)
job.add_rectangle(x=100, y=110, width=30, length=30, height=4, infill_density=1)
job.add_cylinder(x=100, y=110, z=4, diameter=20, height=4,
                 layers=[1, 11], angles=[0, 90])
job.gcode(save_as="stacked")
job.preview("3d")
```

## Preview and checks

- `job.preview("3d")` shows the layers stacked up, with a slider to step through them.
- `job.preview("2d")` shows one layer from above, with the layer below it in gray.

Walls are orange and infill is blue. Travel moves aren't drawn. Add `save_html="preview.html"` to save the preview as a file you can open in a browser.

Both tools stop with an error if the part doesn't fit on the bed, and warn about material that would be printed in midair. `solid_tool.py` also warns about holes that don't cut anything, and `shape_tool.py` about bodies that overlap. Read these messages before printing: a warning doesn't stop the G-code from being saved.

## Printer setup

The start, layer and end G-code come from the PrusaSlicer printer profile `30M-ESR_T1_Unheated`. They are stored near the top of each tool as `HYREL_START_GCODE`, `HYREL_LAYER_GCODE` and `HYREL_END_GCODE`, next to the bed size `BED_SIZE`.

Before printing, check that:

- **The Z zero is set for this print.** The start G-code homes X and Y, but not Z. Set the Z zero again for each print, because it depends on the surface you print on.
- **The head is in the right position.** The G-code selects T1.
- **The path is clear.** The bed drops 10 mm before homing, and there is no collision checking.

Extrusion is volumetric: E values are in mm³, matching the `M229 E1 D1` command in the start G-code. Heaters stay off unless you set a temperature.

## License

Copyright (C) 2026 Benjamin Barbaro

This project is licensed under the [GNU General Public License v3.0](LICENSE). You can use, change and share it, but if you distribute it or a modified version, you must provide the source code under the same license. It comes with no warranty.
