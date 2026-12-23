#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Frontend - Main Page - Statistics Tab """

# Libraries
from datetime import date
from math import sqrt
from typing import Callable, Literal

from nicegui import background_tasks, binding, run, ui

from src.city.city import City
from src.city.line import Line
from src.common.common import get_time_str, add_min_tuple, get_time_repr, to_minutes, from_minutes, diff_time_tuple, \
    TimeSpec, get_text_color, chin_len, shift_max, valid_positive, to_polar, zero_div, average, suffix_s, to_pinyin, \
    speed_str, format_duration, distance_str, parse_time, unique_on
from src.routing.train import Train, get_train_id
from src.stats.common import is_possible_to_board
from src.ui.common import get_date_input, get_time_input, get_default_line, get_default_direction, get_default_station, \
    get_line_selector_options, get_direction_selector_options, get_station_selector_options, get_line_html, \
    get_station_html, find_train_id, draw_arc, draw_text, get_line_row, get_station_row, calculate_moving_average, \
    get_chart_options, get_native
from src.ui.drawers import get_line_badge, refresh_train_drawer, refresh_station_drawer, refresh_line_drawer
from src.ui.info_tab import InfoData
from src.ui.timetable_tab import get_train_dict, get_train_list


@binding.bindable_dataclass
class StatsData:
    """ Data for the train tab """
    info_data: InfoData
    cur_date: date
    train_dict: dict[tuple[str, str], list[Train]]
    train_dict_key: tuple[date, tuple[str, ...]] | None
    chart_cache_key: tuple | None
    chart_cache: tuple[list[str], dict[str, dict[str, float]], dict[str, float]] | None
    speed_cache_key: tuple | None
    speed_cache: dict[str, tuple[int, float, float]] | None


def collect_directions(train_dict: dict[tuple[str, str], list[Train]]) -> dict[str, list[Train]]:
    """ Collect two directions of a line """
    result_dict: dict[str, list[Train]] = {}
    for (line, direction), train_list in train_dict.items():
        if line not in result_dict:
            result_dict[line] = []
        result_dict[line].extend(train_list)
    return result_dict


def split_directions(train_dict: dict[tuple[str, str], list[Train]]) -> tuple[dict[str, list[Train]], dict[str, list[Train]]]:
    """ Split two directions of a line """
    result_dict1: dict[str, list[Train]] = {}
    result_dict2: dict[str, list[Train]] = {}
    for (line, direction), train_list in train_dict.items():
        if len(train_list) == 0:
            continue
        if line not in result_dict1:
            result_dict1[line] = []
            result_dict2[line] = []
        if direction == train_list[0].line.base_direction():
            result_dict1[line].extend(train_list)
        else:
            result_dict2[line].extend(train_list)
    return result_dict1, result_dict2


def stats_tab(city: City, data: StatsData) -> None:
    """ Statistics tab for the main page """
    with ui.row().classes("items-center justify-between"):
        ui.label("Viewing statistics for date ")

        async def refresh_stats() -> None:
            """ Refresh statistics in the background """
            loading.set_visibility(True)
            cur_date = data.cur_date
            lines_key = tuple(sorted(data.info_data.lines.keys()))
            train_dict = await run.io_bound(get_train_dict, data.info_data.lines.values(), cur_date)
            if (cur_date, lines_key) != (data.cur_date, tuple(sorted(data.info_data.lines.keys()))):
                loading.set_visibility(False)
                return
            data.train_dict = train_dict
            data.train_dict_key = (cur_date, lines_key)
            data.chart_cache_key = None
            data.chart_cache = None
            data.speed_cache_key = None
            data.speed_cache = None
            await final_train_radar.refresh(**radar_kwargs())
            await display_train_chart.refresh(data=data)
            await display_speed_graph.refresh(data=data)
            loading.set_visibility(False)

        def on_any_change() -> None:
            """ Update the train list based on current data """
            key = (data.cur_date, tuple(sorted(data.info_data.lines.keys())))
            if data.train_dict_key == key:
                final_train_radar.refresh(**radar_kwargs())
                display_train_chart.refresh(data=data)
                display_speed_graph.refresh(data=data)
                return
            background_tasks.create_lazy(refresh_stats(), name="stats_tab_refresh")

        def on_date_change(new_date: date) -> None:
            """ Update the current date and refresh the train list """
            data.cur_date = new_date
            on_any_change()

        data.info_data.on_line_change.append(on_any_change)

        get_date_input(on_date_change, label=None)
        loading = ui.spinner(size="lg").classes("ml-2")
        loading.set_visibility(False)

    with ui.tabs().classes("w-full") as tabs:
        train_tab = ui.tab("Train")
        speed_tab = ui.tab("Speed")
        radar_tab = ui.tab("Radar")
    with ui.tab_panels(tabs, value=train_tab).classes("w-full stats-tab-selection"):
        with ui.tab_panel(train_tab):
            display_train_chart(city)

        with ui.tab_panel(speed_tab):
            display_speed_graph(city)

        def on_line_change(line: str | None = None) -> None:
            """ Update the data based on selection states """
            if len(data.info_data.lines) == 0:
                radar_base_line.clear()
                refresh_radar()
                return

            line_temp = line or radar_base_line.value
            if line_temp is None:
                line_temp = get_default_line(data.info_data.lines).name

            radar_base_line.set_options(get_line_selector_options(
                data.info_data.lines, append_options={"Every Line"}
            ))
            radar_base_line.set_value(line_temp)
            with radar_base_line.add_slot("selected"):
                if line_temp == "Every Line":
                    ui.label("Every Line")
                else:
                    get_line_badge(city.lines[line_temp])
            radar_base_line.update()

            if line_temp in city.lines:
                radar_select_direction.set_options(get_direction_selector_options(city.lines[line_temp]))
                direction = get_default_direction(city.lines[line_temp])
                radar_select_direction.set_value(direction)
                radar_select_direction.update()

                if city.lines[line_temp].loop:
                    station_lines = {s: city.station_lines[s] for s in city.lines[line_temp].stations}
                    radar_select_station.set_options(get_station_selector_options(station_lines))
                    station = get_default_station(set(station_lines.keys()))
                    radar_select_station.set_value(station)
                    radar_select_station.update()
                else:
                    radar_select_station.set_options([])
                    station = None
                    radar_select_station.set_value(station)
                    radar_select_station.clear()

            refresh_radar()

        def radar_kwargs(*, save_image: bool = False) -> dict:
            """ Build a complete radar render request from the current controls. """
            if radar_base_line.value is None or radar_select_direction.value is None:
                base_info: tuple[Line | None, str | None, str | None] | None = None
            elif radar_base_line.value == "Every Line":
                base_info = (None, None, None)
            else:
                base_info = (city.lines[radar_base_line.value], radar_select_direction.value, radar_select_station.value)
            return {
                "base_info": base_info,
                "train_dict": data.train_dict,
                "start_date": data.cur_date,
                "use_first": radar_train_kind.value == "First Train",
                "show_all_dir": radar_show_all_dir.value,
                "full_only": radar_full_only.value,
                "show_ending": radar_show_ending.value,
                "show_inner_text": radar_show_inner_text.value,
                "show_station_orbs": radar_show_station_orbs.value,
                "save_image": save_image,
                "layout_mode": radar_layout.value,
                "sort_trains": radar_sort_trains.value,
            }

        radar_sort_options = ["None", "Intersect", "Start", "End"]
        def refresh_radar(*, save_image: bool = False) -> None:
            """ Render the radar without resetting the other radar controls. """
            if radar_base_line.value == "Every Line":
                if radar_sort_trains.value is None or radar_sort_trains.value == "None":
                    radar_sort_trains._change_handlers = []
                    radar_sort_trains.set_value("Start")
                    radar_sort_trains.on_value_change(refresh_radar)
                radar_sort_trains.set_options(radar_sort_options[2:])
            else:
                radar_sort_trains.set_options(radar_sort_options)

            base_visible = False
            if radar_base_line.value is not None and radar_base_line.value != "Every Line" and radar_sort_trains.value == "None":
                base_line = city.lines[radar_base_line.value]
                if base_line.loop:
                    base_visible = True

            radar_direction_label.set_visibility(base_visible)
            radar_select_direction.set_visibility(base_visible)
            radar_base_label.set_visibility(base_visible)
            radar_select_station.set_visibility(base_visible)
            final_train_radar.refresh(**radar_kwargs(save_image=save_image))

        with ui.tab_panel(radar_tab).classes("pt-0"):
            with ui.row().classes("w-full items-center justify-center"):
                radar_layout = ui.toggle(
                    ["Circular", "Parallel"], value="Circular", on_change=refresh_radar
                )
                ui.label("Base line: ")
                radar_base_line = ui.select([]).props("use-chips options-html").on_value_change(on_line_change)
                radar_direction_label = ui.label("Base direction: ")
                radar_select_direction = ui.select(
                    [], on_change=refresh_radar
                ).props(add="options-html", remove="fill-input hide-selected")
                radar_base_label = ui.label("Base station: ")
                radar_select_station = ui.select(
                    [], with_input=True, on_change=refresh_radar
                ).props(add="options-html", remove="fill-input hide-selected")
                ui.label("Sort trains by ")
                radar_sort_trains = ui.toggle(
                    radar_sort_options, value="None", on_change=refresh_radar
                )
            with ui.row().classes("w-full items-center justify-center"):
                radar_train_kind = ui.toggle(
                    ["First Train", "Last Train"], value="First Train", on_change=refresh_radar
                )
                radar_show_all_dir = ui.switch(
                    "Show all directions", on_change=refresh_radar
                ).bind_visibility_from(radar_base_line, "value", backward=lambda l: l != "Every Line")
                radar_full_only = ui.switch("Full-Distance only", on_change=refresh_radar)
                radar_show_ending = ui.switch(
                    "Show ending trains", on_change=refresh_radar
                ).bind_visibility_from(radar_base_line, "value", backward=lambda l: l != "Every Line")
                radar_show_inner_text = ui.switch(
                    "Show inner text", value=True, on_change=refresh_radar
                ).bind_visibility_from(radar_layout, "value", backward=lambda layout: layout == "Circular")
                radar_show_station_orbs = ui.switch(
                    "Show station orbs", value=True, on_change=refresh_radar
                ).bind_visibility_from(radar_base_line, "value", backward=lambda l: l != "Every Line")
                ui.button(
                    "Save image", icon="save", on_click=lambda: refresh_radar(save_image=True)
                )

            with ui.row().classes("w-full items-center justify-center gap-4"):
                ui.label("Zoom:").classes("shrink-0")
                zoom_slider = ui.slider(min=50, max=150, value=100, step=5).classes("w-64")
                ui.label().classes("w-12 shrink-0").bind_text_from(
                    zoom_slider, "value", backward=lambda v: f"{v}%"
                )
                zoom_slider.on("update:model-value", js_handler="""
                    (value) => {
                        // Persist zoom so the MutationObserver can reapply it after re-renders.
                        window._radarZoom = value;

                        const applyRadarZoom = (svg) => {
                            const baseWidth = Number(svg.dataset.radarWidth || 1000);
                            const baseHeight = Number(svg.dataset.radarHeight || 1000);
                            const z = window._radarZoom / 100;
                            const visibleWidth = baseWidth / z;
                            const visibleHeight = baseHeight / z;
                            const x = (baseWidth - visibleWidth) / 2;
                            const y = (baseHeight - visibleHeight) / 2;
                            svg.setAttribute('viewBox', `${x} ${y} ${visibleWidth} ${visibleHeight}`);
                        };

                        // Install the observer exactly once. It watches for the SVG element being
                        // replaced (which happens on every server-side final_train_radar.refresh())
                        // and immediately reapplies the stored zoom to the fresh SVG.
                        if (!window._radarZoomObserver) {
                            window._radarZoomObserver = new MutationObserver((mutations) => {
                                if (!window._radarZoom || window._radarZoom === 100) return;
                                for (const mutation of mutations) {
                                    for (const node of mutation.addedNodes) {
                                        if (node.nodeType !== 1) continue;
                                        // The SVG may be the added node itself or a descendant.
                                        const svg =
                                            (node.tagName === 'svg' && node.dataset.radarGraph)
                                                ? node
                                                : node.querySelector?.('svg[data-radar-graph]');
                                        if (svg) { applyRadarZoom(svg); return; }
                                    }
                                }
                            });
                            window._radarZoomObserver.observe(document.body, {
                                childList: true, subtree: true
                            });
                        }

                        // Also apply immediately to the SVG already in the DOM.
                        const svg = document.querySelector('svg[data-radar-graph]');
                        if (svg) applyRadarZoom(svg);
                    }
                """)
            final_train_radar(city, **radar_kwargs())
            on_line_change()
            on_any_change()


def train_chart_data(
    train_dict: dict[str, list[Train]], *,
    view_metric: Literal["count", "capacity", "distance", "full_distance"] = "count",
    full_only: bool = False, moving_average: int = 1
) -> tuple[list[str], dict[str, dict[str, float]]]:
    """ Return the chart dataset for train-related statistics. Returns line -> (time -> value) """
    minutes: set[str] = set()
    result_dict: dict[str, dict[str, float]] = {}
    for line_name, train_list in train_dict.items():
        if line_name not in result_dict:
            result_dict[line_name] = {}

        line_minutes: set[str] = set()
        for train in train_list:
            if full_only and not train.is_full():
                continue
            start = to_minutes(*train.start_time())
            end = to_minutes(*train.last_time())
            for minute in range(start, end + (0 if train.loop_next is not None else 1)):
                time_spec = from_minutes(minute)
                key = get_time_str(*time_spec)
                minutes.add(key)
                line_minutes.add(key)
                if key not in result_dict[line_name]:
                    result_dict[line_name][key] = 0
                if view_metric == "count":
                    result_dict[line_name][key] += 1
                elif view_metric == "capacity":
                    result_dict[line_name][key] += train.train_capacity()
                elif view_metric == "distance":
                    result_dict[line_name][key] += train.distance()
                else:
                    result_dict[line_name][key] += train.line.total_distance(train.direction)

        if not line_minutes:
            del result_dict[line_name]
            continue

        # Fill 0 for all other times
        start_min = to_minutes(*parse_time(min(line_minutes)))
        end_min = to_minutes(*parse_time(max(line_minutes)))
        for minute in range(start_min, end_min + 1):
            key = get_time_str(*from_minutes(minute))
            if key not in result_dict[line_name]:
                result_dict[line_name][key] = 0

    if moving_average > 1:
        minutes, result_dict = calculate_moving_average(result_dict, moving_average)
    return sorted(minutes), result_dict


@ui.refreshable
def display_train_chart(city: City, *, data: StatsData | None = None) -> None:
    """ Display chart for train data """
    if data is None:
        return

    last_chart_key: tuple | None = None
    def apply_chart(
        dimensions: list[str],
        dataset: dict[str, dict[str, float]],
        total_data: dict[str, float],
        *,
        data_select_value: str,
        other_date: date | None,
        other_time: TimeSpec | None,
        per_km: bool,
        tooltip_value: str,
        max_marker: bool,
        moving_average: int
    ) -> None:
        """ Apply chart data to the EChart options """
        is_capacity = capacity_switch.value and data_select_value == "Online Train Count"
        is_ratio = data_select_value == "Imbalance Ratio"
        is_full = data_select_value == "Full-Distance Portion"

        train_chart.options["legend"]["data"] = sorted(dataset.keys(), key=lambda x: city.lines[x].index) + ["Total"]
        train_chart.options["xAxis"]["data"] = dimensions
        if tooltip_value == "Auto":
            train_chart.options["xAxis"]["axisLabel"]["interval"] = "auto"
        elif tooltip_value == "All":
            train_chart.options["xAxis"]["axisLabel"]["interval"] = 0
        train_chart.options["tooltip"]["trigger"] = "axis" if tooltip_value == "Hover" else "item"
        if data_select_value == "Online Train Count":
            train_chart.options["yAxis"]["name"] = "Train Capacity" if is_capacity else "Train Count"
        elif data_select_value == "Imbalance Ratio":
            train_chart.options["yAxis"]["name"] = "Ratio"
        else:
            train_chart.options["yAxis"]["name"] = "Portion"
        if other_time is not None:
            time_key = get_time_str(*other_time)
            distance_div = {l.name: dataset.get(l.name, {}).get(time_key, 0) for l in city.lines.values()}
            total_distance = total_data.get(time_key, 0)
        elif per_km:
            distance_div = {l.name: l.total_distance() / 1000 for l in city.lines.values()}
            total_distance = sum(city.lines[ln].total_distance() for ln in dataset.keys()) / 1000
        else:
            distance_div = {l.name: 1 for l in city.lines.values()}
            total_distance = 1
        mark_point_label = {
            "show": True,
            ":formatter": "(params) => params.value.toFixed(2)"
            if per_km or is_ratio or is_full or other_date is not None or other_time is not None or moving_average > 1
            else "(params) => params.value"
        }
        marker = "min" if is_full else "max"
        marker_func = min if is_full else max
        def make_marker_key(name: str) -> Callable[[str], float]:
            """ Create a marker key function for a specific line """
            def marker_key(t: str) -> float:
                """ Return the marker key value for a timestamp """
                return dataset[name].get(t, 2 if is_full else -1)
            return marker_key
        train_chart.options["series"] = [
            {
                "name": line_name,
                "type": "line",
                "data": [None if t not in data_dict else zero_div(data_dict[t], distance_div[line_name]) for t in dimensions],
                "smooth": True,
                "showSymbol": tooltip_value not in ["Hover", "None"],
                "itemStyle": {"color": city.lines[line_name].color or "#333"},
                "markPoint": {
                    "data": [{"type": marker, "id": "_marker", "name": marker.capitalize() + " (" + marker_func(
                        dimensions, key=make_marker_key(line_name)
                    ) + ")"}],
                    "label": mark_point_label
                } if max_marker and dimensions else None
            } for line_name, data_dict in sorted(dataset.items(), key=lambda x: city.lines[x[0]].index)
        ] + [{
            "name": "Total",
            "type": "line",
            "data": [None if t not in total_data else zero_div(total_data[t], total_distance) for t in dimensions],
            "smooth": True,
            "showSymbol": tooltip_value not in ["Hover", "None"],
            "itemStyle": {"color": "black"},
            "markPoint": {
                "data": [{"type": marker, "id": "_marker", "name": marker.capitalize() + " (" + marker_func(
                    dimensions, key=lambda t: sum(data_dict.get(t, 0) for data_dict in dataset.values())
                ) + ")"}],
                "label": mark_point_label
            } if max_marker and dimensions else None
        }]
        train_chart.update()

    async def refresh_chart(key: tuple) -> None:
        """ Refresh chart data in the background """
        nonlocal last_chart_key

        data_select_value = data_select.value
        other_date = date.fromisoformat(date_input.value) if data_select_value == "Comparison With Date" else None
        other_time = parse_time(time_input.value) if data_select_value == "Comparison With Time" else None
        full_only = full_switch.value
        dist_only = dist_switch.value
        is_capacity = capacity_switch.value and data_select_value == "Online Train Count"
        is_ratio = data_select_value == "Imbalance Ratio"
        is_full = data_select_value == "Full-Distance Portion"
        moving_average = int(moving_avg_input.value)
        tooltip_value = tooltip_select.value
        per_km = per_km_switch.value and not is_ratio and not is_full and other_date is None
        max_marker = max_switch.value
        train_dict_snapshot = data.train_dict
        lines_snapshot = list(data.info_data.lines.values())

        def build() -> tuple[list[str], dict[str, dict[str, float]], dict[str, float]]:
            """ Build the train chart dataset """
            view_metric: Literal["capacity", "count"] = "capacity" if is_capacity else "count"
            inner_dimensions, inner_dataset = train_chart_data(
                collect_directions(train_dict_snapshot),
                view_metric=("full_distance" if is_full and dist_only else view_metric),
                full_only=(False if is_full else full_only),
                moving_average=moving_average
            )
            changing = True
            reversing = False
            if is_ratio:
                dir1, dir2 = split_directions(train_dict_snapshot)
                inner_dimensions, inner_dataset = train_chart_data(
                    dir1, view_metric=view_metric, full_only=full_only, moving_average=moving_average
                )
                _, dataset2 = train_chart_data(
                    dir2, view_metric=view_metric, full_only=full_only, moving_average=moving_average
                )
            elif is_full:
                _, dataset2 = train_chart_data(
                    collect_directions(train_dict_snapshot),
                    view_metric=("distance" if is_full and dist_only else view_metric),
                    full_only=(not dist_only), moving_average=moving_average
                )
                reversing = True
            elif other_date is not None:
                other_train_dict = get_train_dict(lines_snapshot, other_date)
                _, dataset2 = train_chart_data(
                    collect_directions(other_train_dict),
                    view_metric=view_metric,
                    full_only=full_only, moving_average=moving_average
                )
            else:
                changing = False
                dataset2 = {}

            if changing:
                inner_data = {
                    t: zero_div(
                        sum(data_dict[t] for data_dict in (dataset2 if reversing else inner_dataset).values() if t in data_dict),
                        sum(data_dict[t] for data_dict in (inner_dataset if reversing else dataset2).values() if t in data_dict)
                    ) for t in inner_dimensions
                    if any(t in data_dict for data_dict in dataset2.values()) or
                       any(t in data_dict for data_dict in inner_dataset.values())
                }
                inner_dataset = {line_name: {
                    k: (zero_div(dataset2.get(line_name, {}).get(k, 0), v) if reversing
                        else zero_div(v, dataset2.get(line_name, {}).get(k, 0)))
                    for k, v in inner.items()
                } for line_name, inner in inner_dataset.items()}
            else:
                inner_data = {
                    t: sum(data_dict[t] for data_dict in inner_dataset.values() if t in data_dict)
                    for t in inner_dimensions if any(t in data_dict for data_dict in inner_dataset.values())
                }

            return inner_dimensions, inner_dataset, inner_data

        build_result = await run.io_bound(build)
        dimensions, dataset, total_data = build_result
        if last_chart_key != key:
            return

        data.chart_cache_key = key
        data.chart_cache = (dimensions, dataset, total_data)
        apply_chart(
            dimensions, dataset, total_data,
            data_select_value=data_select_value,
            other_date=other_date,
            other_time=other_time,
            per_km=per_km,
            tooltip_value=tooltip_value,
            max_marker=max_marker,
            moving_average=moving_average
        )

    def on_data_change() -> None:
        """ Handle data switch changes """
        try:
            moving_average = int(moving_avg_input.value)
            if moving_average <= 0:
                return
        except ValueError:
            return
        key = (
            data_select.value,
            date_input.value,
            time_input.value,
            full_switch.value,
            dist_switch.value,
            capacity_switch.value,
            per_km_switch.value,
            max_switch.value,
            tooltip_select.value,
            moving_avg_input.value,
            tuple(sorted(data.info_data.lines.keys())),
        )
        nonlocal last_chart_key
        last_chart_key = key
        if data.chart_cache_key == key and data.chart_cache is not None:
            data_select_value = data_select.value
            other_date = date.fromisoformat(date_input.value) if data_select_value == "Comparison With Date" else None
            other_time = parse_time(time_input.value) if data_select_value == "Comparison With Time" else None
            is_full = data_select_value == "Full-Distance Portion"
            per_km = per_km_switch.value and not is_full and other_date is None
            apply_chart(
                data.chart_cache[0], data.chart_cache[1], data.chart_cache[2],
                data_select_value=data_select_value,
                other_date=other_date,
                other_time=other_time,
                per_km=per_km,
                tooltip_value=tooltip_select.value,
                max_marker=max_switch.value,
                moving_average=moving_average
            )
            return
        background_tasks.create_lazy(refresh_chart(key), name="stats_train_chart")

    def on_select_change(selection: bool | dict[str, bool]) -> None:
        """ Handle select button changes """
        if isinstance(selection, bool):
            train_chart.options["legend"]["selected"] = dict.fromkeys(train_chart.options["legend"]["data"], selection)
        else:
            train_chart.options["legend"]["selected"] = selection

    with ui.row().classes("w-full items-center justify-center"):
        data_select = ui.select([
            "Online Train Count", "Full-Distance Portion", "Imbalance Ratio", "Comparison With Date", "Comparison With Time"
        ], value="Online Train Count", label="Viewing data", on_change=on_data_change)
        date_input = get_date_input(lambda d: on_data_change(), label="Target date").bind_visibility_from(
            data_select, "value", backward=lambda v: v == "Comparison With Date"
        )
        time_input = get_time_input(lambda t: on_data_change(), label="Target time").bind_visibility_from(
            data_select, "value", backward=lambda v: v == "Comparison With Time"
        )
        full_switch = ui.switch("Full-Distance only", on_change=on_data_change).bind_visibility_from(
            data_select, "value", backward=lambda v: v != "Full-Distance Portion"
        )
        dist_switch = ui.switch("Distance portion", on_change=on_data_change).bind_visibility_from(
            data_select, "value", backward=lambda v: v == "Full-Distance Portion"
        )
        capacity_switch = ui.switch("Capacity view", on_change=on_data_change).bind_visibility_from(
            data_select, "value", backward=lambda v: v == "Online Train Count"
        )
        per_km_switch = ui.switch("Per-km", on_change=on_data_change).bind_visibility_from(
            data_select, "value", backward=lambda v: v == "Online Train Count"
        )
        max_switch = ui.switch("Add max marker", on_change=on_data_change).bind_text_from(
            data_select, "value",
            backward=lambda v: "Add min marker" if v == "Full-Distance Portion" else "Add max marker"
        )
        ui.label("Symbol:")
        tooltip_select = ui.select(["Hover", "None", "Auto", "All"], value="Hover", on_change=on_data_change)
        ui.label("Moving average:")
        moving_avg_input = ui.input(
            value="1", label="minutes", validation=valid_positive, on_change=on_data_change
        ).props("type=number").classes("w-20")

    train_chart = ui.echart({
        **get_chart_options(),
        "xAxis": {
            "type": "category", "name": "Time", "nameLocation": "middle", "nameGap": 25,
            "boundaryGap": False, "axisLabel": {}
        },
        "yAxis": {"type": "value", "name": "Train Count", "nameLocation": "middle", "nameGap": 45},
        "tooltip": {"trigger": "axis"},
        "dataZoom": [
            {
                "id": "dataZoomX",
                "type": "slider",
                "xAxisIndex": [0],
                "filterMode": "filter"
            },
            {
                "id": "dataZoomY",
                "type": "slider",
                "yAxisIndex": [0],
                "filterMode": "empty"
            }
        ]
    }).classes("h-200")
    train_chart.on("chart:legendselectchanged", lambda e: on_select_change(e.args["selected"]))
    train_chart.on("chart:legendselectall", lambda e: on_select_change(e.args["selected"]))
    train_chart.on("chart:legendinverseselect", lambda e: on_select_change(e.args["selected"]))
    on_data_change()


def speed_graph_data(
    city: City, train_dict: dict[str, list[Train]], *,
    view_metric: Literal["avg_dist", "dist"] = "avg_dist", full_only: bool = False
) -> dict[str, tuple[int, float, float]]:
    """ Return the graph dataset for speed-related statistics. Returns line -> (cnt, metric, avg speed) """
    result_dict: dict[str, tuple[int, float, float]] = {}
    for line_name, train_list in train_dict.items():
        selected_trains = [t for t in train_list if not full_only or t.is_full()]
        if not selected_trains:
            continue
        line = city.lines[line_name]
        if view_metric == "avg_dist":
            metric = line.total_distance() / 1000 / (len(line.stations) - (0 if line.loop else 1))
        else:
            metric = line.total_distance() / 1000
        result_dict[line_name] = (len(selected_trains), metric, average(t.speed() for t in selected_trains))
    return result_dict


@ui.refreshable
def display_speed_graph(city: City, *, data: StatsData | None = None) -> None:
    """ Display graph for speed data """
    if data is None:
        return

    last_graph_key: tuple | None = None
    def apply_graph(
        dataset: dict[str, tuple[int, float, float]], *,
        view_metric: Literal["avg_dist", "dist"],
        size_on: bool,
        full_only: bool
    ) -> None:
        """ Apply graph data to the EChart options """
        total_cnt = sum(x[0] for x in dataset.values())
        speed_graph.options["legend"]["data"] = [
            k + " (" + suffix_s("train", dataset[k][0]) + ")"
            for k in sorted(dataset.keys(), key=lambda x: city.lines[x].index)
        ] + ["Total (" + suffix_s("train", total_cnt) + ")"]
        speed_graph.options["xAxis"]["name"] = x_select.value + " (km)"
        if view_metric == "avg_dist":
            total_metric = 0 if total_cnt == 0 else sum(x[1] * x[0] for x in dataset.values()) / total_cnt
        else:
            total_metric = average((x[1] for x in dataset.values()), allow_empty=True)
        total_value = 0 if total_cnt == 0 else sum(x[2] * x[0] for x in dataset.values()) / total_cnt
        speed_graph.options["series"] = [
            {
                "name": line_name + " (" + suffix_s("train", cnt) + ")",
                "type": "scatter",
                "data": [(metric, value)],
                "itemStyle": {"color": city.lines[line_name].color or "#333"},
                "symbolSize": sqrt(cnt) if size_on else 10
            } for line_name, (cnt, metric, value) in sorted(dataset.items(), key=lambda x: city.lines[x[0]].index)
        ] + [{
            "name": "Total (" + suffix_s("train", total_cnt) + ")",
            "type": "scatter",
            "data": [(total_metric, total_value)],
            "itemStyle": {"color": "black"},
            "symbolSize": sqrt(total_cnt) if size_on else 10
        }]
        speed_graph.update()
        display_speed_table.refresh(full_only=full_only)

    async def refresh_graph(key: tuple) -> None:
        """ Refresh speed graph in the background """
        nonlocal last_graph_key

        view_metric: Literal["avg_dist", "dist"]
        if x_select.value == "Average Distance":
            view_metric = "avg_dist"
        else:
            view_metric = "dist"
        full_only = full_switch.value
        size_on = size_switch.value
        train_dict_snapshot = data.train_dict

        def build() -> dict[str, tuple[int, float, float]]:
            """ Build the speed graph dataset """
            return speed_graph_data(
                city, collect_directions(train_dict_snapshot),
                view_metric=view_metric, full_only=full_only,
            )

        dataset = await run.io_bound(build)
        if last_graph_key != key:
            return
        data.speed_cache_key = key
        data.speed_cache = dataset
        apply_graph(dataset, view_metric=view_metric, size_on=size_on, full_only=full_only)

    def on_data_change() -> None:
        """ Handle data switch changes """
        key = (
            x_select.value,
            full_switch.value,
            size_switch.value,
            tuple(sorted(data.info_data.lines.keys())),
        )
        nonlocal last_graph_key
        last_graph_key = key
        if data.speed_cache_key == key and data.speed_cache is not None:
            view_metric: Literal["avg_dist", "dist"]
            if x_select.value == "Average Distance":
                view_metric = "avg_dist"
            else:
                view_metric = "dist"
            apply_graph(
                data.speed_cache,
                view_metric=view_metric,
                size_on=size_switch.value,
                full_only=full_switch.value
            )
            return
        background_tasks.create_lazy(refresh_graph(key), name="stats_speed_graph")

    def on_select_change(selection: bool | dict[str, bool]) -> None:
        """ Handle select button changes """
        if isinstance(selection, bool):
            speed_graph.options["legend"]["selected"] = dict.fromkeys(speed_graph.options["legend"]["data"], selection)
        else:
            speed_graph.options["legend"]["selected"] = selection

    with ui.row().classes("w-full items-center justify-center"):
        x_select = ui.select([
            "Average Distance", "Total Distance"
        ], value="Average Distance", label="X-Axis Label", on_change=on_data_change)
        full_switch = ui.switch("Full-Distance only", on_change=on_data_change)
        size_switch = ui.switch("Train count as size", on_change=on_data_change)
        # Selection controls are available in the chart legend.

    speed_graph = ui.echart({
        **get_chart_options(),
        "xAxis": {"type": "value", "nameLocation": "middle", "nameGap": 25},
        "yAxis": {"type": "value", "name": "Average Speed (km/h)", "nameLocation": "middle", "nameGap": 45},
        "tooltip": {"trigger": "item"}
    }).classes("h-200")
    speed_graph.on("chart:legendselectchanged", lambda e: on_select_change(e.args["selected"]))
    speed_graph.on("chart:legendselectall", lambda e: on_select_change(e.args["selected"]))
    speed_graph.on("chart:legendinverseselect", lambda e: on_select_change(e.args["selected"]))
    on_data_change()

    ui.separator()
    display_speed_table(data.info_data.lines, data.info_data.station_lines, data.cur_date, train_dict=data.train_dict)


def calculate_train_rows(
    train_dict: dict[tuple[str, str], list[Train]], full_only: bool = False
) -> tuple[dict[tuple[str, str], dict[str, Train]], list[dict]]:
    """ Calculate rows for the train table """
    # Remove tied trains
    train_set_processed: dict[tuple[str, str, int, int], list[Train]] = {}
    train_id_dict: dict[tuple[str, str], dict[str, Train]] = {}
    for (line_name, direction), train_list in train_dict.items():
        train_id_dict[(line_name, direction)] = get_train_id(train_list)
        for train in train_list:
            if full_only and not train.is_full():
                continue
            key = (line_name, direction, train.distance(), train.duration())
            if key not in train_set_processed:
                train_set_processed[key] = []
            train_set_processed[key].append(train)

    rows = []
    for train_list in sorted(train_set_processed.values(), key=lambda x: x[0].speed(), reverse=True):
        start_train = min(train_list, key=lambda t: t.start_time_str())
        start_id = find_train_id(train_id_dict[(start_train.line.name, start_train.direction)], start_train)
        end_train = max(train_list, key=lambda t: t.last_time_str())
        end_id = find_train_id(train_id_dict[(end_train.line.name, end_train.direction)], end_train)
        row = {
            "tie": len(train_list),
            "speed": speed_str(start_train.speed()),
            "line": [get_line_row(start_train.line)],
            "line_sort": start_train.line.index,
            "direction": start_train.direction,
            "direction_sort": to_pinyin(start_train.direction)[0],
            "duration": format_duration(start_train.duration()),
            "duration_sort": start_train.duration(),
            "distance": distance_str(start_train.distance()),
            "start_id": (start_id, start_train.line.name, start_train.direction),
            "start_id_sort": to_pinyin(start_id)[0],
            "end_id": (end_id, end_train.line.name, end_train.direction),
            "end_id_sort": to_pinyin(end_id)[0],
            "start_station": get_station_row(start_train.real_start, start_train.line),
            "start_station_sort": to_pinyin(start_train.real_start)[0],
            "end_station": get_station_row(start_train.last_station(), start_train.line),
            "end_station_sort": to_pinyin(start_train.last_station())[0],
        }
        rows.append(row)
    return train_id_dict, rows


@ui.refreshable
def display_speed_table(
    lines: dict[str, Line], station_lines: dict[str, set[Line]], start_date: date, *,
    train_dict: dict[tuple[str, str], list[Train]] | None = None, full_only: bool = False
) -> None:
    """ Display table on trains """
    if train_dict is None:
        return
    train_id_dict: dict[tuple[str, str], dict[str, Train]] = {}
    table_key = (id(train_dict), full_only)
    with ui.row().classes("w-full items-center justify-between"):
        ui.label("Fastest/Slowest Trains").classes("text-xl font-semibold mt-6 mb-2")
        trains_search = ui.input("Search trains...")

    trains_table = ui.table(
        columns=[
            {"name": "tie", "label": "Tied", "field": "tie"},
            {"name": "speed", "label": "Speed", "field": "speed",
             ":sort": """(a, b, rowA, rowB) => {
                            return parseFloat(a) - parseFloat(b);
                         }"""},
            {"name": "line", "label": "Line", "field": "line", "align": "center",
             ":sort": """(a, b, rowA, rowB) => {
                        return rowA["line_sort"] - rowB["line_sort"];
                     }"""},
            {"name": "lineSort", "label": "Line Sort", "field": "line_sort", "sortable": False,
             "classes": "hidden", "headerClasses": "hidden"},
            {"name": "direction", "label": "Direction", "field": "direction", "align": "center",
             ":sort": """(a, b, rowA, rowB) => {
                        return rowA["direction_sort"].localeCompare(rowB["direction_sort"]);
                     }"""},
            {"name": "directionSort", "label": "Direction Sort", "field": "direction_sort", "sortable": False,
             "classes": "hidden", "headerClasses": "hidden"},
            {"name": "duration", "label": "Duration", "field": "duration",
             ":sort": """(a, b, rowA, rowB) => {
                            return parseFloat(rowA["duration_sort"]) - parseFloat(rowB["duration_sort"]);
                         }"""},
            {"name": "durationSort", "label": "Duration Sort", "field": "duration_sort", "sortable": False,
             "classes": "hidden", "headerClasses": "hidden"},
            {"name": "distance", "label": "Distance", "field": "distance",
             ":sort": """(a, b, rowA, rowB) => {
                            const parse = s => s.endsWith("km") ? parseFloat(s) * 1000 : parseFloat(s);
                            return parse(a) - parse(b);
                         }"""},
            {"name": "first", "label": "First Train", "field": "start_id",
             ":sort": """(a, b, rowA, rowB) => {
                            return rowA["start_id_sort"].localeCompare(rowB["start_id_sort"]);
                         }"""},
            {"name": "firstSort", "label": "First Train Sort", "field": "start_id_sort", "sortable": False,
             "classes": "hidden", "headerClasses": "hidden"},
            {"name": "last", "label": "Last Train", "field": "end_id",
             ":sort": """(a, b, rowA, rowB) => {
                            return rowA["end_id_sort"].localeCompare(rowB["end_id_sort"]);
                         }"""},
            {"name": "lastSort", "label": "Last Train Sort", "field": "end_id_sort", "sortable": False,
             "classes": "hidden", "headerClasses": "hidden"},
            {"name": "start", "label": "Start", "field": "start_station",
             ":sort": """(a, b, rowA, rowB) => {
                        return rowA["start_station_sort"].localeCompare(rowB["start_station_sort"]);
                     }"""},
            {"name": "startSort", "label": "Start Sort", "field": "start_station_sort", "sortable": False,
             "classes": "hidden", "headerClasses": "hidden"},
            {"name": "end", "label": "End", "field": "end_station",
             ":sort": """(a, b, rowA, rowB) => {
                        return rowA["end_station_sort"].localeCompare(rowB["end_station_sort"]);
                     }"""},
            {"name": "endSort", "label": "End Sort", "field": "end_station_sort", "sortable": False,
             "classes": "hidden", "headerClasses": "hidden"}
        ],
        column_defaults={"align": "right", "required": True, "sortable": True},
        rows=[],
        pagination=10
    )
    trains_table.props("loading")
    line_indexes = {line.index: line for line in lines.values()}
    trains_table.on("lineBadgeClick", lambda n: refresh_line_drawer(line_indexes[n.args], lines))
    trains_table.on("trainBadgeClick", lambda n: (
        None if (n.args[1], n.args[2]) not in train_id_dict or n.args[0] not in train_id_dict[(n.args[1], n.args[2])]
        else refresh_train_drawer(
            train_id_dict[(n.args[1], n.args[2])][n.args[0]], start_date, n.args[0],
            train_id_dict[(n.args[1], n.args[2])], station_lines
        )
    ))
    trains_table.on("stationBadgeClick", lambda n: refresh_station_drawer(n.args, station_lines))
    trains_table.add_slot("body-cell-line", get_line_html("line"))
    trains_table.add_slot("body-cell-first", """
<q-td key="first" :props="props" @click.stop="$parent.$emit('trainBadgeClick', props.value)" class="cursor-pointer">
    {{ props.value[0] }}
</q-td>
    """)
    trains_table.add_slot("body-cell-last", """
<q-td key="last" :props="props" @click.stop="$parent.$emit('trainBadgeClick', props.value)" class="cursor-pointer">
    {{ props.value[0] }}
</q-td>
    """)
    trains_table.add_slot("body-cell-start", get_station_html("start"))
    trains_table.add_slot("body-cell-end", get_station_html("end"))
    trains_search.bind_value(trains_table, "filter")

    async def load_rows(key: tuple[int, bool]) -> None:
        """ Load rows for the speed table in the background """
        nonlocal train_id_dict
        calc_result = await run.io_bound(calculate_train_rows, train_dict, full_only=full_only)
        train_id_dict, train_rows = calc_result
        if key != table_key:
            return
        if trains_table.is_deleted:
            return
        trains_table.rows = train_rows
        trains_table.update()
        trains_table.props(remove="loading")

    background_tasks.create_lazy(load_rows(table_key), name="stats_speed_table")


# Total hour duration: 3h, every 10min one circle => 19 circles, 0.05-0.95 every 0.05 is exactly 19
TOTAL_WIDTH = 1000
MAX_RADIUS = 0.475
CORE_RADIUS = 0.025
DELTA_PORTION = 0.025
SPLIT_MIN = 10
SPLIT_TOTAL = 3 * 60
BOLD_LINE = 3
STATION_RADIUS = DELTA_PORTION / 10 * TOTAL_WIDTH
CIRCULAR_RADIUS = 3
assert SPLIT_TOTAL // SPLIT_MIN == round((MAX_RADIUS - CORE_RADIUS) / DELTA_PORTION)

# The parallel view uses the same three-hour range, but expands each train into
# a horizontal rectangle. This avoids the visually narrower wedges near the center.
PLOT_LEFT, PLOT_RIGHT, BADGE_X = 130, 700, 750
PLOT_WIDTH = PLOT_RIGHT - PLOT_LEFT

# The circular wedges are ~8 px wide at the outer edge (475 px radius,
# one degree), so use the same visual weight for the horizontal blocks.
ROW_HEIGHT, ROW_GAP, ROW_TOP = 8, 16, 62
row_stride = ROW_HEIGHT + ROW_GAP


def to_radius(time_spec: TimeSpec, first_time: TimeSpec, *, use_first: bool) -> tuple[float, bool]:
    """ Convert from time to radius (return true if adjusted) """
    adjusted = False
    if (use_first and diff_time_tuple(time_spec, first_time) > 0) or (
        not use_first and diff_time_tuple(time_spec, first_time) < 0
    ):
        time_spec = first_time
        adjusted = True
    return (abs(
        to_minutes(*time_spec) - to_minutes(*first_time)
    ) / SPLIT_TOTAL * (MAX_RADIUS - CORE_RADIUS) + CORE_RADIUS) * TOTAL_WIDTH, adjusted


def to_x(time_spec: TimeSpec, first_time: TimeSpec, *, use_first: bool) -> float:
    """ Convert a time to the horizontal position used by the parallel layout. """
    radius, _ = to_radius(time_spec, first_time, use_first=use_first)
    time_portion = (radius / TOTAL_WIDTH - CORE_RADIUS) / (MAX_RADIUS - CORE_RADIUS)
    if use_first:
        time_portion = 1 - time_portion
    return PLOT_LEFT + time_portion * PLOT_WIDTH


def draw_circular_radar(
    ordered_trains: list[tuple[str, list[Train]]], first_time: TimeSpec, total_length: int, station_mapping: dict[str, int],
    *, use_first: bool, show_inner_text: bool, include_gap: bool
) -> tuple[list[str], list[tuple[float, float, str]], list[Train]]:
    """ Draw circular radar chart """
    elements: list[str] = []
    station_coords: list[tuple[float, float, str]] = []
    trains: list[Train] = []
    circle_spine_degree = 10
    text_delta = DELTA_PORTION / 5 * TOTAL_WIDTH

    # Insert radials and the time circles behind the train arcs.
    for radial_index in range(0, 360 // circle_spine_degree):
        x1, y1 = to_polar(
            TOTAL_WIDTH / 2, TOTAL_WIDTH / 2, CORE_RADIUS * TOTAL_WIDTH, radial_index * circle_spine_degree
        )
        x2, y2 = to_polar(
            TOTAL_WIDTH / 2, TOTAL_WIDTH / 2, MAX_RADIUS * TOTAL_WIDTH, radial_index * circle_spine_degree
        )
        elements.append(f"""
<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#333" stroke-width="1" />
            """)
    for circle_index in range(SPLIT_TOTAL // SPLIT_MIN + 1):
        portion = CORE_RADIUS + DELTA_PORTION * circle_index
        portion_radius = portion * TOTAL_WIDTH
        portion_time = add_min_tuple(first_time, (-SPLIT_MIN if use_first else SPLIT_MIN) * circle_index)
        stroke_width = 2 if circle_index % BOLD_LINE == 0 else 1
        fill = "#333" if circle_index == 0 else "none"
        elements.append(f"""
<circle cx="{TOTAL_WIDTH / 2}" cy="{TOTAL_WIDTH / 2}" r="{portion_radius}" fill="{fill}" stroke="#333" stroke-width="{stroke_width}" />
            """)
        if circle_index == 0:
            time_text = get_time_repr(portion_time[0]) + "~" if use_first else "~" + get_time_repr(portion_time[0])
            elements.append(f"""
<text x="{TOTAL_WIDTH / 2}" y="{TOTAL_WIDTH / 2}" dominant-baseline="middle" text-anchor="middle" fill="#666" font-family="monospace" font-size="12">{time_text}</text>
                """)
        elif circle_index % BOLD_LINE == 0:
            elements.append(f"""
<text x="{TOTAL_WIDTH / 2}" y="{TOTAL_WIDTH / 2 - portion_radius}" dominant-baseline="middle" text-anchor="middle" fill="#666" font-family="monospace" font-size="12">{get_time_repr(portion_time[0])}</text>
                """)

    # Populate lines, divide equally and leave one space in between.
    cur_index = 1
    for last_station, train_list in ordered_trains:
        for train in train_list:
            start_time, end_time = train.start_time(), train.last_time()
            start_station, end_station = train.real_start, train.last_station()
            if use_first:
                start_time, end_time = end_time, start_time
                start_station, end_station = end_station, start_station
            intersect_time = train.departure_time[last_station]
            radial = 360 * cur_index / total_length
            arc = draw_arc(
                TOTAL_WIDTH / 2, TOTAL_WIDTH / 2,
                to_radius(start_time, first_time, use_first=use_first)[0],
                to_radius(end_time, first_time, use_first=use_first)[0],
                radial - 0.5, radial + 0.5
            )
            color = train.line.color or "#333"
            x1, y1 = to_polar(TOTAL_WIDTH / 2, TOTAL_WIDTH / 2, to_radius(start_time, first_time, use_first=use_first)[0] - text_delta, radial)
            x2, y2 = to_polar(TOTAL_WIDTH / 2, TOTAL_WIDTH / 2, to_radius(end_time, first_time, use_first=use_first)[0] + text_delta, radial)
            xi, yi = to_polar(TOTAL_WIDTH / 2, TOTAL_WIDTH / 2, to_radius(intersect_time, first_time, use_first=use_first)[0], radial)

            # Place the line badge beyond the terminus label's rendered extent.
            terminus_font_size = 14
            is_near_vertical = (
                radial <= 360 / 8 or 360 - radial < 360 / 8 or abs(180 - radial) <= 360 / 8
            )
            if is_near_vertical:
                text_radial_extent = len(end_station) * terminus_font_size * (1.3 if get_native() else 1.15)
            else:
                text_radial_extent = chin_len(end_station) * terminus_font_size * 0.52
            xt, yt = to_polar(
                TOTAL_WIDTH / 2, TOTAL_WIDTH / 2,
                to_radius(end_time, first_time, use_first=use_first)[0] + text_delta + text_radial_extent + text_delta, radial
            )

            station_coords.append((xi, yi, last_station))
            trains.append(train)
            elements.append(f"""
<path d="{arc}" fill="{color}" stroke="none" class="cursor-pointer" id="train-arc-{len(trains) - 1}" />
                """)
            if show_inner_text and not to_radius(start_time, first_time, use_first=use_first)[1]:
                elements.append(draw_text(
                    x1, y1, radial, start_station,
                    f"fill=\"#333\" font-family=\"monospace\" font-size=\"10\" class=\"cursor-pointer\" id=\"station-{station_mapping[start_station]}\"", is_inner=True
                ))
            elements.append(draw_text(
                x2, y2, radial, end_station,
                f"fill=\"white\" font-family=\"monospace\" font-size=\"14\" class=\"cursor-pointer\" id=\"station-{station_mapping[end_station]}\""
            ))
            filter_id = "line2" if len(train.line.get_badge()) < 2 else "line"
            elements.append(draw_text(
                xt, yt, radial, train.line.get_badge(),
                f"filter=\"url(#{filter_id}-{train.line.index})\" fill=\"{get_text_color(color)}\" font-family=\"monospace\" font-size=\"12\" class=\"cursor-pointer\" id=\"line-{train.line.index}\"",
                force_upright=True
            ))
            cur_index += 1
        if include_gap:
            cur_index += 1
    return elements, station_coords, trains


def draw_parallel_radar(
    ordered_trains: list[tuple[str, list[Train]]], first_time: TimeSpec, total_length: int, station_mapping: dict[str, int],
    *, use_first: bool, include_gap: bool
) -> tuple[list[str], list[tuple[float, float, str]], list[Train], int]:
    """ Draw parallel radar chart """
    elements: list[str] = []
    station_coords: list[tuple[float, float, str]] = []
    trains: list[Train] = []
    svg_height = max(160, ROW_TOP + total_length * row_stride + 34)

    # Vertical grid lines retain the circular view's ten-minute cadence.
    for time_index in range(SPLIT_TOTAL // SPLIT_MIN + 1):
        grid_portion = time_index / (SPLIT_TOTAL // SPLIT_MIN)
        if use_first:
            grid_portion = 1 - grid_portion
        grid_x = PLOT_LEFT + grid_portion * PLOT_WIDTH
        portion_time = add_min_tuple(first_time, (-SPLIT_MIN if use_first else SPLIT_MIN) * time_index)
        stroke_width = 2 if time_index % BOLD_LINE == 0 else 1
        elements.append(f"""
<line x1="{grid_x}" y1="38" x2="{grid_x}" y2="{svg_height - 20}" stroke="#333" stroke-width="{stroke_width}" stroke-opacity="0.45" />
            """)
        if time_index % BOLD_LINE == 0:
            elements.append(f"""
<text x="{grid_x}" y="22" text-anchor="middle" fill="#666" font-family="monospace" font-size="12">{get_time_repr(portion_time[0])}</text>
                """)

    cur_index = 1
    for last_station, train_list in ordered_trains:
        for train in train_list:
            start_time, end_time = train.start_time(), train.last_time()
            start_station, end_station = train.real_start, train.last_station()
            if use_first:
                start_time, end_time = end_time, start_time
                start_station, end_station = end_station, start_station
            intersect_time = train.departure_time[last_station]
            start_x = to_x(start_time, first_time, use_first=use_first)
            end_x = to_x(end_time, first_time, use_first=use_first)
            intersect_x = to_x(intersect_time, first_time, use_first=use_first)
            y = ROW_TOP + (cur_index - 1) * row_stride
            block_x = min(start_x, end_x)
            block_width = max(2, abs(end_x - start_x))
            color = train.line.color or "#333"

            station_coords.append((intersect_x, y + ROW_HEIGHT / 2, last_station))
            trains.append(train)
            elements.append(f"""
<rect x="{block_x}" y="{y}" width="{block_width}" height="{ROW_HEIGHT}" rx="2" fill="{color}" class="cursor-pointer" id="train-arc-{len(trains) - 1}" />
                """)
            start_on_left = start_x <= end_x
            elements.append(f"""
<text x="{start_x + (-7 if start_on_left else 7)}" y="{y + ROW_HEIGHT / 2}" dominant-baseline="middle" text-anchor="{'end' if start_on_left else 'start'}" fill="white" font-family="monospace" font-size="14" class="cursor-pointer" id="station-{station_mapping[start_station]}">{start_station}</text>
                """)
            end_on_right = end_x >= start_x
            elements.append(f"""
<text x="{end_x + (7 if end_on_right else -7)}" y="{y + ROW_HEIGHT / 2}" dominant-baseline="middle" text-anchor="{'start' if end_on_right else 'end'}" fill="white" font-family="monospace" font-size="14" class="cursor-pointer" id="station-{station_mapping[end_station]}">{end_station}</text>
<text x="{BADGE_X}" y="{y + ROW_HEIGHT / 2}" dominant-baseline="middle" text-anchor="middle" filter="url(#{'line2' if len(train.line.get_badge()) < 2 else 'line'}-{train.line.index})" fill="{get_text_color(color)}" font-family="monospace" font-size="12" class="cursor-pointer" id="line-{train.line.index}">{train.line.get_badge()}</text>
                """)
            cur_index += 1
        if include_gap:
            cur_index += 1
    return elements, station_coords, trains, svg_height


@ui.refreshable
def final_train_radar(
    city: City, *, base_info: tuple[Line | None, str | None, str | None] | None = None,
    train_dict: dict[tuple[str, str], list[Train]], start_date: date,
    use_first: bool = True, show_all_dir: bool = False, full_only: bool = False, show_ending: bool = False,
    show_inner_text: bool = True, show_station_orbs: bool = True, save_image: bool = False,
    layout_mode: Literal["Circular", "Parallel"] = "Circular",
    sort_trains: Literal["None", "Intersect", "Start", "End"] = "None"
) -> None:
    """ Display a radar graph for final trains in a circular or parallel layout """
    if base_info is None or len(train_dict) == 0:
        return
    base_line, base_direction, base_station = base_info
    if base_line is None:
        assert base_direction is None and base_station is None, (base_line, base_direction, base_station)
    elif base_direction not in base_line.directions or (
        base_station is not None and base_station not in base_line.stations
    ):
        return

    # First, gather the desired last train for each line+direction
    # Format: intersect_station -> list of train, list length = 1 or 2 each line
    # Selection criteria:
    # 1. Determine the direction
    #    - If the intersection is the terminus, the only available direction
    #    - Otherwise, use both directions
    # 2. Get the last train in this direction. Get both full-distance last and true last if not "both direction"
    last_dict: dict[str, list[Train]] = {}
    train_id_dicts: dict[tuple[str, str], dict[str, Train]] = {}
    defs: list[str] = []
    for line in city.lines.values():
        color = line.color or "#333"
        defs.append(f"""
    <filter x="-10%" y="-10%" width="120%" height="120%" id="line-{line.index}">
      <feFlood flood-color="{color}" result="bg" />
      <feMerge>
        <feMergeNode in="bg"/>
        <feMergeNode in="SourceGraphic"/>
        <feComposite in="SourceGraphic" operator="xor" />
      </feMerge>
    </filter>
    <filter x="-50%" y="-10%" width="200%" height="120%" id="line2-{line.index}">
      <feFlood flood-color="{color}" result="bg" />
      <feMerge>
        <feMergeNode in="bg"/>
        <feMergeNode in="SourceGraphic"/>
        <feComposite in="SourceGraphic" operator="xor" />
      </feMerge>
    </filter>
        """)
    for (line_name, direction), train_list in train_dict.items():
        if base_line is not None and line_name == base_line.name:
            continue
        line = city.lines[line_name]
        stations = line.direction_stations(direction)
        intersections = [s for s in line.stations if base_line in city.station_lines[s]]
        if len(intersections) == 0 and base_line is not None:
            continue
        elif len(intersections) == 1 and not line.loop:
            if use_first and intersections[0] == stations[0] and not show_all_dir:
                continue
            if not use_first and intersections[0] == stations[-1] and not show_all_dir:
                continue

        if show_all_dir:
            candidates = intersections[:]
        elif base_line is None:
            candidates = list({t.real_start for t in train_list} | {t.real_end for t in train_list})
        else:
            def intersection_key(station: str, *, ln: str = line_name, d: str = direction) -> int:
                """ Return the direction station index for sorting intersections """
                return city.lines[ln].direction_stations(d).index(station)
            candidates = [(min if use_first else max)(intersections, key=intersection_key)]
        for last_station in candidates:
            train_list = get_train_list(
                line, direction, None if base_line is None else last_station, train_dict,
                full_only=full_only
            )
            train_id_dicts[(line_name, direction)] = get_train_id(train_list)
            filtered_list = [
                t for t in train_list if last_station in t.arrival_time and last_station not in t.skip_stations and
                (base_line is None or is_possible_to_board(t, last_station, show_ending=show_ending, reverse=use_first))
            ]
            if len(filtered_list) == 0:
                continue
            if last_station not in last_dict:
                last_dict[last_station] = []
            def departure_key(inner_train: Train, *, ls: str = last_station) -> str:
                """ Return departure time string for sorting trains """
                return get_time_str(*inner_train.departure_time[ls])
            last_train = (min if use_first else max)(filtered_list, key=departure_key)
            last_dict[last_station].append(last_train)
            last_full = (min if use_first else max)(
                [t for t in filtered_list if t.is_full()],
                key=departure_key
            )
            diff = diff_time_tuple(last_full.departure_time[last_station], last_train.departure_time[last_station])
            if last_full != last_train and ((use_first and diff > 0) or (not use_first and diff < 0)):
                last_dict[last_station].append(last_full)

    # Prepare station <-> id mapping
    station_list = list(city.station_lines.keys())
    station_mapping = {s: i for i, s in enumerate(station_list)}
    line_mapping = {l.index: l for l in city.lines.values()}

    # Find last, snap to next 30min
    last_time = (min if use_first else max)(
        [(t.start_time() if use_first else t.last_time()) for tl in last_dict.values() for t in tl],
        key=lambda x: get_time_str(*x)
    )
    real_last = from_minutes(
        (to_minutes(*last_time) // (BOLD_LINE * SPLIT_MIN) + (0 if use_first else 1)) * (BOLD_LINE * SPLIT_MIN)
    )
    first_time = add_min_tuple(real_last, SPLIT_TOTAL if use_first else -SPLIT_TOTAL)

    # Determine base station and color
    base_color = base_line.color if base_line is not None and base_line.color is not None else "#333"
    base_stations = [] if base_line is None else base_line.direction_stations(base_direction)
    base_index = 0 if base_station is None or len(base_stations) == 0 else base_stations.index(base_station)
    if sort_trains == "None":
        assert base_line is not None, base_line
        ordered_trains = sorted(
            last_dict.items(),
            key=lambda x: shift_max(base_stations.index(x[0]), base_index, len(base_stations))
        )
    elif sort_trains == "Intersect":
        assert base_line is not None, base_line
        ordered_trains = sorted(
            unique_on([(s, [t]) for s, tl in last_dict.items() for t in tl], lambda x: repr(x[1][0])),
            key=lambda x: get_time_str(*x[1][0].departure_time[x[0]])
        )
    else:
        assert sort_trains in ["Start", "End"], sort_trains
        ordered_trains = sorted(
            unique_on([(s, [t]) for s, tl in last_dict.items() for t in tl], lambda x: repr(x[1][0])),
            key=lambda x: (x[1][0].start_time_str() if sort_trains == "Start" else x[1][0].last_time_str())
        )
    total_length = sum(len(x) for _, x in ordered_trains) + (
        0 if sort_trains != "None" else len({x[0] for x in ordered_trains}) - 1
    ) + (1 if layout_mode == "Circular" else 0)

    if layout_mode == "Circular":
        elements, station_coords, trains = draw_circular_radar(
            ordered_trains, first_time, total_length, station_mapping,
            use_first=use_first, show_inner_text=show_inner_text, include_gap=(sort_trains == "None")
        )
        svg_height = TOTAL_WIDTH
    else:
        elements, station_coords, trains, svg_height = draw_parallel_radar(
            ordered_trains, first_time, total_length, station_mapping,
            use_first=use_first, include_gap=(sort_trains == "None")
        )

    # Link all the station intersections in their base-line order.
    if show_station_orbs and base_line is not None:
        if base_line.loop and layout_mode == "Circular":
            station_coords.append(station_coords[0])
        for (x1, y1, _), (x2, y2, _) in zip(station_coords, station_coords[1:]):
            elements.append(f"""
<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{base_color}" stroke-width="1" stroke-opacity="0.3" />
            """)
        element_radius = STATION_RADIUS if layout_mode == "Circular" else CIRCULAR_RADIUS
        for xi, yi, s in station_coords:
            elements.append(f"""
<circle cx="{xi}" cy="{yi}" r="{element_radius}" fill="white" stroke="{base_color}" stroke-width="1" class="cursor-pointer" id="station-{station_mapping[s]}" />
            """)

    def handle_click(clicked_id: str) -> None:
        """ Handle SVG click event """
        if clicked_id.startswith("train-arc"):
            clicked_train = trains[int(clicked_id[10:].strip())]
            train_id_dict = train_id_dicts[(clicked_train.line.name, clicked_train.direction)]
            train_id = find_train_id(train_id_dict, clicked_train)
            refresh_train_drawer(clicked_train, start_date, train_id, train_id_dict, city.station_lines)
        elif clicked_id.startswith("station"):
            clicked_station = station_list[int(clicked_id[8:].strip())]
            refresh_station_drawer(clicked_station, city.station_lines)
        elif clicked_id.startswith("line"):
            clicked_line = line_mapping[int(clicked_id[5:].strip())]
            refresh_line_drawer(clicked_line, city.lines)

    svg_html = f"""
<svg viewBox="0 0 {TOTAL_WIDTH} {svg_height}" data-radar-graph="true" data-radar-width="{TOTAL_WIDTH}" data-radar-height="{svg_height}" xmlns="http://www.w3.org/2000/svg">
    <defs>
    """ + "\n".join(defs) + "</defs>" + "\n".join(
        elements
    ) + "</svg>"
    ui.html(svg_html, sanitize=False).classes("w-full h-full").on(
        "click", handler=lambda e: handle_click(e.args["id"]), js_handler="""(event) => {
    if (event.target.id !== "") emit({id: event.target.id});
}"""
    )
    if save_image:
        ui.download.content(svg_html, "radar.svg", "image/svg+xml")
