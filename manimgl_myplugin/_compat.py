"""Version compatibility: manimgl git-master vs the pip release (1.7.2).

The mobject side of this package was written against manimgl's master
branch, which differs from the released 1.7.2 in three ways that matter
here:

1. ``Surface.get_resolution() / set_resolution()`` exist only on master;
   1.7.2 keeps a plain ``resolution`` attribute.
2. ``Mobject.data`` on master is a wrapper with a ``being_written()``
   write context; on 1.7.2 it is a bare numpy structured array and GPU
   buffers are refreshed through ``note_changed_data()``.
3. Master renders a Surface whose resolution is ``(0, 0)`` as a plain
   **triangle list** and derives flat facet normals in the shader.
   1.7.2 predates that convention: it draws Surfaces through
   ``triangle_indices`` (which come out empty for a 0x0 grid — nothing
   is drawn, silently) and lights them with the ``du_point`` /
   ``dv_point`` probe fields. Both must be written by hand.

Everything in this module is feature-detected (never version-parsed),
and on master every shim collapses to the original behaviour.

``LEGACY`` is detected once from the Surface class itself.
"""

from __future__ import annotations

from contextlib import contextmanager

import numpy as np
from manimlib.mobject.types.surface import Surface

#: True on manimgl releases (1.7.2) that predate the master APIs above.
LEGACY = not hasattr(Surface, "set_resolution")

_RECURSE_CACHE: dict = {}


def _accepts_recurse(bound_method) -> bool:
    """Does this ``set_opacity`` take the master-era ``recurse`` kwarg?

    On 1.7.2, ``TexturedSurface.set_opacity(self, opacity)`` dropped the
    base class's ``recurse`` parameter, yet group fades still call
    children with ``recurse=...`` — a stock-1.7.2 wart this mixin papers
    over. Cached per underlying function: cheap inside fade loops.
    """
    func = getattr(bound_method, "__func__", bound_method)
    try:
        return _RECURSE_CACHE[func]
    except KeyError:
        import inspect
        ok = "recurse" in inspect.signature(func).parameters
        _RECURSE_CACHE[func] = ok
        return ok


@contextmanager
def writing(mob):
    """Write context for ``mob.data`` that works on both versions.

    master:  delegates to ``data.being_written()``.
    1.7.2:   yields the bare array, then marks the data changed so the
             GPU buffers are refreshed.
    """
    data = mob.data
    if hasattr(data, "being_written"):
        with data.being_written() as d:
            yield d
    else:
        yield data
        note = getattr(mob, "note_changed_data", None)
        if note is not None:
            note()


def surface_resolution(mob) -> tuple[int, int]:
    """``(nu, nv)`` of a Surface on either version."""
    if hasattr(mob, "get_resolution"):
        return tuple(mob.get_resolution())
    return tuple(mob.resolution)


def mark_triangle_list(mob) -> None:
    """Declare that ``mob``'s points are a plain triangle list."""
    if hasattr(mob, "set_resolution"):
        mob.set_resolution((0, 0))
    else:
        mob.resolution = (0, 0)


def texture_path(mob, name: str) -> str:
    """Path of a TexturedSurface texture on either version.

    master:  ``mob.textures[name].path``
    1.7.2:   ``mob.texture_paths[name]`` (a plain string).
    """
    if hasattr(mob, "textures"):
        return str(mob.textures[name].path)
    return str(mob.texture_paths[name])


def fill_rgba(mob):
    """Fill colour of a VMobject as a length-4 array on either version.

    master:  the flat colour lives in ``uniforms["fill_rgba"]``.
    1.7.2:   it is per-point in ``data["fill_rgba"]``; the first row is
             returned (the plugin only ever paints uniform fills).
    """
    uniforms = getattr(mob, "uniforms", {})
    if "fill_rgba" in uniforms:
        return np.asarray(uniforms["fill_rgba"], dtype=float)
    return np.asarray(mob.data["fill_rgba"][0], dtype=float)


class TriangleListCompat:
    """Mixin for Surface subclasses whose points are a triangle list.

    On master it is inert — the renderer understands ``(0, 0)``
    natively. On 1.7.2 it supplies what the older renderer needs:
    identity ``triangle_indices`` (three consecutive points per face)
    and ``du_point`` / ``dv_point`` probes chosen as the other two
    corners of each triangle, which makes the shader's
    ``cross(du - p, dv - p)`` the *exact* flat facet normal.

    Must come before the Surface class in the MRO::

        class OBJMobject(TriangleListCompat, Surface): ...
    """

    def compute_triangle_indices(self):
        if LEGACY and tuple(getattr(self, "resolution", ()) or ()) == (0, 0):
            self.triangle_indices = np.arange(
                self.get_num_points(), dtype=int
            )
            return self.triangle_indices
        parent = getattr(super(), "compute_triangle_indices", None)
        return parent() if parent is not None else None

    def refresh_triangle_list(self):
        """1.7.2 only: rewrite indices and normal probes from the
        current points. No-op on master."""
        if not LEGACY:
            return self
        points = np.asarray(self.get_points(), dtype=np.float32)
        count = len(points)
        self.triangle_indices = np.arange(count, dtype=int)
        if count and count % 3 == 0:
            tri = points.reshape(-1, 3, 3)
            self.data["du_point"] = np.roll(tri, -1, axis=1).reshape(-1, 3)
            self.data["dv_point"] = np.roll(tri, -2, axis=1).reshape(-1, 3)
            note = getattr(self, "note_changed_data", None)
            if note is not None:
                note()
        return self

    def set_points(self, points):
        result = super().set_points(points)
        self.refresh_triangle_list()
        return result

    def set_opacity(self, opacity, recurse=True):
        """1.7.2's TexturedSurface.set_opacity lacks ``recurse``, but
        group fades pass it — accept it on both versions."""
        parent = super().set_opacity
        if _accepts_recurse(parent):
            return parent(opacity, recurse=recurse)
        parent(opacity)
        if recurse:
            for sub in self.submobjects:
                sub.set_opacity(opacity, recurse=True)
        return self
