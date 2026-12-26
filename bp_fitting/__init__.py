"""Shared bind-space measurements for the fitting room and character export."""

# Heights are measured on the source skeleton, before character proportions.
THIGH = .65
HIP = .885

# The authored centre row can sit ~1.1 micrometres off the symmetry plane.
# Reuse that row rather than cutting a second line of sliver triangles.
_CENTER_EPS = 5e-6
_SEAM_EPS = 1e-6
