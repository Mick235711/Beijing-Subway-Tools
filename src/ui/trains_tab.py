#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Frontend - Main Page - Trains Tab """

# Libraries
from datetime import date
from typing import Literal

from nicegui import background_tasks, binding, run, ui

from src.city.city import City
from src.city.line import Line
from src.city.through_spec import ThroughSpecEntry
from src.city.train_route import TrainRoute, route_dist
from src.common.common import distance_str, suffix_s, to_pinyin, format_duration, speed_str, average
from src.routing.train import parse_trains, Train, get_train_id
from src.timetable.timetable import route_stations, route_skip_stations
from src.ui.common import get_line_selector_options, get_direction_selector_options, get_date_input, get_default_line, \
    get_default_direction, ROUTE_TYPES, get_station_row, get_station_html
from src.ui.drawers import get_line_badge, get_station_badge, refresh_line_drawer, refresh_station_drawer, \
    refresh_train_drawer, CARD_CAPTION, CARD_TEXT
from src.ui.info_tab import InfoData


@binding.bindable_dataclass
class TrainsData:
    """ Data for the train tab """
    info_data: InfoData
    line: str
    direction: str
    cur_date: date
    cur_mode: Literal["single", "combination"]
    train_list: list[Train]
    train_list_key: tuple[str, str, date, Literal["single", "combination"]] | None


def get_train_list(city: City, data: TrainsData) -> list[Train]:
    """ Get a list of trains """
    train_dict = parse_trains(city.lines[data.line], only_direction={data.direction})[data.direction]
    train_list: list[Train] | None = None
    for date_group, inner_list in train_dict.items():
        if city.lines[data.line].date_groups[date_group].covers(data.cur_date):
            train_list = inner_list[:]
            break
    assert train_list is not None, (data.line, data.cur_date)
    return train_list


def trains_tab(city: City, data: TrainsData) -> None:
    """ Train tab for the main page """
    selected_routes: set[str] = set()
    show_options = ["Train Count", "Transfer", "Station Code", "Icon", "Compact Mode"]
    show_station_code = True
    show_select: ui.select | None = None
    with ui.row().classes("items-center justify-between"):
        def apply_train_list(inner_train_list: list[Train]) -> None:
            """ Apply train list to UI """
            route_timeline.refresh(
                station_lines=data.info_data.station_lines,
                line=city.lines[data.line], direction=data.direction, cur_date=data.cur_date,
                train_list=inner_train_list, highlight_routes=selected_routes, route_mode=data.cur_mode
            )
            route_table.refresh(
                station_lines=data.info_data.station_lines,
                line=city.lines[data.line], direction=data.direction, cur_date=data.cur_date,
                train_list=inner_train_list, selected_routes=selected_routes, route_mode=data.cur_mode
            )
            train_table.refresh(
                station_lines=data.info_data.station_lines, start_date=data.cur_date,
                full_list=inner_train_list,
                train_list=filter_trains_by_routes(inner_train_list, selected_routes, route_mode=data.cur_mode)
            )

        async def refresh_trains() -> None:
            """ Refresh train list in the background """
            loading.set_visibility(True)
            line = data.line
            direction = data.direction
            cur_date = data.cur_date
            cur_mode = data.cur_mode
            key = (line, direction, cur_date, cur_mode)
            snapshot = TrainsData(data.info_data, line, direction, cur_date, cur_mode, [], key)
            inner_train_list = await run.io_bound(get_train_list, city, snapshot)
            if (line, direction, cur_date, cur_mode) != (data.line, data.direction, data.cur_date, data.cur_mode):
                loading.set_visibility(False)
                return
            data.train_list = inner_train_list
            data.train_list_key = key
            apply_train_list(data.train_list)
            loading.set_visibility(False)

        def on_any_change() -> None:
            """ Update the train list based on current data """
            key = (data.line, data.direction, data.cur_date, data.cur_mode)
            if data.train_list_key == key:
                apply_train_list(data.train_list)
                return
            background_tasks.create_lazy(refresh_trains(), name="trains_tab_refresh")

        def on_direction_change(direction: str | None = None) -> None:
            """ Update the data based on selection states """
            if len(data.info_data.lines) == 0:
                select_direction.set_options([])
                select_direction.set_value(None)
                select_direction.clear()
                return

            direction_temp = direction or select_direction.value
            if direction_temp not in city.lines[data.line].directions:
                direction_temp = get_default_direction(city.lines[data.line])
            data.direction = direction_temp

            select_direction.set_options(get_direction_selector_options(city.lines[data.line]))
            select_direction.set_value(data.direction)
            select_direction.update()
            on_any_change()

        def on_line_change(line: str | None = None, direction: str | None = None) -> None:
            """ Update the data based on selection states """
            if len(data.info_data.lines) == 0:
                select_line.clear()
                on_direction_change()
                return

            line_temp = line or select_line.value
            if line_temp is None:
                line_temp = get_default_line(data.info_data.lines).name
            data.line = line_temp

            if show_select is not None:
                options = [option for option in show_options if option != "Station Code" or city.lines[data.line].code is not None]
                selected = [
                    option for option in options
                    if (show_station_code if option == "Station Code" else option in show_select.value)
                ]
                show_select.set_options(options, value=selected)

            select_line.set_options(get_line_selector_options(data.info_data.lines))
            select_line.set_value(data.line)
            with select_line.add_slot("selected"):
                get_line_badge(city.lines[data.line])
            select_line.update()
            on_direction_change(direction)

        def on_date_change(new_date: date) -> None:
            """ Update the current date and refresh the train list """
            data.cur_date = new_date
            on_any_change()

        def on_mode_change() -> None:
            """ Update the current mode and refresh the train list """
            data.cur_mode = select_mode.value.lower()
            on_any_change()

        data.info_data.on_line_change.append(lambda: on_line_change(data.line, data.direction))

        ui.label("Viewing trains for line ")
        select_line = ui.select([]).props("use-chips options-html").on_value_change(on_line_change)
        ui.label(" in direction ")
        select_direction = ui.select([]).props("options-html").on_value_change(on_direction_change)
        ui.label(" on date ")
        get_date_input(on_date_change, label=None)
        ui.label(" with route mode ")
        select_mode = ui.toggle(["Single", "Combination"], value="Single").on_value_change(on_mode_change)
        loading = ui.spinner(size="lg").classes("ml-2")
        loading.set_visibility(False)
        on_line_change()

    with ui.row():
        with ui.card():
            with ui.card_section():
                ui.label("Stations").classes(CARD_CAPTION)
                ui.label().bind_text_from(
                    data, "line",
                    backward=lambda l: str(len(city.lines[l].stations))
                ).classes(CARD_TEXT)

        with ui.card():
            with ui.card_section():
                ui.label("Full Distance").classes(CARD_CAPTION)
                ui.label().bind_text_from(
                    data, "train_list",
                    backward=lambda _: distance_str(city.lines[data.line].total_distance(data.direction))
                ).classes(CARD_TEXT)

        with ui.card():
            ui.tooltip().bind_text_from(
                data, "train_list",
                backward=lambda tl: ("Route combinations: " + str(len({t.routes_str() for t in tl})))
            )
            with ui.card_section():
                ui.label("# Routes").classes(CARD_CAPTION)
                ui.label().bind_text_from(
                    data, "train_list",
                    backward=lambda _: str(len(city.lines[data.line].train_routes[data.direction]))
                ).classes(CARD_TEXT)

        with ui.card():
            with ui.card_section():
                ui.label("# Trains").classes(CARD_CAPTION)
                ui.label().bind_text_from(
                    data, "train_list",
                    backward=lambda tl: str(len(tl))
                ).classes(CARD_TEXT)

        with ui.card():
            with ui.card_section():
                ui.label("Average Speed").classes(CARD_CAPTION)
                ui.label().bind_text_from(
                    data, "train_list",
                    backward=lambda tl: ("N/A" if len(tl) == 0 else speed_str(average(t.speed() for t in tl)))
                ).classes(CARD_TEXT)

        ui.separator()
        with ui.row().classes("w-full justify-between"):
            train_list: list[Train] = []
            with ui.column():
                with ui.row().classes("w-full items-center justify-between mt-5 mb-2"):
                    ui.label("Train Routes Diagram").classes("text-xl font-semibold")
                    def on_show_change() -> None:
                        """ Keep display options ordered and refresh the diagram """
                        nonlocal show_station_code
                        assert show_select is not None
                        selected = [option for option in show_options if option in show_select.value]
                        if selected != show_select.value:
                            show_select.set_value(selected)
                            return
                        if city.lines[data.line].code is not None:
                            show_station_code = "Station Code" in selected
                        route_timeline.refresh(
                            show_train_count="Train Count" in selected,
                            show_transfer="Transfer" in selected,
                            show_station_code=show_station_code,
                            show_icon="Icon" in selected,
                            compact="Compact Mode" in selected
                        )

                    available_options = [
                        option for option in show_options
                        if option != "Station Code" or city.lines[data.line].code is not None
                    ]
                    show_select = ui.select(
                        available_options, value=[option for option in available_options if option != "Compact Mode"],
                        label="Show Info", multiple=True,
                        on_change=on_show_change
                    ).props("use-chips").classes("min-w-64")
                route_timeline(
                    city, station_lines=data.info_data.station_lines,
                    line=city.lines[data.line], direction=data.direction, cur_date=data.cur_date,
                    train_list=train_list, highlight_routes=selected_routes, route_mode=data.cur_mode
                )

            with ui.column():
                route_table(
                    city, station_lines=data.info_data.station_lines,
                    line=city.lines[data.line], direction=data.direction, cur_date=data.cur_date,
                    train_list=train_list, selected_routes=selected_routes, route_mode=data.cur_mode
                )
                train_table(
                    station_lines=data.info_data.station_lines, start_date=data.cur_date,
                    full_list=train_list, train_list=train_list
                )


def get_through(
    city: City, lines: dict[str, Line],
    line: Line, direction: str, cur_date: date, route: list[TrainRoute]
) -> tuple[bool, tuple[ThroughSpecEntry | None, ThroughSpecEntry | None]]:
    """ Get through route corresponding to a single route """
    matched_list: list[tuple[ThroughSpecEntry | None, ThroughSpecEntry | None]] = []
    for spec in city.through_specs:
        if not all(l.name in lines for l, *_ in spec.spec):
            continue
        for i, (spec_line, spec_direction, spec_dg, spec_route) in enumerate(spec.spec):
            if line.name == spec_line.name and direction == spec_direction and spec_dg.covers(cur_date) and\
                    spec_route.name in {r.name for r in route}:
                matched_list.append((None if i == 0 else spec.spec[i - 1],
                                     None if i == len(spec.spec) - 1 else spec.spec[i + 1]))
    if len(matched_list) == 0:
        return False, (None, None)
    assert len(matched_list) == 1, (line, direction, route, matched_list)
    return True, matched_list[0]


def get_route_table(
    train_list: list[Train], *, route_mode: Literal["single", "combination"] = "single"
) -> dict[str, list[TrainRoute]]:
    """ Get train route """
    routes: dict[str, list[TrainRoute]] = {}
    for train in train_list:
        if route_mode == "single":
            for route in train.routes:
                routes[route.name] = [route]
        elif route_mode == "combination":
            routes[train.routes_str()] = train.routes[:]
        else:
            assert False, route_mode
    return routes


def route_matches(
    route_name: str, train: Train, *, route_mode: Literal["single", "combination"] = "single"
) -> bool:
    """ Determine if the routes descriptor matches the train """
    if route_mode == "single":
        return route_name in {r.name for r in train.routes}
    elif route_mode == "combination":
        return route_name == train.routes_str()
    else:
        assert False, route_mode


def filter_trains_by_routes(
    train_list: list[Train], selected_routes: set[str],
    *, route_mode: Literal["single", "combination"] = "single"
) -> list[Train]:
    """ Filter trains to those matching the selected route descriptors """
    if len(selected_routes) == 0:
        return train_list[:]
    return [
        train for train in train_list
        if any(route_matches(route_name, train, route_mode=route_mode) for route_name in selected_routes)
    ]


def diagram_station_groups(
    stations: list[str], routes: list[list[str]], icon_stations: set[str], *, compact: bool
) -> list[tuple[int, int]]:
    """ Group eligible consecutive station indices into half-open intervals """
    if not compact:
        return [(i, i + 1) for i in range(len(stations))]
    protected = {0, len(stations) - 1}
    for route in routes:
        start = stations.index(route[0])
        protected.update((start, start + len(route) - 1))
    protected.update(i for i, station in enumerate(stations) if station in icon_stations)
    groups: list[tuple[int, int]] = []
    i = 0
    while i < len(stations):
        end = i + 1
        if i not in protected:
            while end < len(stations) and end not in protected:
                end += 1
        groups.append((i, end))
        i = end
    return groups


@ui.refreshable
def route_timeline(
    city: City, *, station_lines: dict[str, set[Line]], line: Line, direction: str, cur_date: date,
    train_list: list[Train], show_train_count: bool = True, show_transfer: bool = True, show_icon: bool = True,
    show_station_code: bool = True,
    highlight_routes: set[str] | None = None, route_mode: Literal["single", "combination"] = "single",
    compact: bool = False
) -> None:
    """ Create timelines for train routes """
    current_selection: set[str] = set() if highlight_routes is None else highlight_routes
    def handle_click(clicked_route: str) -> None:
        """ Handle timeline click events """
        if clicked_route in current_selection:
            current_selection.remove(clicked_route)
        else:
            current_selection.add(clicked_route)
        route_table.refresh(selected_routes=current_selection)
        on_route_selection_change(train_list, current_selection, route_mode=route_mode)

    lines = {l.name: l for ls in station_lines.values() for l in ls}
    stations = line.direction_stations(direction)
    routes = get_route_table(train_list, route_mode=route_mode)
    diagram_routes = []
    for route in routes.values():
        physical = route_stations(route)[0]
        skipped_set = route_skip_stations(route)
        stops = [station for station in physical if station not in skipped_set]
        diagram_routes.extend([physical, physical[physical.index(stops[0]):physical.index(stops[-1]) + 1]])
    groups = diagram_station_groups(
        stations, diagram_routes,
        {station for station in stations if line.station_badges[line.stations.index(station)]} if show_icon else set(),
        compact=compact
    )

    with ui.row().classes("items-baseline gap-x-0 train-tab-timeline-parent"):
        train_tally = 0
        dim = len(current_selection) > 0 and all(
            r != line.direction_base_route[direction].name for r in current_selection
        )
        entry_before, entry_after = get_through(
            city, lines, line, direction, cur_date, [line.direction_base_route[direction]]
        )[1]
        timeline_color = "gray-50/10" if dim else f"line-{line.index}"
        with ui.timeline(color=timeline_color).classes("w-auto cursor-pointer").on(
            "click", lambda: handle_click(line.direction_base_route[direction].name)
        ):
            for group_index, (i, end) in enumerate(groups):
                station = stations[i]
                collapsed = end - i > 1
                next_collapsed = group_index + 1 < len(groups) and groups[group_index + 1][1] - end > 1
                for tally_station in stations[i:end]:
                    train_tally += len([t for t in train_list if t.real_start == tally_station])
                    train_tally -= len([t for t in train_list if t.real_end == tally_station])
                express_icon = line.station_badges[line.stations.index(station)]
                through_end = i == len(stations) - 1 and entry_after is not None
                through_start = i == 0 and entry_before is not None
                loop_marker = line.loop and (i == 0 or i == len(stations) - 1) and not (through_end or through_start)
                if through_end or through_start:
                    express_icon = "south"
                elif loop_marker:
                    express_icon = line.get_direction_icon(direction)
                with ui.timeline_entry(
                    icon=" " if collapsed else (express_icon if show_icon or through_end or through_start or loop_marker else None)
                ) as entry:
                    if through_end or through_start:
                        entry.classes("through-station-dot")
                        if show_icon and line.station_badges[line.stations.index(station)] is not None:
                            entry.classes("through-station-icon-row")
                    if loop_marker:
                        entry.classes("loop-station-dot")
                        if show_icon and line.station_badges[line.stations.index(station)] is not None:
                            entry.classes("loop-station-icon-row")
                    if collapsed:
                        entry.classes("collapsed-station-dot").style(f'--collapsed-count: "{end - i}"')
                    if show_train_count and not collapsed and not next_collapsed and i != len(stations) - 1:
                        ui.label(suffix_s("train", train_tally)).on("click.stop", lambda: None)
                with entry.add_slot("title"):
                    with ui.column().classes("gap-y-1 items-end relative"):
                        with ui.row().classes("items-center gap-1" + (" invisible" if collapsed else "")):
                            get_station_badge(
                                station, line, show_badges=False, show_code_badges=show_station_code,
                                show_line_badges=False
                            )
                        if collapsed and show_train_count:
                            ui.label(suffix_s("train", train_tally)).classes("absolute right-0 top-0 whitespace-nowrap").style(
                                "font-size: 14px; font-weight: normal"
                            ).on("click.stop", lambda: None)
                        if not collapsed and show_transfer and len(station_lines[station]) > 1:
                            with ui.row().classes("items-center gap-x-1"):
                                for line2 in sorted(station_lines[station], key=lambda l: l.index):
                                    if line2.name == line.name:
                                        continue
                                    get_line_badge(line2, show_name=False, add_click=True)

        for route_name, route in sorted(routes.items(), key=lambda r: line.route_sort_key(direction, r[1])):
            if route_name == line.direction_base_route[direction].name:
                continue
            entry_before, entry_after = get_through(city, lines, line, direction, cur_date, route)[1]
            dim = len(current_selection) > 0 and route_name not in current_selection
            timeline_color = "gray-50/10" if dim else f"line-{line.index}"
            is_loop = all(r.loop for r in route)
            orig_stations = route_stations(route)[0]
            skip_stations = route_skip_stations(route)
            stops = [s for s in orig_stations if s not in skip_stations]
            service_start, service_end = stops[0], stops[-1]
            inner_stations = orig_stations[:]
            start_index = stations.index(inner_stations[0])
            service_start_index, service_end_index = stations.index(service_start), stations.index(service_end)
            if start_index != 0:
                inner_stations = stations[:start_index] + inner_stations
            with ui.timeline(color=timeline_color).classes("w-auto"):
                for group_index, (i, end) in enumerate(groups):
                    if i >= len(inner_stations):
                        break
                    station = inner_stations[i]
                    collapsed = end - i > 1
                    next_collapsed = group_index + 1 < len(groups) and groups[group_index + 1][1] - end > 1
                    express_icon = line.station_badges[line.stations.index(station)]
                    through_end = i == service_end_index and entry_after is not None
                    through_start = i == service_start_index and entry_before is not None
                    loop_marker = line.loop and not (through_end or through_start) and (
                        (i == 0 and orig_stations[0] == stations[0] and all(r.starts_with is None for r in route)) or
                        (i == len(inner_stations) - 1 and orig_stations[-1] == stations[-1] and is_loop)
                    )
                    if through_end or through_start:
                        express_icon = "south"
                    elif loop_marker:
                        express_icon = line.get_direction_icon(direction)
                    skipped = station in skip_stations and not collapsed
                    stopped = not (collapsed or skipped or through_end or through_start or loop_marker) and any(
                        r.stopping_times.get(station, 0) > 0 for r in route
                    )
                    if collapsed:
                        display_icon: str | None = " "
                    elif skipped:
                        display_icon = "keyboard_double_arrow_down"
                    elif stopped:
                        display_icon = "pause"
                    else:
                        display_icon = express_icon if show_icon or through_end or through_start or loop_marker else None
                    with ui.timeline_entry(
                        icon=display_icon,
                        color=(
                            "invisible" if i < start_index else
                            "gray-50/10" if i < service_start_index or i > service_end_index else None
                        )
                    ).style("padding-right: 10px !important") as entry:
                        if i == service_end_index and i < len(inner_stations) - 1:
                            entry.classes("empty-movement-after")
                        if (through_end or through_start) and not skipped:
                            entry.classes("through-station-dot")
                            if show_icon and line.station_badges[line.stations.index(station)] is not None:
                                entry.classes("through-station-icon-row")
                        if loop_marker and not skipped:
                            entry.classes("loop-station-dot")
                            if show_icon and line.station_badges[line.stations.index(station)] is not None:
                                entry.classes("loop-station-icon-row")
                        if i >= start_index:
                            entry.on("click", lambda r=route_name: handle_click(r)).classes("cursor-pointer")
                        if collapsed:
                            total_stopped = sum(s not in skip_stations for s in inner_stations[i:end])
                            entry.classes("collapsed-station-dot").style(f'--collapsed-count: "{total_stopped}"')
                        elif skipped:
                            entry.classes("skipped-station-dot")
                            if show_icon and line.station_badges[line.stations.index(station)] is not None:
                                entry.classes("skipped-station-icon-row")
                        elif stopped:
                            entry.classes("stopped-station-dot")
                            if show_icon and line.station_badges[line.stations.index(station)] is not None:
                                entry.classes("stopped-station-icon-row")
                        if show_train_count and not collapsed and not next_collapsed and i != len(inner_stations) - 1:
                            ui.label("train").classes("invisible text-nowrap w-0")
                    with entry.add_slot("title"):
                        with ui.column().classes("gap-y-1 items-end invisible text-nowrap w-0"):
                            with ui.row().classes("items-center gap-1"):
                                get_station_badge(
                                    station, line, show_badges=False, show_code_badges=False, show_line_badges=False,
                                    add_line_click=lambda l: l != line.name
                                )
                            if not collapsed and show_transfer and len(station_lines[station]) > 1:
                                with ui.row().classes("items-center gap-x-1 w-0"):
                                    for line2 in sorted(station_lines[station], key=lambda l: l.index):
                                        if line2.name == line.name:
                                            continue
                                        get_line_badge(line2, show_name=False, add_click=True)
                                        break


def get_route_type(stations: list[str], route: list[TrainRoute]) -> list[str]:
    """ Get route types """
    inner_stations, _ = route_stations(route)
    skip_stations = route_skip_stations(route)
    stops = [s for s in inner_stations if s not in skip_stations]
    inner_stations = inner_stations[inner_stations.index(stops[0]):inner_stations.index(stops[-1]) + 1]
    types: list[str] = []
    if all(r.loop for r in route):
        types.append("Loop")
    elif inner_stations[-1] != stations[-1]:
        types.append("Short-Turn")
    else:
        types.append("Full")
    if inner_stations[0] != stations[0]:
        if types[0] == "Full":
            types = types[1:]
        types = ["Middle-Start"] + types
    if any(s in skip_stations for s in inner_stations):
        types.append("Express")
    return types


def calculate_route_rows(
    city: City, lines: dict[str, Line],
    line: Line, direction: str, cur_date: date, routes: dict[str, list[TrainRoute]], train_list: list[Train],
    *, route_mode: Literal["single", "combination"] = "single"
) -> list[dict]:
    """ Calculate rows for the route table """
    stations = line.direction_stations(direction)
    dists = line.direction_dists(direction)
    rows = []
    for route_name, route in routes.items():
        is_loop = all(r.loop for r in route)
        inner_stations, _ = route_stations(route)
        skips = route_skip_stations(route)
        stops = [s for s in inner_stations if s not in skips]
        inner_stations = inner_stations[inner_stations.index(stops[0]):inner_stations.index(stops[-1]) + 1]
        end_station = stations[0] if is_loop else inner_stations[-1]
        trains = [t for t in train_list if route_matches(route_name, t, route_mode=route_mode)]
        row = {
            "name": route_name,
            "name_sort": to_pinyin(route_name)[0],
            "route_type": [(x, ROUTE_TYPES[x][0], ROUTE_TYPES[x][1]) for x in get_route_type(stations, route)] + (
                [("Through", ROUTE_TYPES["Through"][0], ROUTE_TYPES["Through"][1])] if get_through(
                    city, lines, line, direction, cur_date, route
                )[0] else []
            ),
            "num_trains": len(trains),
            "start_station": get_station_row(inner_stations[0], line),
            "start_station_sort": to_pinyin(inner_stations[0])[0],
            "end_station": get_station_row(end_station, line),
            "end_station_sort": to_pinyin(end_station)[0],
            "distance": distance_str(route_dist(stations, dists, inner_stations, is_loop)),
            "distance_raw": route_dist(stations, dists, inner_stations, is_loop),
            "num_stations": len(inner_stations),
            "train_type": line.carriage_type.train_formal_name(min(r.carriage_num for r in route)),
            "avg_speed": speed_str(average(t.speed() for t in trains))
        }
        rows.append(row)
    return sorted(rows, key=lambda r: (stations.index(r["start_station"][0]), -r["distance_raw"], -r["num_trains"]))


def on_route_selection_change(
    train_list: list[Train], selected_routes: set[str],
    *, route_mode: Literal["single", "combination"] = "single"
) -> None:
    """ Handle table selection changes """
    route_timeline.refresh(highlight_routes=selected_routes)
    train_table.refresh(train_list=filter_trains_by_routes(train_list, selected_routes, route_mode=route_mode))


@ui.refreshable
def route_table(
    city: City, *,
    station_lines: dict[str, set[Line]], line: Line, direction: str, cur_date: date, train_list: list[Train],
    selected_routes: set[str] | None = None, route_mode: Literal["single", "combination"] = "single"
) -> None:
    """ Create a table for train routes """
    current_selection = set() if selected_routes is None else selected_routes

    def handle_selection(rows: list[dict]) -> None:
        """ Keep the shared route selection in sync with the table widget """
        selection = {row["name"] for row in rows}
        current_selection.clear()
        current_selection.update(selection)
        on_route_selection_change(train_list, current_selection, route_mode=route_mode)

    lines = {l.name: l for ls in station_lines.values() for l in ls}
    line_indexes = {line.index: line for line in city.lines.values()}
    routes = get_route_table(train_list, route_mode=route_mode)

    with ui.row().classes("w-full items-center justify-between"):
        ui.label("Train Routes").classes("text-xl font-semibold mt-6 mb-2")
        routes_search = ui.input("Search routes...")

    table_rows = calculate_route_rows(city, lines, line, direction, cur_date, routes, train_list, route_mode=route_mode)
    routes_table = ui.table(
        columns=[
            {"name": "name", "label": "Name", "field": "name",
             ":sort": """(a, b, rowA, rowB) => {
                        return rowA["name_sort"].localeCompare(rowB["name_sort"]);
                     }"""},
            {"name": "nameSort", "label": "Name Sort", "field": "name_sort", "sortable": False,
             "classes": "hidden", "headerClasses": "hidden"},
            {"name": "routeType", "label": "Route Type", "field": "route_type", "sortable": False, "align": "left"},
            {"name": "trainNum", "label": "# Trains", "field": "num_trains"},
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
             "classes": "hidden", "headerClasses": "hidden"},
            {"name": "distance", "label": "Distance", "field": "distance",
             ":sort": """(a, b, rowA, rowB) => {
                        const parse = s => s.endsWith("km") ? parseFloat(s) * 1000 : parseFloat(s);
                        return parse(a) - parse(b);
                     }"""},
            {"name": "stationNum", "label": "Stations", "field": "num_stations"},
            {"name": "trainType", "label": "Train Type", "field": "train_type", "sortable": False, "align": "center"},
            {"name": "speed", "label": "Avg Speed", "field": "avg_speed",
             ":sort": """(a, b, rowA, rowB) => {
                        return parseFloat(a) - parseFloat(b);
                     }"""},
        ],
        column_defaults={"align": "right", "required": True, "sortable": True},
        rows=table_rows,
        row_key="name",
        selection="multiple",
        on_select=lambda rows: handle_selection(rows.selection)
    )
    routes_table.selected = [row for row in table_rows if row["name"] in current_selection]
    routes_table.on("lineBadgeClick", lambda n: refresh_line_drawer(line_indexes[n.args], lines))
    routes_table.on("stationBadgeClick", lambda n: refresh_station_drawer(n.args, station_lines))
    routes_table.add_slot("body-cell-start", get_station_html("start"))
    routes_table.add_slot("body-cell-end", get_station_html("end"))
    routes_table.add_slot("body-cell-routeType", """
<q-td key="routeType" :props="props">
    <q-badge v-for="[type, color, icon] in props.value" :color="color">
        {{ type }}
        <q-icon v-if="icon !== ''" :name="icon" class="q-ml-xs" />
    </q-badge>
</q-td>
    """)
    routes_search.bind_value(routes_table, "filter")


def calculate_train_rows(train_list: list[Train], *, train_id_dict: dict[str, Train]) -> list[dict]:
    """ Calculate rows for the train table """
    rows = []
    visible_trains = {id(train) for train in train_list}
    for train_id, train in train_id_dict.items():
        if id(train) not in visible_trains:
            continue
        row = {
            "id": train_id,
            "id_sort": to_pinyin(train_id)[0],
            "start_station": train.real_start,
            "start_station_sort": to_pinyin(train.real_start)[0],
            "start_time": train.start_time_str(),
            "end_station": train.last_station(),
            "end_station_sort": to_pinyin(train.last_station())[0],
            "end_time": train.loop_next.start_time_str() if train.loop_next is not None else train.end_time_str(),
            "duration": format_duration(train.duration()),
            "duration_sort": train.duration(),
            "distance": distance_str(train.distance()),
            "num_stations": len(train.service_stations()) + (1 if train.loop_next is not None else 0),
            "avg_speed": speed_str(train.speed()),
            "train_code": train.train_code(),
        }
        rows.append(row)
    return rows


@ui.refreshable
def train_table(
    *, start_date: date, station_lines: dict[str, set[Line]], full_list: list[Train], train_list: list[Train]
) -> None:
    """ Create a table for trains """
    with ui.row().classes("w-full items-center justify-between"):
        ui.label("Trains").classes("text-xl font-semibold mt-6 mb-2")
        trains_search = ui.input("Search trains...")

    train_dict = get_train_id(full_list)
    train_rows = calculate_train_rows(train_list, train_id_dict=train_dict)
    trains_table = ui.table(
        columns=[
            {"name": "id", "label": "ID", "field": "id",
             ":sort": """(a, b, rowA, rowB) => {
                        return rowA["id_sort"].localeCompare(rowB["id_sort"]);
                     }"""},
            {"name": "idSort", "label": "ID Sort", "field": "id_sort", "sortable": False,
             "classes": "hidden", "headerClasses": "hidden"},
            {"name": "start", "label": "Start", "field": "start_station",
             ":sort": """(a, b, rowA, rowB) => {
                        return rowA["start_station_sort"].localeCompare(rowB["start_station_sort"]);
                     }"""},
            {"name": "startSort", "label": "Start Sort", "field": "start_station_sort", "sortable": False,
             "classes": "hidden", "headerClasses": "hidden"},
            {"name": "startTime", "label": "Start Time", "field": "start_time", "align": "center"},
            {"name": "end", "label": "End", "field": "end_station",
             ":sort": """(a, b, rowA, rowB) => {
                        return rowA["end_station_sort"].localeCompare(rowB["end_station_sort"]);
                     }"""},
            {"name": "endSort", "label": "End Sort", "field": "end_station_sort", "sortable": False,
             "classes": "hidden", "headerClasses": "hidden"},
            {"name": "endTime", "label": "End Time", "field": "end_time", "align": "center"},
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
            {"name": "stationNum", "label": "Stations", "field": "num_stations"},
            {"name": "speed", "label": "Avg Speed", "field": "avg_speed",
             ":sort": """(a, b, rowA, rowB) => {
                        return parseFloat(a) - parseFloat(b);
                     }"""},
            {"name": "trainCode", "label": "Code", "field": "train_code", "align": "center"}
        ],
        column_defaults={"align": "right", "required": True, "sortable": True},
        rows=train_rows,
        pagination=10
    )
    trains_table.on("trainBadgeClick", lambda n: refresh_train_drawer(
        train_dict[n.args], start_date, n.args, train_dict, station_lines
    ))
    trains_table.on("stationBadgeClick", lambda n: refresh_station_drawer(n.args, station_lines))
    trains_table.on("row-click", js_handler="(e, row, index) => emit(row['id'])", handler=lambda n: refresh_train_drawer(
        train_dict[n.args], start_date, n.args, train_dict, station_lines
    ))
    trains_table.add_slot("body-cell-id", """
<q-td key="id" :props="props" @click.stop="$parent.$emit('trainBadgeClick', props.value)" class="cursor-pointer">
    {{ props.value }}
</q-td>
    """)
    trains_table.add_slot("body-cell-start", """
<q-td key="start" :props="props" @click.stop="$parent.$emit('stationBadgeClick', props.value)" class="cursor-pointer">
    {{ props.value }}
</q-td>
    """)
    trains_table.add_slot("body-cell-end", """
<q-td key="end" :props="props" @click.stop="$parent.$emit('stationBadgeClick', props.value)" class="cursor-pointer">
    {{ props.value }}
</q-td>
    """)
    trains_search.bind_value(trains_table, "filter")
