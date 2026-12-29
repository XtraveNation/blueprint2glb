# blueprint2glb

Turn CAD files and drawings into GLB models with named parts, plus a web page that shows them and
lets another program colour, hide or spin each part.

```
CAD file or drawing  ->  spec (editable JSON)  ->  model.glb + manifest.json + index.html
```

STEP and mesh files skip the spec: their geometry is converted directly.

## Limits

- **Drawings (PNG, JPG, WEBP, PDF) are read by an AI model, which makes mistakes.** Check every
  dimension in the generated spec before you rely on the model. Values the model had to guess should
  be listed under `assumptions`, but a wrong reading may not be.
- **Drawings are sent to Anthropic's API**, which needs an API key and costs money per drawing. Do
  not use this path for drawings you may not share. All other formats are converted on your machine.
- **DXF and DWG files are treated as flat plans.** Closed outlines are extruded upwards. Loose lines,
  text and 3D solids are not converted. Export 3D CAD models as STEP instead.
- **Floor plans need `--walls` and usually a layer selection**, see [Floor plans](#floor-plans). Even
  then, curved walls and walls drawn as a single line are missed, and doors and windows are not
  modelled. Check the units too: a file header can be wrong, so compare the printed size with what
  you expect and use `--units` to override it.
- **STEP has been tried on the [NIST PMI test models](https://www.nist.gov/ctl/smart-connected-systems-division/smart-connected-manufacturing-systems-group/mbe-pmi-0)**,
  which are single machined parts, not large assemblies.
- **DWG needs an external converter**: [ODA File Converter](https://www.opendesign.com/guestfiles/oda_file_converter)
  or LibreDWG's `dwg2dxf`, on `PATH`.
- **STL, OBJ and PLY are read as Z-up.** A file saved Y-up will lie on its side.
- **Survey coordinates** far from 0,0 are recentred for DXF and DWG (the shift is printed and saved as
  `origin` in the spec). Other formats are not, and lose precision; move them near 0,0 first.
- **The viewer loads three.js from cdn.jsdelivr.net**, so the browser needs access to it.
- Models are for visualisation, not for fabrication or engineering checks.

If you have the CAD files, use them: they are quicker and more accurate than a drawing.

## Quickstart

Needs Python 3.11 or later.

```sh
git clone https://github.com/XtraveNation/blueprint2glb
cd blueprint2glb
pip install -e .

blueprint2glb convert examples/skid.spec.json -o out
python -m http.server -b 127.0.0.1 -d out
```

Open http://localhost:8000. Opening `index.html` straight from disk does not work, because browsers
block it from loading the model.

To read drawings, install the `ai` extra and set your key:

```sh
pip install -e .[ai]
export ANTHROPIC_API_KEY=...        # PowerShell: $env:ANTHROPIC_API_KEY = "..."
blueprint2glb convert drawing.pdf -o out
```

This writes `out/drawing.spec.json` before building. Check it against the drawing, correct it, then
convert the spec itself: `blueprint2glb convert out/drawing.spec.json -o out`. Set
`BLUEPRINT2GLB_MODEL` to use a different Claude model.

## Supported formats

| Input | Units | Parts |
| --- | --- | --- |
| STEP (`.step`, `.stp`) | from the file | names from the file |
| STL, PLY | mm unless `--units` is given | usually one, named after the file |
| OBJ | mm unless `--units` is given | one per object, else per group, else per material |
| GLB, glTF | metres | names from the file |
| DXF | from the file, else `--units` is required | `<layer>_<n>`, one per closed outline |
| DWG | as DXF | as DXF, after conversion |
| PNG, JPG, WEBP, PDF | read from the drawing | tags read from the drawing |
| Spec (`.json`) | `units` in the spec | `name` in the spec |

For DXF and DWG, the height of a part is the entity's thickness, else `--height` (in drawing units),
else 1 metre (2.4 metres with `--walls`). An outline inside another on the same layer, at the same level and height, becomes a
hole.

### Floor plans

Plans usually draw a wall as two parallel lines. `--walls` builds walls from those pairs and converts
nothing else, so closed footprints, notes and circles are left out. See which layers hold the walls,
then use only those:

```sh
blueprint2glb layers plan.dxf
blueprint2glb convert plan.dxf --walls --layers "*wall*" --skip-layers "*footing*" -o out
```

`--layers` and `--skip-layers` take one or more patterns, ignore case, and also work without `--walls`.
Put the input file before them.

Two lines make a wall if they are on the same layer, parallel, and 50 to 400 mm apart. Walls are 2.4 m
high unless `--height` is given (in drawing units). Walls that touch become one part, so a part can
span several rooms. What to expect:

- Curved walls, walls drawn as one line or one wide polyline, and faces on different layers are missed.
- Doors and windows become full-height gaps, with nothing above or below them. If their lines are on
  a selected layer, they may be filled in as wall instead.
- Any other parallel lines 50 to 400 mm apart become walls too: counters, stairs, footings, frames.
  Without a layer selection, expect a lot of these.
- A wall drawn with extra lines inside it, such as a cavity or finishes, can come out too thin.
- Gaps along a wall of up to 400 mm, and notches narrower than 200 mm, are filled. A corner where one
  face runs on past the wall, for example into a porch edge, can keep a small notch.
- Columns are only built if they are rectangular and at most 400 mm in one direction.

This has been tried on one real house plan. Compare the result with the drawing.

## Spec format

Coordinates are Z-up, as on a plan. The GLB is converted to metres and Y-up, as glTF requires.

```json
{
  "units": "mm",
  "parts": [
    {"name": "tank", "type": "cylinder", "center": [1000, 1000, 1250], "radius": 750, "height": 2200,
     "axis": "z", "color": "#c8d0d8"},
    {"name": "base", "type": "box", "center": [3000, 1000, 200], "size": [900, 400, 100]},
    {"name": "slab", "type": "extrude", "profile": [[0, 0], [4000, 0], [4000, 2000], [0, 2000]],
     "holes": [[[1900, 200], [2100, 200], [2100, 1800], [1900, 1800]]], "base": 0, "height": 150},
    {"name": "line", "type": "pipe", "points": [[3200, 1000, 500], [3200, 1000, 1500]], "radius": 40}
  ]
}
```

- `units`: `mm`, `cm`, `m`, `in` or `ft`. Default `m`.
- `name`: required and unique. Anything that must move or change colour needs its own part.
- `axis` (default `z`), `holes`, `base` (default 0) and `color` are optional.

## Animating parts

The GLB holds no animation. The viewer page moves and colours parts by name:

```js
await viewer.ready;
viewer.parts();                                              // all part names
viewer.setPart("tank", { color: "#d03030" });                // null restores the original colour
viewer.setPart("tank", { visible: false });
viewer.setPart("pump_motor", { spin: { rpm: 60, axis: "x" } });
viewer.setPart("pump_motor", { spin: 0 });                   // stop
```

`spin` as a plain number is rpm about the vertical axis. Axes are the viewer's: `y` is up, `x` is
the drawing's X, and `z` is the drawing's Y reversed. A part turns about the centre of its bounding
box. `setPart` returns `false` if no part has that name.

A page that embeds the viewer in an iframe can send the same thing as a message:

```js
frame.contentWindow.postMessage({ type: "setPart", name: "tank", color: "#d03030" }, "https://viewer.example.com");
```

**Allowed origins.** The viewer ignores messages unless they come from its own origin or from one
listed in `ALLOWED_ORIGINS` in `index.html`. Never add `"*"` or `"null"`: any site could then drive
the model. `convert` overwrites `index.html`, so make this edit in
`src/blueprint2glb/viewer/index.html` or redo it after each conversion.

You can also load the GLB in your own three.js or Babylon.js page. three.js changes some characters
in node names (`P-101 A` becomes `P-101_A`).

## Hosting

Copy the `.glb`, `manifest.json` and `index.html` to one folder on any web server.

**Ignition WebDev.** Not yet tested on a gateway. Add the three files to one WebDev folder under the
same names, with these content types: `model/gltf-binary`, `application/json` and `text/html`. Open
the page by its full address, since WebDev does not serve `index.html` for a folder:

```
/system/webdev/<project>/<folder>/index.html
```

Show it in Perspective with an Inline Frame. To drive it from tags, add a WebDev Python resource
named `state` that reads your tags and returns, for example,
`{"tank": {"color": "#d03030"}, "pump_motor": {"spin": 60}}`. Then add this page as `live.html` in
the same folder and point the Inline Frame at it:

```html
<!doctype html>
<style>body { margin: 0 } iframe { border: 0; width: 100vw; height: 100vh }</style>
<iframe id="frame" src="index.html"></iframe>
<script>
  frame.onload = async () => {
    const { viewer } = frame.contentWindow;
    await viewer.ready;
    setInterval(async () => {
      const state = await (await fetch("state")).json();
      for (const [name, change] of Object.entries(state)) viewer.setPart(name, change);
    }, 1000);
  };
</script>
```

Require a login on `state` if the tag values are not public.

## Development

```sh
pip install -e .[dev,ai]
ruff check && ruff format --check && pytest
python bench/score.py       # what converts correctly, and what does not yet
```

[IMPROVE.md](IMPROVE.md) describes how to work through the gaps, and [LESSONS.md](LESSONS.md) what was
learnt so far.

## License

MIT
