#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Draft-based timetable formatter with compact controls and ordered route styles """

# Libraries
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from functools import partial

from nicegui import ui
from nicegui.element import Element
from nicegui.events import SortableEventArguments, ValueChangeEventArguments

from src.city.line import Line
from src.city.train_route import TrainRoute
from src.routing.train import Train
from src.ui.drawers import get_line_badge, get_line_direction_repr
from src.ui.timetable.rendering import HourRow, render_token
from src.ui.timetable.styles import AnnotationPiece, Appearance, Outline, ResolvedStyle, RouteKey, RouteStyle, \
    Stroke, StyleMode, TimetablePresentation, appearance_colors, clear_style_colors, contrast, count_routes, css_color, \
    format_time, route_key, semantic_color, similar_color_warning, table_css, unique_characters, validate_format

Target = str | RouteKey


def color_input(label: str, value: str | None, changed: Callable[[str | None], None], *, dark: bool) -> None:
    """ Display a compact color picker with a swatch beside its hex value """
    def picked(event: ValueChangeEventArguments) -> None:
        """ Keep previews visible for alpha, named and functional CSS colors """
        control.style("--tt-picker-color:" + (event.value or "transparent"))
        changed(event.value or None)

    display_value = semantic_color(value, dark) if value and value != "currentColor" else ""
    control = ui.color_input(
        label, value=display_value, placeholder="Inherit", preview=True, on_change=picked
    ).props("clearable dense stack-label").classes("tt-field tt-color-field").style(
        "--tt-picker-color:" + (display_value or "transparent")
    )
    control.button.props("dense")
    if value and value.startswith("@"):
        control.tooltip("Automatic theme color")


def edit_appearance(appearance: Appearance, changed: Callable[[], None], *, dark: bool) -> None:
    """ Display independent appearance fields and enabled decoration details """
    def set_value(inner_name: str, value: object) -> None:
        """ Update one appearance setting and refresh the preview """
        setattr(appearance, inner_name, value)
        changed()

    def set_mode(inner_name: str, value: str) -> None:
        """ Change a decoration mode without rebuilding the surrounding fields """
        if value == "inherit":
            set_value(inner_name, None)
        elif value == "off":
            set_value(inner_name, False)
        elif inner_name == "outline":
            set_value(inner_name, Outline())
        else:
            set_value(inner_name, Stroke())
        decorations.refresh()

    def set_stroke_color(inner_name: str, value: str | None) -> None:
        """ Set a decoration color while preserving its other settings """
        set_value(inner_name, replace(getattr(appearance, inner_name), color=value or "currentColor"))

    with ui.element("div").classes("tt-style-fields"):
        for name, label in (("foreground", "Text color"), ("background", "Fill color")):
            color_input(label, getattr(appearance, name), partial(set_value, name), dark=dark)
        ui.select(
            {"inherit": "Inherit", "square": "Square", "rounded": "Rounded", "circle": "Circle"},
            value=appearance.shape or "inherit", label="Fill shape",
            on_change=lambda e: set_value("shape", None if e.value == "inherit" else e.value)
        ).props("dense").classes("tt-field")
        ui.select(
            {"inherit": "Inherit", "minute": "Minute only", "group": "Include annotations"},
            value=appearance.coverage or "inherit", label="Fill coverage",
            on_change=lambda e: set_value("coverage", None if e.value == "inherit" else e.value)
        ).props("dense").classes("tt-field")

        for name, label, active in (("bold", "Weight", "Bold"), ("italic", "Slant", "Italic")):
            appr = getattr(appearance, name)
            ui.select(
                {"inherit": "Inherit", "off": "Normal", "on": active}, label=label,
                value="inherit" if appr is None else "on" if appr else "off",
                on_change=lambda e, n=name: set_value(n, {"inherit": None, "off": False, "on": True}[e.value])
            ).props("dense").classes("tt-field")

    @ui.refreshable
    def decorations(inner_name: str, inner_label: str) -> None:
        """ Keep each decoration selector and its enabled details on one row """
        current = getattr(appearance, inner_name)
        with ui.element("div").classes(f"tt-style-fields tt-decoration-fields tt-{inner_name}-fields"):
            ui.select(
                {"inherit": "Inherit", "off": "None", "on": "On"}, label=inner_label,
                value="inherit" if current is None else "off" if current is False else "on",
                on_change=lambda e: set_mode(inner_name, e.value)
            ).props("dense").classes("tt-field")
            if not isinstance(current, (Outline, Stroke)):
                return

            def update_stroke(**values: object) -> None:
                """ Replace settings of this decoration without changing its mode """
                set_value(inner_name, replace(getattr(appearance, inner_name), **values))

            color_input(f"{inner_label} color", current.color, partial(set_stroke_color, inner_name), dark=dark)
            ui.number(
                f"{inner_label} width", value=current.width, min=1, max=4, step=1,
                on_change=lambda e: update_stroke(width=e.value or 1)
            ).props("dense").classes("tt-field")
            ui.select(
                {"solid": "Solid", "dashed": "Dashed", "dotted": "Dotted"},
                value=current.style, label=f"{inner_label} pattern",
                on_change=lambda e: update_stroke(style=e.value)
            ).props("dense").classes("tt-field")
            if isinstance(current, Outline):
                ui.select(
                    {"square": "Square", "rounded": "Rounded", "circle": "Circle"},
                    value=current.shape, label="Outline shape",
                    on_change=lambda e: update_stroke(shape=e.value)
                ).props("dense").classes("tt-field")
                ui.select(
                    {"minute": "Minute only", "group": "Include annotations"},
                    value=current.coverage, label="Outline coverage",
                    on_change=lambda e: update_stroke(coverage=e.value)
                ).props("dense").classes("tt-field")
            else:
                ui.select(
                    {"left": "Left", "bottom": "Down", "top": "Up", "right": "Right"},
                    value=list(current.positions), multiple=True, label="Border position",
                    on_change=lambda e: update_stroke(positions=tuple(e.value))
                ).props("dense").classes("tt-field tt-field-double")

    for name, label in (("outline", "Outline"), ("border", "Border")):
        decorations(name, label)


def open_style_editor(
    presentation: TimetablePresentation, trains: list[Train], route_defs: dict[RouteKey, TrainRoute],
    show_route: Callable[[TrainRoute], None], on_apply: Callable[[], None], *,
    visible_trains: list[Train], mode: StyleMode, line: Line, direction: str, initial: Target = "minutes"
) -> None:
    """ Edit a private draft using Minutes, Hours and Table panels """
    draft = deepcopy(presentation)
    generated = TimetablePresentation()
    generated.regenerate(trains)
    counts, base_count = count_routes(visible_trains)
    if isinstance(initial, tuple) and initial not in counts:
        initial = "minutes"
    target = initial
    minute_target: Target = initial if isinstance(initial, tuple) or initial == "minutes" else "minutes"
    active_tab = "Hours" if initial == "hours" else "Table" if initial == "table" else "Minutes"
    base_route = line.direction_base_route[direction]
    base_name = base_route.name
    selected: set[Target] = set()
    row_elements: dict[Target, Element] = {}
    sample_elements: dict[Target, Element] = {}
    checkboxes: dict[Target, ui.checkbox] = {}
    panel_hosts: dict[str, Element] = {}
    dark = True
    preview_box: Element
    warning: ui.label
    warning_row: ui.row
    dialog = ui.dialog().props("persistent")

    with dialog, ui.card().classes("tt-format-card"):
        with ui.row().classes("w-full justify-between items-start"):
            with ui.column().classes("gap-1"):
                ui.label("Format timetable").classes("text-lg font-bold")
                with ui.row().classes("tt-editor-line items-center gap-2"):
                    with ui.element("span").classes("inline-flex items-center").on("click.capture", dialog.close):
                        get_line_badge(line, add_click=True)
                    ui.label(direction)
                    get_line_direction_repr(line, direction)
            ui.button(icon="close", on_click=dialog.close).props(
                'flat round dense aria-label="Cancel changes"'
            )

        def update(obj: object, inner_name: str, value: object) -> None:
            """ Update a draft value and refresh the preview """
            setattr(obj, inner_name, value)
            changed()

        def current_style() -> RouteStyle:
            """ Get the draft style for the selected target """
            if isinstance(target, tuple):
                return draft.routes[target]
            return draft.hours if target == "hours" else draft.minutes

        def visible_priority() -> list[RouteKey]:
            """ List only routes represented by currently visible departures """
            return [key for key in draft.priority if key in counts]

        def set_visible_priority(order: list[RouteKey]) -> None:
            """ Reorder visible routes without moving hidden routes out of their cached slots """
            values = iter(order)
            draft.priority[:] = [next(values) if key in counts else key for key in draft.priority]

        def set_selection(inner_op: str) -> None:
            """ Select, deselect or invert all visible route checkboxes """
            keys = set(checkboxes)
            if inner_op == "all":
                selected.update(keys)
            elif inner_op == "none":
                selected.difference_update(keys)
            else:
                selected.symmetric_difference_update(keys)
            for key, checkbox in checkboxes.items():
                checkbox.set_value(key in selected)

        async def check_preview_warnings() -> None:
            """ Prefer low contrast over a same-category route color similarity warning """
            box = preview_box
            if box.is_deleted:
                return
            colors = await ui.run_javascript(
                '''(() => {
                const root = document.getElementById("''' + box.html_id + '''");
                if (!root) return null;
                const over = (fg,bg) => [0,1,2].map(i => fg[i]*fg[3]+bg[i]*(1-fg[3])).concat(1);
                const rgba = s => { const n=s.match(/[\\d.]+/g)?.map(Number); return n && n.length>=3
                  ? [n[0]/255,n[1]/255,n[2]/255,n[3] ?? 1] : [0,0,0,0]; };
                const bg = el => {
                  let chain=[]; for (let n=el;n;n=n.parentElement) chain.push(n);
                  return chain.reverse().reduce((b,n)=>over(rgba(getComputedStyle(n).backgroundColor),b),[1,1,1,1]);
                };
                const hex = c => '#'+c.slice(0,3).map(v=>Math.round(v*255).toString(16).padStart(2,'0')).join('');
                const contrast = [...root.querySelectorAll('.tt-time-text,.tt-piece-text')].map(el => {
                  const b=bg(el); return [hex(over(rgba(getComputedStyle(el).color),b)),hex(b)];
                });
                const palette = Object.fromEntries([...root.querySelectorAll('[data-tt-color]')].map(el =>
                  [el.getAttribute('data-tt-color'), getComputedStyle(el).color]));
                return {contrast, palette}; })()'''
            )
            if box.is_deleted or box is not preview_box or warning_row.is_deleted or not colors:
                return
            ratios = [value for fg, bg in colors["contrast"] if (value := contrast(fg, bg)) is not None]
            message = ""
            if ratios and min(ratios) < 4.5:
                message = f"Low text/background contrast: {min(ratios):.1f}:1 (aim for 4.5:1)"
            elif active_tab == "Minutes":
                message = similar_color_warning(
                    replace(draft, priority=visible_priority()), target if isinstance(target, tuple) else None,
                    dark=dark, normalized=colors["palette"], base_name=base_name
                ) or ""
            warning.set_text(message)
            warning_row.set_visibility(bool(message))

        @ui.refreshable
        def preview() -> None:
            """ Display route overlaps or full hour samples on the configured table surface """
            def minute_samples(inner_hour: int, minutes: tuple[int, ...] = (8, 27, 56)) -> None:
                """ Render departures using the baseline minute format and appearance """
                resolved_draft = draft.resolve([])
                for inner_minute in minutes:
                    render_token(format_time(
                        mode, inner_hour, inner_minute, template=resolved_draft.text_format
                    ), resolved_draft)

            def hour_sample(inner_hour: int, inner_index: int) -> None:
                """ Render one logical hour with current hour and minute formatting """
                hour_style = ResolvedStyle(draft.hours.appearance, draft.hours.text_format, [])
                inner_color = (draft.table.odd if inner_index % 2 else draft.table.even) if draft.table.striped else "transparent"
                row = HourRow(combined=mode == "combined") if mode in {"prefix", "combined"} else \
                    ui.element("div").classes("tt-hour-block")
                with row.style(f"background:{css_color(inner_color)}"):
                    if mode == "combined":
                        with ui.element("div").classes("tt-departures tt-before"):
                            minute_samples(inner_hour, (12, 38))
                    render_token(
                        format_time(mode, inner_hour, template=hour_style.text_format, is_hour=True), hour_style,
                        is_hour=True, title=mode in {"title", "list"}
                    )
                    with ui.element("div").classes("tt-departures" + (" tt-sample-list" if mode == "list" else "")):
                        minute_samples(inner_hour)

            with ui.element("div").classes("tt-preview-samples"):
                if active_tab != "Minutes":
                    with ui.element("div").classes("tt-sample-hours").style(table_css(draft.table)):
                        for index, hour in enumerate((7,) if target == "hours" else (7, 8, 9, 10)):
                            hour_sample(hour, index)
                else:
                    keys = [target] if isinstance(target, tuple) else []
                    samples = [("Sample", keys)]
                    matches = [t for t in visible_trains if keys and keys[0] in [route_key(r) for r in t.routes]]
                    overlap = max(
                        ([route_key(r) for r in t.routes if route_key(r) in draft.routes] for t in matches),
                        key=len, default=[]
                    )
                    if len(overlap) > 1:
                        samples.append(("Overlap", overlap))
                    if draft.table.striped:
                        samples.append(("Other row", keys))
                    for index, (label, sample_keys) in enumerate(samples):
                        with ui.column().classes("tt-preview-sample gap-1"):
                            if len(samples) > 1:
                                ui.label(label).classes("text-xs opacity-70")
                            row_color = (
                                (draft.table.odd if index == 0 else draft.table.even)
                                if draft.table.striped else "transparent"
                            )
                            with ui.element("div").classes("tt-preview-surface").style(table_css(draft.table)):
                                with ui.element("div").classes("tt-row").style(f"background:{css_color(row_color)}"):
                                    resolved = draft.resolve(sample_keys)
                                    for minute in (8, 27, 56):
                                        render_token(format_time(mode, 7, minute, template=resolved.text_format), resolved)
            if active_tab == "Minutes":
                palette = {draft.table.background or "@surface"}
                for style in [draft.minutes, *[draft.routes[key] for key in visible_priority()]]:
                    for values in appearance_colors(style, draft.minutes.appearance.foreground or "@text").values():
                        palette.update(values)
                for color in sorted(palette):
                    probe = ui.element("span").classes("hidden").style(f"color:{css_color(color)}")
                    probe.props["data-tt-color"] = color
            ui.timer(.05, check_preview_warnings, once=True)

        def changed() -> None:
            """ Refresh the preview and inline route samples without rebuilding the list """
            preview.refresh()
            for key, element in sample_elements.items():
                if element.is_deleted or isinstance(key, tuple) and key not in draft.routes:
                    continue
                element.style("background:" + css_color(draft.table.background or "transparent"))
                element.clear()
                with element:
                    render_token("08", draft.resolve([key] if isinstance(key, tuple) else []))

        @ui.refreshable
        def heading() -> None:
            """ Display the target name and station-code path on the same line """
            with ui.row().classes("w-full items-center gap-x-2 gap-y-1"):
                inner_name = target[1] if isinstance(target, tuple) else base_name if target == "minutes" else active_tab
                ui.label(inner_name).classes("text-base font-bold")
                if isinstance(target, tuple) and target in route_defs:
                    show_route(route_defs[target])
                elif target == "minutes":
                    show_route(base_route)

        def select_target(value: Target) -> None:
            """ Select a minute target without replacing sortable rows """
            nonlocal target, minute_target
            target = minute_target = value
            for key, element in row_elements.items():
                if key == value:
                    element.classes(add="tt-route-selected")
                else:
                    element.classes(remove="tt-route-selected")
            heading.refresh()
            controls.refresh()
            changed()

        def reorder(key: RouteKey, offset: int) -> None:
            """ Move a route within the draft priority order """
            order = visible_priority()
            old = order.index(key)
            new = max(0, min(len(order) - 1, old + offset))
            order.insert(new, order.pop(old))
            set_visible_priority(order)
            targets.refresh()
            changed()

        @ui.refreshable
        def targets() -> None:
            """ Display one compact row per route with sample and priority controls """
            row_elements.clear()
            sample_elements.clear()
            checkboxes.clear()
            with ui.row().classes("w-full items-center justify-between no-wrap gap-1"):
                ui.label("Route Priorities").classes("text-sm opacity-70")
                with ui.row().classes("items-center gap-0 no-wrap"):
                    for icon, label, inner_op in (
                        ("select_all", "Select all routes", "all"),
                        ("deselect", "Deselect all routes", "none"),
                        ("flip", "Invert route selection", "invert")
                    ):
                        ui.button(icon=icon, on_click=lambda value=inner_op: set_selection(value)).props(
                            f'flat round dense size=sm aria-label="{label}"'
                        ).tooltip(label)

            def route_row(inner_key: Target) -> None:
                """ Display a route count and sample, keeping the base route fixed last """
                inner_name = inner_key[1] if isinstance(inner_key, tuple) else base_name
                count = counts[inner_key] if isinstance(inner_key, tuple) else base_count
                with ui.row().classes(
                    "tt-route-row" + (" tt-route-selected" if inner_key == target else "")
                ) as row:
                    row_elements[inner_key] = row
                    if isinstance(inner_key, tuple):
                        ui.icon("drag_indicator").classes("tt-route-handle opacity-60")
                    else:
                        ui.element("span")
                    checkboxes[inner_key] = ui.checkbox(
                        value=inner_key in selected,
                        on_change=lambda e: selected.add(inner_key) if e.value else selected.discard(inner_key)
                    ).props(f'dense aria-label="Select {inner_name} {inner_key[0] if isinstance(inner_key, tuple) else "base"}"')
                    with ui.element("span").classes("tt-route-sample").style(
                        "background:" + css_color(draft.table.background or "transparent")
                    ) as sample:
                        render_token("08", draft.resolve([inner_key] if isinstance(inner_key, tuple) else []))
                    sample_elements[inner_key] = sample
                    with ui.button(
                        color=None, on_click=lambda: select_target(inner_key)
                    ).props("flat dense no-caps align=left").classes("tt-route-name"):
                        ui.label(inner_name).classes("tt-route-label")
                        ui.label(f"({count})").classes("shrink-0")
                    if isinstance(inner_key, tuple):
                        ui.button(icon="arrow_upward", color=None, on_click=lambda: reorder(inner_key, -1)).props(
                            'flat round dense size=sm aria-label="Move up"'
                        )
                        ui.button(icon="arrow_downward", color=None, on_click=lambda: reorder(inner_key, 1)).props(
                            'flat round dense size=sm aria-label="Move down"'
                        )

            def dragged(event: SortableEventArguments) -> None:
                """ Synchronize draft priorities while leaving the dropped row mounted """
                order = visible_priority()
                inner_key = order.pop(event.old_index)
                order.insert(event.new_index, inner_key)
                set_visible_priority(order)
                changed()

            with ui.column().classes("w-full gap-1") as route_list:
                for key in visible_priority():
                    route_row(key)
            route_list.make_sortable(
                handle=".tt-route-handle", on_end=dragged, ghost_class="tt-sort-ghost",
                options={"chosenClass": "tt-sort-chosen", "dragClass": "tt-sort-dragging"}
            )
            route_row("minutes")

        @ui.refreshable
        def annotations(style: RouteStyle) -> None:
            """ Display ordered annotation pieces and their appearance controls """
            with ui.column().classes("w-full gap-2") as annotation_list:
                for piece in style.annotations:
                    with ui.card().classes("w-full p-2 gap-2 tt-annotation-card"):
                        with ui.row().classes("tt-annotation-row"):
                            ui.icon("drag_indicator").classes("tt-annotation-handle opacity-60")
                            ui.input(
                                "Annotation text", value=piece.text,
                                on_change=lambda e, p=piece: update(
                                    p, "text", e.value.replace("\n", " ").replace("\r", " ")
                                )
                            ).props("dense").classes("min-w-0")
                            ui.checkbox(
                                "Match minute text color", value=piece.match_minute,
                                on_change=lambda e, p=piece: update(p, "match_minute", e.value)
                            ).props("dense")

                            def move(offset: int, p: AnnotationPiece = piece) -> None:
                                """ Move this piece using its current index after any drag operation """
                                old = next(i for i, value in enumerate(style.annotations) if value is p)
                                new = max(0, min(len(style.annotations) - 1, old + offset))
                                style.annotations.insert(new, style.annotations.pop(old))
                                controls.refresh()
                                changed()

                            def remove(p: AnnotationPiece = piece) -> None:
                                """ Remove this exact piece even when its text matches another piece """
                                index = next(i for i, value in enumerate(style.annotations) if value is p)
                                style.annotations.pop(index)
                                controls.refresh()
                                changed()

                            ui.button(icon="arrow_upward", on_click=lambda m=move: m(-1)).props(
                                'flat round dense size=sm aria-label="Move annotation up"'
                            )
                            ui.button(icon="arrow_downward", on_click=lambda m=move: m(1)).props(
                                'flat round dense size=sm aria-label="Move annotation down"'
                            )
                            ui.button(icon="delete", color="negative", on_click=remove).props(
                                'flat round dense size=sm aria-label="Delete annotation"'
                            )
                        with ui.expansion("Piece appearance").classes("w-full"):
                            edit_appearance(piece.appearance, changed, dark=dark)

            def dragged(event: SortableEventArguments) -> None:
                """ Reorder annotation pieces while keeping their editor fields mounted """
                inner_piece = style.annotations.pop(event.old_index)
                style.annotations.insert(event.new_index, inner_piece)
                changed()

            annotation_list.make_sortable(
                handle=".tt-annotation-handle", on_end=dragged, ghost_class="tt-sort-ghost",
                options={"chosenClass": "tt-sort-chosen", "dragClass": "tt-sort-dragging"}
            )

            def add_piece() -> None:
                """ Append an annotation piece and display its controls """
                style.annotations.append(AnnotationPiece("新"))
                controls.refresh()
                changed()

            ui.button("Add annotation", icon="add", on_click=add_piece).props("outline no-caps")

        @ui.refreshable
        def controls() -> None:
            """ Display settings for the selected minute, hour or table target """
            if target == "table":
                def set_row_color(inner_name: str, value: str | None) -> None:
                    """ Update one alternating row color or clear its background """
                    update(draft.table, inner_name, value or "transparent")

                with ui.element("div").classes("tt-style-fields tt-table-fields"):
                    color_input(
                        "Table background", draft.table.background,
                        lambda value: update(draft.table, "background", value), dark=dark
                    )
                    for name, label in (("odd", "Alternate row"), ("even", "Other row")):
                        color_input(
                            label, getattr(draft.table, name),
                            partial(set_row_color, name), dark=dark
                        )
                with ui.element("div").classes("tt-style-fields tt-table-fields tt-table-spacing"):
                    ui.number(
                        "Hour row spacing (px)", value=draft.table.row_gap, min=0, max=64, step=1,
                        on_change=lambda e: update(draft.table, "row_gap", e.value or 0)
                    ).props("dense").classes("tt-field")
                    ui.number(
                        "Minute column spacing (px)", value=draft.table.column_gap, min=0, max=64, step=1,
                        on_change=lambda e: update(draft.table, "column_gap", e.value or 0)
                    ).props("dense").classes("tt-field")
                    ui.checkbox(
                        "Alternating hour rows", value=draft.table.striped,
                        on_change=lambda e: update(draft.table, "striped", e.value)
                    ).props("dense").classes("tt-field")
                return
            style = current_style()
            edit_appearance(style.appearance, changed, dark=dark)
            ui.input(
                "Time text format", value=style.text_format or "",
                placeholder="Empty = inherit · {hour}, {minute}, {next_day} · Example: {minute:02}",
                validation=lambda value: validate_format(value or None),
                on_change=lambda e: update(style, "text_format", e.value or None)
            ).props("dense").classes("w-full")
            if active_tab == "Minutes":
                annotations(style)

        @ui.refreshable
        def body() -> None:
            """ Keep priorities or full samples on the left and settings on the right """
            nonlocal preview_box, warning, warning_row
            with ui.element("div").classes("tt-editor-body"):
                with ui.column().classes("tt-editor-targets gap-2"):
                    if active_tab == "Minutes":
                        targets()
                    else:
                        row_elements.clear()
                        sample_elements.clear()
                        checkboxes.clear()
                        ui.label("Sample").classes("text-sm opacity-70")
                        with ui.element("div").classes("tt-preview tt-full-preview") as preview_box:
                            preview()
                with ui.column().classes("tt-editor-controls gap-3"):
                    heading()
                    if active_tab == "Minutes":
                        with ui.element("div").classes("tt-preview") as preview_box:
                            preview()
                    with ui.row().classes("items-center gap-1 text-amber-700 dark:text-amber-300") as warning_row:
                        ui.icon("warning_amber").props('size=sm aria-label="Warning"')
                        warning = ui.label().classes("text-sm")
                    warning_row.set_visibility(False)
                    controls()

        def tab_changed(event: ValueChangeEventArguments) -> None:
            """ Switch editing scope while preserving the current minute route selection """
            nonlocal active_tab, target
            active_tab = event.value
            target = minute_target if active_tab == "Minutes" else active_tab.lower()
            for host in panel_hosts.values():
                host.clear()
            with panel_hosts[active_tab]:
                body()
            bulk_expansion.set_visibility(active_tab == "Minutes")

        with ui.tabs().props("dense align=left no-caps").classes("w-full") as tabs:
            for name in ("Minutes", "Hours", "Table"):
                ui.tab(name)
        with ui.tab_panels(tabs, value=active_tab, on_change=tab_changed).classes("w-full tt-editor-panels"):
            for name in ("Minutes", "Hours", "Table"):
                with ui.tab_panel(name).classes("p-0"):
                    panel_hosts[name] = ui.column().classes("w-full gap-0")
        with panel_hosts[active_tab]:
            body()

        def refresh_all() -> None:
            """ Refresh all visible editing controls after a bulk operation or reset """
            targets.refresh()
            controls.refresh()
            changed()

        with ui.expansion("Bulk edits and generation").classes("w-full") as bulk_expansion:
            with ui.element("div").classes("tt-bulk-fields") as bulk_row:
                operation = ui.select(
                    [
                        "Apply current appearance", "Distribute text colors", "Distribute fill colors",
                        "Distribute annotation colors", "Assign unique annotations", "Remove annotations", "Clear all colors"
                    ], label="Operation", value="Apply current appearance"
                ).props("dense").classes("tt-field")
                property_names = {
                    "foreground": "Text color", "background": "Fill color", "shape": "Fill shape",
                    "coverage": "Fill coverage", "bold": "Weight", "italic": "Slant", "outline": "Outline", "border": "Border"
                }
                properties = ui.select(
                    property_names, value=[], multiple=True, label="Settings to copy"
                ).props("dense").classes("tt-field")

            def bulk() -> None:
                """ Apply selected settings or palette values to checked routes """
                if not selected:
                    ui.notify("Select at least one route checkbox.")
                    return
                keys: list[Target] = [*visible_priority(), "minutes"]
                keys = [key for key in keys if key in selected]
                if operation.value == "Assign unique annotations":
                    all_keys: list[Target] = [*draft.priority, "minutes"]
                    other_styles = [
                        draft.routes[key] if isinstance(key, tuple) else draft.minutes
                        for key in all_keys if key not in selected
                    ]
                    reserved = {piece.text for style in other_styles for piece in style.annotations if len(piece.text) == 1}
                    labels = unique_characters(
                        [key[1] if isinstance(key, tuple) else base_name for key in keys], reserved=reserved
                    )
                    for key, label in zip(keys, labels):
                        style = draft.routes[key] if isinstance(key, tuple) else draft.minutes
                        style.annotations = [AnnotationPiece(label)] if label is not None else []
                    refresh_all()
                    return
                for index, key in enumerate(keys):
                    style = draft.routes[key] if isinstance(key, tuple) else draft.minutes
                    if operation.value == "Apply current appearance":
                        for inner_name in properties.value:
                            setattr(style.appearance, inner_name, deepcopy(getattr(current_style().appearance, inner_name)))
                    elif operation.value == "Distribute text colors":
                        style.appearance.foreground = f"@ink{index % 6}"
                    elif operation.value == "Distribute fill colors":
                        style.appearance.background = f"@fill{index % 6}"
                    elif operation.value == "Distribute annotation colors":
                        for piece in style.annotations:
                            piece.appearance.foreground = f"@ink{index % 6}"
                            piece.match_minute = False
                    elif operation.value == "Remove annotations":
                        style.annotations.clear()
                    elif operation.value == "Clear all colors":
                        clear_style_colors(style)
                refresh_all()

            def generate(only_annotations: bool) -> None:
                """ Replace the draft route scheme with balanced styles or annotations """
                regenerated = TimetablePresentation()
                regenerated.regenerate(trains, annotations_only=only_annotations)
                for key in visible_priority():
                    draft.routes[key] = regenerated.routes[key]
                set_visible_priority([key for key in regenerated.priority if key in counts])
                selected.intersection_update([*draft.routes, "minutes"])
                refresh_all()

            with bulk_row:
                ui.button("Apply to selected", on_click=bulk).props("no-caps")
                ui.button("Generate balanced", on_click=lambda: generate(False)).props("flat no-caps")
                ui.button("Generate annotations", on_click=lambda: generate(True)).props("flat no-caps")
        bulk_expansion.set_visibility(active_tab == "Minutes")

        def reset_target() -> None:
            """ Restore the selected target to its generated or default formatting """
            if isinstance(target, tuple):
                draft.routes[target] = deepcopy(generated.routes.get(target, RouteStyle()))
            elif target == "hours":
                draft.hours = deepcopy(generated.hours)
            elif target == "table":
                draft.table = deepcopy(generated.table)
            else:
                draft.minutes = RouteStyle()
            refresh_all()

        def apply() -> None:
            """ Validate time templates and commit the entire draft """
            for style in [draft.minutes, draft.hours, *draft.routes.values()]:
                error = validate_format(style.text_format)
                if error:
                    ui.notify(error, type="negative")
                    return
            presentation.replace(draft)
            dialog.close()
            on_apply()

        with ui.row().classes("w-full justify-between tt-editor-footer"):
            ui.button("Reset formatting", color="negative", on_click=reset_target).props("no-caps")
            with ui.row():
                ui.button("Cancel", on_click=dialog.close).props("flat no-caps")
                ui.button("Apply", on_click=apply).props("no-caps")

    async def detect_theme() -> None:
        """ Read the active browser theme before refreshing color controls """
        nonlocal dark
        dark = bool(await ui.run_javascript("document.body.classList.contains('body--dark')"))
        if not dialog.is_deleted:
            controls.refresh()
            changed()

    ui.timer(.1, detect_theme, once=True)
    dialog.on("hide", lambda: ui.timer(.1, dialog.delete, once=True))
    dialog.open()
