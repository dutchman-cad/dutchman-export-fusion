"""Closed analytic solids for face-move tests; all coordinates are in centimeters."""

import math

from fakes import pt
from test_face_moves import body, face, plane


def enclosed_volume(solid):
    """Independent boundary check: V = integral(position dot outward normal)/3.

    Flat faces have a constant dot product. Cylinder normals are linear in radial position,
    so their area centroid gives the mean normal. Each conical patch here spans a quarter
    circle: its mean radial normal is its middle normal times sin(pi/4)/(pi/4).
    """
    terms = []
    for f in solid.faces:
        _, n = f.evaluator.getNormalAtPoint(f.pointOnFace)
        p, c = f.pointOnFace, f.centroid
        kind = f.geometry.objectType.split('::')[-1]
        if kind == 'Plane':
            dot = p.x*n.x+p.y*n.y+p.z*n.z
        else:
            origin = f.geometry.origin
            dx, dy = p.x-origin.x, p.y-origin.y
            radial = math.hypot(dx, dy)
            nr = (dx*n.x+dy*n.y)/radial
            if kind == 'Cylinder':
                dot = nr*(radial+(origin.x*(c.x-origin.x)+origin.y*(c.y-origin.y))/radial)
            else:
                assert kind == 'Cone'
                apex = p.z+nr*radial/n.z
                dot = (origin.x*n.x+origin.y*n.y)*2*math.sqrt(2)/math.pi+apex*n.z
        terms.append(f.area*dot/3)
    return sum(terms)


def rectangle(width, length, radius, cy=0):
    """Counterclockwise rounded rectangle, as lines and circular arcs."""
    x, y, r = width / 2, length / 2, radius
    curves = []
    for cx, yy, start in ((x-r, y-r, 0), (-x+r, y-r, math.pi/2),
                           (-x+r, -y+r, math.pi), (x-r, -y+r, 3*math.pi/2)):
        center = (cx, yy + cy)
        curves.append(('arc', center, r, start, start + math.pi/2))
    found = []
    for i, arc in enumerate(curves):
        found.append(arc)
        a, b = end(arc, 1), end(curves[(i+1) % 4], 0)
        if math.dist(a, b) > 1e-9:
            found.append(('line', a, b))
    return found


def end(curve, which):
    if curve[0] == 'line':
        return curve[1 + which]
    _, (x, y), r, start, stop = curve
    angle = stop if which else start
    return x + r * math.cos(angle), y + r * math.sin(angle)


def polygon_face(number, vertices, normal):
    """One planar convex polygon, with its exact triangle-weighted centroid."""
    areas, centers = [], []
    for i in range(1, len(vertices)-1):
        points = (vertices[0], vertices[i], vertices[i+1])
        a = [v-u for u, v in zip(points[0], points[1])]
        b = [v-u for u, v in zip(points[0], points[2])]
        cross = (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])
        areas.append(math.sqrt(sum(v*v for v in cross))/2)
        centers.append([sum(p[k] for p in points)/3 for k in range(3)])
    area = sum(areas)
    centroid = [sum(a*c[k] for a, c in zip(areas, centers))/area for k in range(3)]
    low, high = ([min(p[k] for p in vertices) for k in range(3)],
                 [max(p[k] for p in vertices) for k in range(3)])
    made = face(number, 'Plane', centroid, normal, area, low, high,
                dict(origin=tuple(centroid), normal=tuple(normal)))
    made.centroid = pt(*centroid)
    return made


def band(number, a, b, z0, z1, inward=False):
    """A ruled strip between corresponding line segments or concentric circular arcs."""
    sign, dz = (-1 if inward else 1), z1-z0
    if a[0] == 'line':
        p, q, r, s = (*end(a, 0), z0), (*end(a, 1), z0), (*end(b, 1), z1), (*end(b, 0), z1)
        u, v = [y-x for x, y in zip(p, q)], [y-x for x, y in zip(p, s)]
        cross = (u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0])
        norm = math.sqrt(sum(x*x for x in cross))
        return polygon_face(number, [p, q, r, s], tuple(sign*x/norm for x in cross))
    _, (cx, cy), r0, start, stop = a
    r1, angle = b[2], stop-start
    slant, mid = math.hypot(dz, r1-r0), (start+stop)/2
    normal = (sign*dz/slant*math.cos(mid), sign*dz/slant*math.sin(mid), sign*(r0-r1)/slant)
    radial = 2*(r0*r0+r0*r1+r1*r1)/(3*(r0+r1))
    centroid = (cx+radial*(math.sin(stop)-math.sin(start))/angle,
                cy+radial*(math.cos(start)-math.cos(stop))/angle,
                z0+dz*(r0+2*r1)/(3*(r0+r1)))
    points = [(*end(curve, i), z) for curve, z in ((a, z0), (b, z1)) for i in (0, 1)]
    low, high = ([min(p[k] for p in points) for k in range(3)],
                 [max(p[k] for p in points) for k in range(3)])
    shape = dict(origin=(cx, cy, z0), axis=(0, 0, 1))
    if abs(r0-r1) < 1e-9:
        shape['radius'] = r0
    made = face(number, 'Cylinder' if 'radius' in shape else 'Cone',
                (cx+(r0+r1)/2*math.cos(mid), cy+(r0+r1)/2*math.sin(mid), (z0+z1)/2),
                normal, angle*(r0+r1)/2*slant, low, high, shape)
    made.centroid = pt(*centroid)
    return made


def ring(faces, pairs, lower, upper, z0, z1, inward=False):
    indices = []
    for a, b in zip(lower, upper):
        indices.append(len(faces))
        faces.append(band(len(faces), a, b, z0, z1, inward))
    pairs.extend(zip(indices, indices[1:]+indices[:1]))
    return indices


def cap(number, z, way, width, length, radius, hole_width, hole_length, hole_radius, cy=0, hole_y=0):
    outer = width*length-(4-math.pi)*radius**2
    hole = hole_width*hole_length-(4-math.pi)*hole_radius**2
    made = plane(number, 2, z, way, (-width/2, cy-length/2, z), (width/2, cy+length/2, z), outer-hole)
    made.pointOnFace = pt(width/2-radius/2, cy, z)
    made.centroid = pt(0, (outer*cy-hole*hole_y)/(outer-hole), z)
    return made


def sloping_seam(faces, pairs, index):
    """Split one quarter-cylinder wall by z=s+k*(x-cx), with exact surface moments.

    The lower patch's upper edge is not level. Together the two patches cover exactly the
    original wall, including the edges to both neighboring quarter cylinders and the caps.
    """
    old = faces[index]
    cx, cy, r = old.geometry.origin.x, old.geometry.origin.y, old.geometry.radius
    z0, z1 = old.boundingBox.minPoint.z, old.boundingBox.maxPoint.z
    a, b = 0, math.pi/2  # the first quarter of the capsule's right-hand semicircle
    angle, cosine, sine, square, mixed = b-a, 1, 1, math.pi/4, .5
    s, kr = z0+.4*(z1-z0), .12*(z1-z0)
    weight = (s-z0)*angle+kr*cosine
    area = r*weight
    centroid = [cx+r*((s-z0)*cosine+kr*square)/weight,
                cy+r*((s-z0)*sine+kr*mixed)/weight,
                ((s*s-z0*z0)*angle+2*s*kr*cosine+kr*kr*square)/(2*weight)]
    total = old.area
    other_center = [(total*getattr(old.centroid, key)-area*v)/(total-area)
                    for key, v in zip('xyz', centroid)]
    low = (old.boundingBox.minPoint.x, old.boundingBox.minPoint.y, z0)
    high = (old.boundingBox.maxPoint.x, old.boundingBox.maxPoint.y, z1)
    upper = len(faces)
    for number, surface_area, center, bottom, top in ((index, area, centroid, z0, s+kr),
                                                     (upper, total-area, other_center, s, z1)):
        _, normal = old.evaluator.getNormalAtPoint(old.pointOnFace)
        point = (old.pointOnFace.x, old.pointOnFace.y,
                 (z0+s+kr/math.sqrt(2))/2 if number == index else (s+kr/math.sqrt(2)+z1)/2)
        made = face(number, 'Cylinder', point, (normal.x, normal.y, normal.z), surface_area,
                    (*low[:2], bottom), (*high[:2], top),
                    dict(origin=(cx, cy, z0), axis=(0, 0, 1), radius=r))
        made.centroid = pt(*center)
        if number == index:
            faces[index] = made
        else:
            faces.append(made)
    rewritten = []
    for i, j in pairs:
        if index not in (i, j):
            rewritten.append((i, j))
            continue
        neighbor = j if i == index else i
        box = faces[neighbor].boundingBox
        pieces = [index] if box.maxPoint.z <= z0+1e-9 else [upper] if box.minPoint.z >= z1-1e-9 else [index, upper]
        rewritten.extend((piece, neighbor) for piece in pieces)
    pairs[:] = rewritten+[(index, upper)]


def plate(length=3, low=-1.5, height=.4, pocket_y=-.8, split=False, unequal=False):
    """Rounded plate, both outer rims beveled, with a capsule through slot and beveled mouth.

    Outer area at inset s is A + B*s + pi*s^2, where A=w*l-(4-pi)*r^2,
    B=-2*(w+l)+2*(4-pi)*r. Integrating two bevels gives h*A+B*c^2+2*pi*c^3/3.
    The capsule has straight run t: area=2*r*t+pi*r^2. Its mouth removes an extra
    c^2*(t+pi*r)+pi*c^3/3. Subtract that and h times the slot area.
    """
    w, r, c, hr, run = 4, .4, .04, .1, .4
    cy = low + length/2
    outer = rectangle(w, length, r, cy)
    inset = rectangle(w-2*c, length-2*c, r-c, cy)
    hole = rectangle(run+2*hr, 2*hr, hr, pocket_y)
    mouth = rectangle(run+2*(hr+c), 2*(hr+c), hr+c, pocket_y)
    faces, pairs = [], []
    bottom = ring(faces, pairs, inset, outer, 0, c)
    # The seam of each straight wall and round may be at a different height. These are
    # real subdivisions of the same closed boundary, not missing faces or changed volumes.
    if unequal:
        lower, middle, upper = [], [], []
        for i, curve in enumerate(outer):
            zlo, zhi = c+.02*(i+1), height-c-.01*(i+1)
            ids = []
            for z0, z1 in ((c, zlo), (zlo, zhi), (zhi, height-c)):
                ids.append(len(faces))
                faces.append(band(len(faces), curve, curve, z0, z1))
            lower.append(ids[0]); middle.append(ids[1]); upper.append(ids[2])
            pairs.extend(((ids[0], ids[1]), (ids[1], ids[2])))
        for belt in (lower, middle, upper):
            pairs.extend(zip(belt, belt[1:]+belt[:1]))
        # Adjacent belts meet even where one wall's seam is higher than the next one's.
        for i in range(len(outer)):
            for a in (lower[i], middle[i], upper[i]):
                for b in (lower[(i+1)%8], middle[(i+1)%8], upper[(i+1)%8]):
                    if max(faces[a].boundingBox.minPoint.z, faces[b].boundingBox.minPoint.z) < min(
                            faces[a].boundingBox.maxPoint.z, faces[b].boundingBox.maxPoint.z):
                        pairs.append((a, b))
        wall_belts = [lower, upper]
    else:
        levels = [c, (height/2 if split else height-c), height-c] if split else [c, height-c]
        belts = [ring(faces, pairs, outer, outer, a, b) for a, b in zip(levels, levels[1:])]
        for a, b in zip(belts, belts[1:]):
            pairs.extend(zip(a, b))
        wall_belts = [belts[0], belts[-1]]
    top = ring(faces, pairs, outer, inset, height-c, height)
    slot = ring(faces, pairs, hole, hole, 0, height-c, True)
    lip = ring(faces, pairs, hole, mouth, height-c, height, True)
    pairs.extend(zip(bottom, wall_belts[0])); pairs.extend(zip(wall_belts[-1], top)); pairs.extend(zip(slot, lip))
    bottom_cap = len(faces)
    faces.append(cap(bottom_cap, 0, -1, w-2*c, length-2*c, r-c, run+2*hr, 2*hr, hr, cy, pocket_y))
    top_cap = len(faces)
    faces.append(cap(top_cap, height, 1, w-2*c, length-2*c, r-c,
                     run+2*(hr+c), 2*(hr+c), hr+c, cy, pocket_y))
    pairs += [(bottom_cap, i) for i in bottom+slot] + [(top_cap, i) for i in top+lip]
    area = w*length-(4-math.pi)*r*r
    b = -2*(w+length)+2*(4-math.pi)*r
    volume = height*(area-2*hr*run-math.pi*hr*hr)+b*c*c+2*math.pi*c**3/3
    volume -= c*c*(run+math.pi*hr)+math.pi*c**3/3
    if unequal:
        sloping_seam(faces, pairs, slot[0])
    made = body(faces, pairs, volume)

    def inside(point):
        x, y, z = point
        if not 0 < z < height:
            return False
        inset = max(c-z, z-(height-c), 0)

        def rounded_inside(width, length, radius, center_y):
            dx = max(abs(x)-(width/2-radius), 0)
            dy = max(abs(y-center_y)-(length/2-radius), 0)
            return dx*dx+dy*dy < radius*radius

        mouth_radius = hr+max(0, z-(height-c))
        return (rounded_inside(w-2*inset, length-2*inset, r-inset, cy)
                and not rounded_inside(run+2*mouth_radius, 2*mouth_radius, mouth_radius, pocket_y))

    made.contains_for_test = inside  # test predicate, not a modeling API property
    return made


def octagon(cut):
    points = [(2, 1.5-cut), (2-cut, 1.5), (-2+cut, 1.5), (-2, 1.5-cut),
              (-2, -1.5+cut), (-2+cut, -1.5), (2-cut, -1.5), (2, -1.5+cut)]
    return [('line', a, b) for a, b in zip(points, points[1:]+points[:1])]


def frame(floor=-.4, split=False, radius=.2, seam=None, floors=False):
    """An octagonal frame with four sloping bottom corners and a rounded through opening.

    The opening area is 2*1-(4-pi)*r^2. Outside area at z<0 is 12-2*(c-sqrt(2)*z)^2;
    at z>=0 it is 12-2*c^2. Integrate these from floor to 0 and 0 to .8, then subtract
    the opening area times (.8-floor). The floor moves up while its four corner faces shrink.
    """
    c, top, root = .2, .8, math.sqrt(2)
    faces, pairs = [], []
    low = octagon(c-root*floor)
    rim = octagon(c)
    if seam is not None and floor < seam < 0:
        middle = octagon(c-root*seam)
        belt = ring(faces, pairs, low, middle, floor, seam)
        upper = ring(faces, pairs, middle, rim, seam, 0)
        pairs.extend(zip(belt, upper))
    elif floor < 0:
        belt = upper = ring(faces, pairs, low, rim, floor, 0)
    else:
        belt = upper = []
    if split:
        mid = ring(faces, pairs, rim, rim, 0, .3)
        high = ring(faces, pairs, rim, rim, .3, top)
        pairs.extend(zip(mid, high))
    else:
        mid = high = ring(faces, pairs, rim, rim, 0, top)
    pairs.extend(zip(upper, mid))
    if not belt:
        belt = mid
    opening = rectangle(2, 1, radius)
    hole = ring(faces, pairs, opening, opening, floor, top, True)
    inside = 2-(4-math.pi)*radius**2
    for z, way, corner, edges in ((floor, -1, c-root*floor, belt), (top, 1, c, high)):
        if z == floor and floors:
            # Divide the annular floor on the x and y axes. The quadrant's first moment
            # is rectangle minus outer corner triangle minus rounded opening quadrant.
            area = (12-2*corner**2-inside)/4
            centers = []
            for extent in (2, 1.5):
                hole_extent = extent-1
                removed = (radius**2*(hole_extent-radius/2)
                           - math.pi*radius**2/4*(hole_extent-radius)-radius**3/3)
                hole_moment = .5*hole_extent/2-removed
                centers.append((3*extent/2-corner**2/2*(extent-corner/3)-hole_moment)/area)
            quarters = []
            for sx, sy in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
                index = len(faces)
                quarters.append(index)
                made = plane(index, 2, z, way, (min(0, sx*2), min(0, sy*1.5), z),
                             (max(0, sx*2), max(0, sy*1.5), z), area)
                made.pointOnFace = pt(sx*1.5, sy*.75, z)
                made.centroid = pt(sx*centers[0], sy*centers[1], z)
                faces.append(made)
                for i in edges+hole:
                    box = faces[i].boundingBox
                    x = box.maxPoint.x if sx > 0 else -box.minPoint.x
                    y = box.maxPoint.y if sy > 0 else -box.minPoint.y
                    if x > 1e-9 and y > 1e-9:
                        pairs.append((index, i))
            pairs.extend(zip(quarters, quarters[1:]+quarters[:1]))
            continue
        index = len(faces)
        made = plane(index, 2, z, way, (-2, -1.5, z), (2, 1.5, z), 12-2*corner**2-inside)
        made.pointOnFace = pt(1.5, 0, z)
        faces.append(made)
        pairs += [(index, i) for i in edges+hole]
    volume = (top-floor)*(12-inside)-2*(top*c*c+((c-root*floor)**3-c**3)/(3*root))
    return body(faces, pairs, volume)
