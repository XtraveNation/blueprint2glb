# Lessons

One dated line for each thing learnt, with the evidence. Newest last. See [IMPROVE.md](IMPROVE.md).

- 2026-12-29: glTF colours are linear, not sRGB, so `#rrggbb` must be converted or it looks washed out.
  Evidence: `_linear` in `spec.py`.
- 2026-12-29: A mesh without a material shows as bare metal, almost black, in glTF viewers. Evidence:
  `_named_scene` in `mesh.py` adds one.
- 2026-12-29: STEP readers name unnamed parts `=>[0:1:1:2]`. Evidence:
  `test_step_reader_placeholder_names_become_file_names`; the NIST part in `bench/public.py`.
- 2026-12-29: cascadio cannot open non-ASCII paths on Windows, so STEP files are passed as bytes.
  Evidence: `test_step_units_axis_and_names`, `path-accented-step`.
- 2026-12-29: The units in a DXF header can be wrong. Evidence: `floorplan.dxf` in `bench/public.py`
  says mm, but its dimensions and door sizes are in inches.
- 2026-12-29: GLB stores 32-bit coordinates. 6000 km from the origin they are 0.5 m apart, so a 0.2 m
  box goes flat, without a warning. A far away placement is safe, far away corners are not. Evidence:
  `step-survey-placement` passes; `step-`, `obj-` and `ply-survey-coordinates` fail.
- 2026-12-29: OBJ files may count vertices backwards from the latest one. trimesh counts from the end
  of the file, so all objects land on the last one, without a warning. Evidence:
  `obj-relative-indices`.
- 2026-12-29: An error that names the file can still be useless: a cut-off STL reports a missing Python
  module. Evidence: `bad-truncated-stl`.
- 2026-12-29: On Windows, Python cannot print every file name when output goes to a pipe or file, so a
  finished conversion ends in a traceback. Evidence: `path-chinese-stl`.
- 2026-12-29: `ezdxf.recover` does not read binary DXF. Evidence: `dxf-binary`.
- 2026-12-29: A published size is worth checking against the source. The deck in `floorplan.dxf` adds
  100 inches to the 58 ft width of the house. Evidence: its dimension lines; `bench/public.py`.
