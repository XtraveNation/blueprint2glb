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
  box goes flat. A far away placement is safe, far away corners are not. Fixed by moving models near
  0,0. Evidence: the `*-survey-*` cases.
- 2026-12-29: OBJ files may count vertices backwards from the latest one. trimesh counts from the end
  of the file, so all objects land on the last one. Fixed by rewriting the indices. Evidence:
  `obj-relative-indices`.
- 2026-12-29: An error that names the file can still be useless: a cut-off STL reported a missing Python
  module. Fixed. Evidence: `bad-truncated-stl`.
- 2026-12-29: On Windows, Python cannot print every file name when output goes to a pipe or file, so a
  finished conversion ended in a traceback. Fixed. Evidence: `path-chinese-stl`.
- 2026-12-29: `ezdxf.recover` does not read binary DXF, but `ezdxf.readfile` does. Evidence:
  `dxf-binary`.
- 2026-12-29: A published size is worth checking against the source. The deck in `floorplan.dxf` adds
  100 inches to the 58 ft width of the house. Evidence: its dimension lines; `bench/public.py`.
- 2026-12-29: The CAD kernel opens other STEP files that a STEP file names, at any path, even when it is
  given bytes. Fixed by hiding `DOCUMENT_FILE` from it. Evidence: `step-external-file`,
  `test_step_files_do_not_open_others`.
- 2026-12-29: trimesh 5 keeps textures and buffers to the input's folder, but asks the system about the
  path first, which on Windows can contact another computer. Evidence:
  `test_a_network_path_is_not_even_looked_up`.
- 2026-12-29: Pillow runs Ghostscript for an EPS texture if it is installed. Turned off. Evidence:
  `test_postscript_textures_are_not_run`.
- 2026-12-29: Without Pillow, trimesh fails on OBJ texture coordinates and drops all textures. Evidence:
  `obj-texture-coordinates`, `test_a_texture_in_the_folder_is_kept`.
- 2026-12-29: trimesh cuts every polygon as a fan, so concave faces cover ground outside them. The volume
  is still right, so only the surface area shows it. Evidence: `obj-concave-faces`, `ply-concave-face`.
- 2026-12-29: trimesh fills Draco geometry with zeros and ignores `normalized` on corners, so parts
  vanish or grow 32767 times. Refused now. Evidence: `gltf-compressed`, `gltf-normalized-corners`.
- 2026-12-29: Two good changes can be bad together: joining loose lines and reading 3D faces turned the
  edges of a 3D model into 1 m blocks. Evidence: `dxf-3dface-with-edges`.
- 2026-12-29: Dynamic blocks keep unused variants as invisible entities, which were converted too.
  Evidence: `dxf-invisible`.
- 2026-12-29: An empty ezdxf block is false in a condition, so compare it with None. Evidence:
  `dxf-external-reference` failed on this.
- 2026-12-29: trimesh cannot read a binary PLY with faces of different sizes. Open. Evidence:
  `ply-binary-mixed-faces`.
- 2026-12-29: Reading a trimesh scene graph right after changing it rehashes every node, so read all
  nodes before updating any. Evidence: profile of 3,200 wall parts, 34 s before and 8 s after.
