"""Standalone CT viewer for the ten-criterion scoring app."""
from __future__ import annotations

import nibabel as nib
import numpy as np
import plotly.graph_objects as go
import streamlit as st
from PIL import Image
from scipy.ndimage import binary_fill_holes, gaussian_filter, label as connected_components
from skimage.measure import marching_cubes


def move_case(options: list[str], current: int, delta: int) -> None:
    target = min(max(current + delta, 0), len(options) - 1)
    st.session_state.case_index = target
    st.session_state.case_picker = options[target]


@st.cache_resource(max_entries=2, show_spinner=False)
def load_volume(ct_path: str, mask_path: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    ct_img = nib.as_closest_canonical(nib.load(ct_path))
    mask_img = nib.as_closest_canonical(nib.load(mask_path))
    if ct_img.shape != mask_img.shape or not np.allclose(ct_img.affine, mask_img.affine, atol=1e-3):
        raise ValueError("CT and nodule mask are not on the same physical grid")
    ct = np.asarray(ct_img.dataobj, dtype=np.float32)
    mask = np.asarray(mask_img.dataobj) > 0
    if not mask.any():
        raise ValueError("Nodule mask is empty")
    return ct, mask, ct_img.affine


def plane(ct: np.ndarray, mask: np.ndarray, axis: int, index: int,
          mode: str, level: int, width: int, zoom: bool, center: np.ndarray) -> Image.Image:
    if axis == 2:  # axial: x horizontal, y vertical
        values, region = ct[:, :, index].T, mask[:, :, index].T
        center_2d = (int(center[1]), int(center[0]))
    elif axis == 1:  # coronal: x horizontal, z vertical
        values, region = ct[:, index, :].T, mask[:, index, :].T
        center_2d = (int(center[2]), int(center[0]))
    else:  # sagittal: y horizontal, z vertical
        values, region = ct[index, :, :].T, mask[index, :, :].T
        center_2d = (int(center[2]), int(center[1]))
    values, region = np.flipud(values), np.flipud(region)
    center_2d = (values.shape[0] - 1 - center_2d[0], center_2d[1])
    if zoom:
        row, col = center_2d
        radius = 54
        low_r, high_r = max(0, row - radius), min(values.shape[0], row + radius)
        low_c, high_c = max(0, col - radius), min(values.shape[1], col + radius)
        values, region = values[low_r:high_r, low_c:high_c], region[low_r:high_r, low_c:high_c]
    lo, hi = level - width / 2, level + width / 2
    gray = np.clip((values - lo) / max(1, hi - lo) * 255, 0, 255).astype(np.uint8)
    rgb = np.stack([gray] * 3, axis=-1)
    if mode == "Mask":
        rgb[:] = (11, 24, 40)
        rgb[region] = (255, 92, 105)
    elif mode == "Overlay":
        rgb[region] = (.35 * rgb[region] + .65 * np.array([255, 92, 105])).astype(np.uint8)
    image = Image.fromarray(rgb)
    return image.resize((460, 460), Image.Resampling.LANCZOS)


@st.cache_data(max_entries=2, show_spinner=False)
def nodule_surface(mask_path: str) -> tuple[np.ndarray, np.ndarray]:
    image = nib.as_closest_canonical(nib.load(mask_path))
    mask = np.asarray(image.dataobj) > 0
    active = np.argwhere(mask)
    low = np.maximum(active.min(axis=0) - 2, 0)
    high = np.minimum(active.max(axis=0) + 3, mask.shape)
    cropped = mask[tuple(slice(int(a), int(b)) for a, b in zip(low, high))]
    vertices, faces, _, _ = marching_cubes(cropped.astype(np.uint8), .5, step_size=1)
    vertices = nib.affines.apply_affine(image.affine, vertices + low)
    return vertices, faces


def surface_figure(vertices: np.ndarray, faces: np.ndarray) -> go.Figure:
    figure = go.Figure(go.Mesh3d(x=vertices[:, 0], y=vertices[:, 1], z=vertices[:, 2],
                                i=faces[:, 0], j=faces[:, 1], k=faces[:, 2],
                                color="#ff5c69", opacity=1.0, flatshading=False))
    figure.update_layout(scene=dict(aspectmode="data", xaxis_title="RAS X (mm)",
                                    yaxis_title="RAS Y (mm)", zaxis_title="RAS Z (mm)"),
                         margin=dict(l=0, r=0, t=20, b=0), height=580,
                         paper_bgcolor="#0b1828", font_color="#e7f2f7")
    return figure


@st.cache_resource(max_entries=2, show_spinner=False)
def chest_surfaces(ct_path: str) -> tuple[tuple[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]:
    image = nib.as_closest_canonical(nib.load(ct_path))
    ct = np.asarray(image.dataobj, dtype=np.float32)[::4, ::4, ::2]
    body = ct > -450
    for z in range(body.shape[2]):
        filled, count = connected_components(binary_fill_holes(body[:, :, z]))
        if count:
            sizes = np.bincount(filled.ravel())
            sizes[0] = 0
            body[:, :, z] = filled == sizes.argmax()
    lung = body & (ct < -500) & (ct > -1000)
    scaled_affine = image.affine @ np.diag([4, 4, 2, 1])

    def extract(mask: np.ndarray, smooth: float) -> tuple[np.ndarray, np.ndarray]:
        field = gaussian_filter(mask.astype(np.float32), smooth)
        vertices, faces, _, _ = marching_cubes(field, .35)
        return nib.affines.apply_affine(scaled_affine, vertices), faces

    return extract(body, .9), extract(lung, 1.1)


def chest_figure(vertices: np.ndarray, faces: np.ndarray,
                 body: tuple[np.ndarray, np.ndarray], lung: tuple[np.ndarray, np.ndarray]) -> go.Figure:
    fig = go.Figure()
    for (v, f), name, color, opacity in (
        (body, "Chest envelope", "#a2b0c1", .07),
        (lung, "Lung airspace", "#3fd3e4", .15),
        ((vertices, faces), "Nodule", "#ff5c69", 1.0),
    ):
        fig.add_trace(go.Mesh3d(x=v[:, 0], y=v[:, 1], z=v[:, 2],
                                i=f[:, 0], j=f[:, 1], k=f[:, 2],
                                color=color, opacity=opacity, name=name))
    fig.update_layout(scene=dict(aspectmode="data", xaxis_title="RAS X (mm)",
                                 yaxis_title="RAS Y (mm)", zaxis_title="RAS Z (mm)"),
                      margin=dict(l=0, r=0, t=20, b=0), height=650,
                      paper_bgcolor="#0b1828", font_color="#e7f2f7")
    return fig



def render_case(row, ct_path, mask_path):
    ct, mask, _ = load_volume(ct_path, mask_path)
    center = np.rint(np.median(np.argwhere(mask), axis=0)).astype(int)
    controls = st.columns([1, 1, 1, 1])
    mode = controls[0].radio("Display", ("Scan", "Mask", "Overlay"), horizontal=True)
    zoom = controls[1].checkbox("Nodule zoom", value=False)
    level = controls[2].slider("Window level (HU)", -900, 300, -600, 50)
    width = controls[3].slider("Window width (HU)", 200, 2000, 1400, 50)
    slices = st.columns(3)
    x = slices[0].slider("Sagittal X", 0, ct.shape[0] - 1, int(center[0]), key=f"x_{row['case_id']}")
    y = slices[1].slider("Coronal Y", 0, ct.shape[1] - 1, int(center[1]), key=f"y_{row['case_id']}")
    z = slices[2].slider("Axial Z", 0, ct.shape[2] - 1, int(center[2]), key=f"z_{row['case_id']}")
    for column, title, axis, position in zip(slices, ("Sagittal", "Coronal", "Axial"), (0, 1, 2), (x, y, z)):
        column.image(plane(ct, mask, axis, position, mode, level, width, zoom, center),
                     caption=f"{title} · slice {position}", width="stretch")
    with st.expander("Rotatable 3D view"):
        if st.checkbox("Render 3D model", key=f"render_{row['case_id']}"):
            view = st.radio("3D view", ("Nodule only", "Chest and nodule"), horizontal=True,
                            key=f"view3d_{row['case_id']}")
            try:
                vertices, faces = nodule_surface(mask_path)
                if view == "Nodule only":
                    st.plotly_chart(surface_figure(vertices, faces), use_container_width=True)
                else:
                    with st.spinner("Building chest surface from the CT..."):
                        body, lung = chest_surfaces(ct_path)
                    st.plotly_chart(chest_figure(vertices, faces, body, lung), use_container_width=True)
            except Exception as error:
                st.warning(f"3D view could not be rendered: {error}")
