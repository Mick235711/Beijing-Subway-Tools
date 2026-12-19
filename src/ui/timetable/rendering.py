#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Shared timetable tokens: one renderer for departures, legends and previews """

# Libraries
from collections.abc import Callable
from dataclasses import replace

from nicegui import ui
from nicegui.element import Element

from src.ui.timetable.styles import Appearance, Outline, ResolvedStyle, Stroke, css_color


class ShapeBox(Element, component="shape_box.js"):
    """ Size a painted enclosure around its content without distorting its shape """
    def __init__(self, *, circle: bool) -> None:
        """ Create a square or circular content-measuring box """
        super().__init__()
        self.props["circle"] = circle
        self.classes("tt-shape").style("align-items:center;justify-content:center")


class HourRow(Element, component="hour_row.js"):
    """ Align minute text and its hour in Prefix and Combined layouts """
    def __init__(self, *, combined: bool = False) -> None:
        """ Create one logical hour with one or two departure columns """
        super().__init__()
        self.classes("tt-aligned-row " + ("tt-combined-row" if combined else "tt-row"))


def appearance_css(appearance: Appearance, *, text: bool = True, box: bool = True) -> str:
    """ Generate each resolved property once, rather than concatenate route CSS """
    parts: list[str] = []
    if text:
        if appearance.foreground is not None:
            parts.append(f"color:{css_color(appearance.foreground)}")
        if appearance.bold is not None:
            parts.append(f"font-weight:{700 if appearance.bold else 400}")
        if appearance.italic is not None:
            parts.append("font-style:" + ("italic" if appearance.italic else "normal"))
    if box:
        if appearance.background is not None:
            parts.append(f"background-color:{css_color(appearance.background)}")
        outline = appearance.outline
        shape = appearance.shape or "square"
        if isinstance(outline, Outline):
            shape = outline.shape
            parts.append(f"border:{outline.width}px {outline.style} {css_color(outline.color)}")
        elif outline is False:
            parts.append("border:0")
        parts.append("border-radius:" + ("50%" if shape == "circle" else "4px" if shape == "rounded" else "0"))
        if isinstance(appearance.border, Stroke):
            stroke = appearance.border
            parts.extend((f"--tt-border-color:{css_color(stroke.color)}", f"--tt-border-style:{stroke.style}"))
            for side in ("top", "right", "bottom", "left"):
                parts.append(f"--tt-border-{side}:{stroke.width if side in stroke.positions else 0}px")
    return ";".join(parts)


def appearance_element(appearance: Appearance, classes: str, *, text: bool = True, box: bool = True) -> Element:
    """ Create an enclosure with independent outline and border-side styling """
    outline = appearance.outline
    shape = outline.shape if isinstance(outline, Outline) else appearance.shape or "square"
    painted = isinstance(outline, Outline) or appearance.background not in {None, "transparent"}
    explicit_hour = appearance.shape is not None or isinstance(outline, Outline)
    shaped = box and painted and shape in {"square", "circle"} and ("tt-hour" not in classes.split() or explicit_hour)
    element = ShapeBox(circle=shape == "circle") if shaped else ui.element("span")
    element.classes(classes).style(appearance_css(appearance, text=text, box=box))
    if box and isinstance(appearance.border, Stroke):
        element.classes("tt-border")
    return element


def render_token(
    text: str, resolved: ResolvedStyle, *,
    on_click: Callable[[], None] | None = None, is_hour: bool = False, title: bool = False
) -> Element:
    """ One clickable group; annotation width never changes minute-only geometry """
    appearance = resolved.appearance
    outline = appearance.outline
    fill_group = appearance.coverage == "group" and not is_hour
    outline_group = isinstance(outline, Outline) and outline.coverage == "group" and not is_hour
    group_box = outline_group or (fill_group and (appearance.background is not None or appearance.border is not None))
    # Fill and outline may cover different layers (e.g. circle fill inside a group box).
    outer = Appearance(foreground=appearance.foreground)
    minute = replace(appearance)
    if not is_hour:
        if fill_group:
            outer.background, minute.background = appearance.background, None
            outer.shape, minute.shape = appearance.shape, None
            outer.border, minute.border = appearance.border, None
        if outline_group:
            outer.outline, minute.outline = outline, None
    classes = "tt-token" + (" tt-hour" if is_hour else "") + (" tt-hour-title" if title else "")
    if on_click:
        classes += " tt-clickable"
    if group_box:
        classes += " tt-group-box"
    with appearance_element(outer if not is_hour else appearance, classes, text=not is_hour) as token:
        if on_click:
            token.on("click.stop", on_click)
            token.on("keydown.enter.prevent.stop", on_click)
            token.on("keydown.space.prevent.stop", on_click)
            token.props('role=button tabindex=0')
        if resolved.annotations and not is_hour:
            with ui.element("span").classes("tt-annotations"):
                for piece in resolved.annotations:
                    piece_appearance = replace(piece.appearance)
                    if piece.match_minute:
                        piece_appearance.foreground = appearance.foreground or "@text"
                    else:
                        piece_appearance.foreground = piece_appearance.foreground or "@text"
                    with appearance_element(piece_appearance, "tt-annotation"):
                        ui.label(piece.text).classes("tt-piece-text")
        with appearance_element(
            minute, "tt-minute" if not is_hour else "tt-hour-text", box=not is_hour
        ):
            ui.label(text).classes("tt-time-text")
    return token
