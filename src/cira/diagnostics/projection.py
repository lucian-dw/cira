"""Select a scientific image for display while preserving its original array."""
import numpy as np


def display_projection(array, axes, representation="real", selection=None):
    axes = list(axes)
    selection = selection or {}
    if len(axes) != array.ndim or len(set(axes)) != len(axes) or not {"y", "x"}.issubset(axes):
        raise ValueError("Image display requires unique declared axes including y and x")
    if set(selection) - (set(axes) - {"y", "x"}):
        raise ValueError("Display selection must name a declared batch, channel or slice axis")
    indices, selected = [], {}
    for axis, size in zip(axes, array.shape):
        if axis in {"y", "x"}:
            indices.append(slice(None))
            selected[axis] = "all"
            continue
        index = selection.get(axis, size // 2 if axis == "z" else 0)
        if type(index) is not int or not 0 <= index < size:
            raise ValueError(f"Display selection for {axis} must lie in [0, {size})")
        indices.append(index)
        selected[axis] = index
    image = array[tuple(indices)]
    if axes.index("x") < axes.index("y"):
        image = image.T
    if representation == "magnitude":
        image = np.abs(image)
    elif representation != "real" or np.iscomplexobj(image):
        raise ValueError("Choose magnitude to display a complex image")
    return image, {"representation": representation, "source_axes": axes,
                   "axes": ["y", "x"], "selection": selected}
