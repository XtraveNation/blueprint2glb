"""Writes a tiny STEP assembly: boxes placed under named products. No CAD kernel needed."""

import re

UNIT_LINES = {
    "mm": "(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.))",
    "m": "(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT($,.METRE.))",
}
FACES = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]


def write_step(path, boxes, unit="mm"):
    """boxes: list of (product name, (dx, dy, dz), [placement origins]); each box starts at 0,0,0."""
    lines = []

    def add(text):
        lines.append(f"#{len(lines) + 1}={text};")
        return f"#{len(lines)}"

    def point(xyz):
        return add(f"CARTESIAN_POINT('',({','.join(f'{float(v)}' for v in xyz)}))")

    def axes(origin):
        z = add("DIRECTION('',(0.,0.,1.))")
        x = add("DIRECTION('',(1.,0.,0.))")
        return add(f"AXIS2_PLACEMENT_3D('',{point(origin)},{z},{x})")

    app = add("APPLICATION_CONTEXT('automotive design')")
    add(f"APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,{app})")
    product_context = add(f"PRODUCT_CONTEXT('',{app},'mechanical')")
    definition_context = add(f"PRODUCT_DEFINITION_CONTEXT('part definition',{app},'design')")
    length = add(UNIT_LINES[unit])
    angle = add("(NAMED_UNIT(*)PLANE_ANGLE_UNIT()SI_UNIT($,.RADIAN.))")
    solid = add("(NAMED_UNIT(*)SI_UNIT($,.STERADIAN.)SOLID_ANGLE_UNIT())")
    context = add(
        "(GEOMETRIC_REPRESENTATION_CONTEXT(3)"
        f"GLOBAL_UNIT_ASSIGNED_CONTEXT(({length},{angle},{solid}))REPRESENTATION_CONTEXT('',''))"
    )

    def product(name, representation):
        item = add(f"PRODUCT('{name}','{name}','',({product_context}))")
        formation = add(f"PRODUCT_DEFINITION_FORMATION('','',{item})")
        definition = add(f"PRODUCT_DEFINITION('design','',{formation},{definition_context})")
        shape = add(f"PRODUCT_DEFINITION_SHAPE('','',{definition})")
        add(f"SHAPE_DEFINITION_REPRESENTATION({shape},{representation})")
        return definition

    def box(size):
        x, y, z = size
        corners = [(0, 0, 0), (x, 0, 0), (x, y, 0), (0, y, 0)]
        corners += [(a, b, z) for a, b, _ in corners]
        ids = [point(c) for c in corners]
        faces = []
        for face in FACES:
            loop = add(f"POLY_LOOP('',({','.join(ids[i] for i in face)}))")
            bound = add(f"FACE_OUTER_BOUND('',{loop},.T.)")
            faces.append(add(f"FACE_SURFACE('',({bound}),{plane(corners, face)},.T.)"))
        shell = add(f"CLOSED_SHELL('',({','.join(faces)}))")
        return add(f"FACETED_BREP('',{shell})")

    def plane(corners, face):
        a, b, c = (corners[i] for i in face[:3])
        u = [q - p for p, q in zip(a, b, strict=True)]
        v = [q - p for p, q in zip(b, c, strict=True)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])

        def direction(d):
            size = sum(t * t for t in d) ** 0.5
            return add(f"DIRECTION('',({','.join(f'{t / size}' for t in d)}))")

        place = add(f"AXIS2_PLACEMENT_3D('',{point(a)},{direction(n)},{direction(u)})")
        return add(f"PLANE('',{place})")

    origin = axes((0, 0, 0))
    parts, placements = [], [origin]
    for name, size, origins in boxes:
        own = axes((0, 0, 0))
        shape = add(f"FACETED_BREP_SHAPE_REPRESENTATION('{name}',({own},{box(size)}),{context})")
        definition = product(name, shape)
        for place in origins:
            target = axes(place)
            placements.append(target)
            parts.append((name, own, shape, definition, target))
    root = add(f"SHAPE_REPRESENTATION('assembly',({','.join(placements)}),{context})")
    assembly = product("assembly", root)
    for index, (name, own, shape, definition, target) in enumerate(parts, 1):
        usage = add(
            f"NEXT_ASSEMBLY_USAGE_OCCURRENCE('{index}','{name}','',{assembly},{definition},$)"
        )
        used = add(f"PRODUCT_DEFINITION_SHAPE('','',{usage})")
        move = add(f"ITEM_DEFINED_TRANSFORMATION('','',{own},{target})")
        relation = add(
            f"(REPRESENTATION_RELATIONSHIP('','',{shape},{root})"
            f"REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION({move})"
            "SHAPE_REPRESENTATION_RELATIONSHIP())"
        )
        add(f"CONTEXT_DEPENDENT_SHAPE_REPRESENTATION({relation},{used})")

    header = (
        "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION((''),'2;1');\n"
        "FILE_NAME('fixture.step','2026-01-01T00:00:00',(''),(''),'','','');\n"
        "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\nENDSEC;\nDATA;\n"
    )
    path.write_text(header + "\n".join(lines) + "\nENDSEC;\nEND-ISO-10303-21;\n", encoding="ascii")
    return path


def refer_to(path, other):
    """Say that the first product in a STEP file is defined in another file."""
    text = path.read_text(encoding="ascii")
    product = re.search(r"(#\d+)=PRODUCT_DEFINITION\('design'", text)[1]
    lines = [
        f"#9001=DOCUMENT_FILE('{other.as_posix()}','',$,#9002,'',$);",
        "#9002=DOCUMENT_TYPE('');",
        f"#9003=APPLIED_EXTERNAL_IDENTIFICATION_ASSIGNMENT('{other.as_posix()}',#9004,#9005,(#9001));",
        "#9004=IDENTIFICATION_ROLE('external document id and location',$);",
        "#9005=EXTERNAL_SOURCE(IDENTIFIER(''));",
        f"#9006=APPLIED_DOCUMENT_REFERENCE(#9001,'',({product}));",
        "#9007=ROLE_ASSOCIATION(#9008,#9006);",
        "#9008=OBJECT_ROLE('mandatory','');",
        "#9009=DOCUMENT_REPRESENTATION_TYPE('digital',#9001);",
        "#9010=PROPERTY_DEFINITION('external definition','',#9001);",
    ]
    end = "ENDSEC;\nEND-ISO"
    path.write_text(text.replace(end, "\n".join([*lines, end])), encoding="ascii")
    return path
