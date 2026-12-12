# Revolve to entity

ConstructionPlane targets use their evaluated origin and normal, never an
arbitrary point on the plane. For each vertex of a linear profile, Rodrigues'
rotation gives the plane-contact equation A cos(theta) + B sin(theta) + C = 0.
The exporter accepts only one distinct contact angle across the profile.
Linear edges interpolate vertex distances, so they cannot introduce an earlier
contact while all vertices remain strictly on the same side.

Planes containing the axis, initial intersections, unreachable planes, curved
boundaries, offsets, matchShape termination, and multiple contact angles have
named refusals. Existing face and vertex point handling is unchanged.
The angle extent uses solid.revolve's angle parameter in degrees. The 0.61.0
command schema was checked. The synthetic revolve_plane golden replays a
90 degree contact with a plane tangent to the outer swept radius.
