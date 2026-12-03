# Synthetic left ventricular meshes

This example contains six ASCII VTK PolyData files, with one endocardial surface
and one epicardial surface at each of three normalized times (0.00, 0.35 and
0.70). Each mesh has 52 vertices and 100 triangles. Select this directory in
`Import Meshes` and use CTA0 as the reference. The numerical coordinates are
scaled in millimeters. The files carry no unit metadata, so the desktop
workflow reports distances in raw coordinate units.

The geometry starts with a triangulated unit sphere with ten azimuthal sectors,
five latitude rings and two poles. The sphere is stretched along axes of 29, 32
and 43 mm, tapered toward the apex and sheared slightly in the first coordinate.
The endocardial surface is scaled by 0.69 relative to the epicardial surface.
Small changes in the three axis scales and translations across phases produce
the motion illustrated in the tutorial. All six surfaces were generated
analytically from these shapes.

The six VTK files are made available under
[CC0 1.0 Universal](LICENSE-CC0.txt).
