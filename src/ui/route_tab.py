#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Frontend - Main Page - Routing Tab """

# Libraries
import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, date, time
from functools import partial
from multiprocessing import get_context
from multiprocessing.connection import Connection
from typing import Literal, TypeVar, ParamSpec, Concatenate, Awaitable, cast

from nicegui import run, ui
from nicegui.element import Element
from nicegui.elements.button import Button
from nicegui.elements.progress import LinearProgress
from nicegui.elements.select import Select
from nicegui.elements.switch import Switch
from nicegui.events import GenericEventArguments

from src.bfs.avg_shortest_time import PathInfo, get_waiting_time
from src.bfs.bfs import path_distance, expand_path, total_transfer, BFSOptions
from src.bfs.common import to_abstract
from src.bfs.k_shortest_path import k_shortest_path, KBFSOptions
from src.bfs.score import ScoreCalculator, ScoreMode
from src.bfs.scored_path import ScoredPathOptions, scored_paths
from src.city.city import City
from src.city.line import Line
from src.city.through_spec import ThroughSpec
from src.common.common import to_pinyin, get_text_color, distance_str, format_duration, average, get_time_str, \
    percentage_str, valid_positive, parse_date_opt, parse_time_opt, to_minutes, speed_str, segment_speed, TimeSpec, \
    suffix_s
from src.dist_graph.adaptor import all_time_paths, reduce_abstract_path, get_dist_graph, simplify_path, total_walking
from src.dist_graph.exotic_path import PathMetric
from src.dist_graph.shortest_path import k_shortest_static_path, Path
from src.routing.through_train import parse_through_train, ThroughTrain
from src.routing.train import parse_all_trains
from src.routing_pk.common import Route, route_str, RouteData, reverse_route
from src.routing_pk.route_analysis import PathData, calculate_data, strip_routes, reassign_index
from src.routing_pk.shorthand import validate_shorthand, parse_shorthand, shorthand_routes, parse_lines_from_shorthand
from src.ui.common import get_station_html, get_station_selector_options, get_line_selector_options, get_date_input, \
    get_station_row, calculate_moving_average, get_time_input, get_chart_options
from src.ui.drawers import refresh_station_drawer, refresh_line_drawer, get_line_badge, get_station_badge, \
    refresh_train_drawer
from src.ui.route_map import add_route_map, add_route_map_viewer

RouteMetric = Literal["time", "recommended", "less_transfer", "distance", "station"]
AnalysisMetric = Literal["time", "recommended", "less_transfer"]
PATH_METRIC_OPTIONS: dict[RouteMetric, str] = {
    "time": "Fastest", "recommended": "Recommended", "less_transfer": "Fewer transfers",
    "distance": "Shortest", "station": "Fewest station"
}


@dataclass(frozen=True)
class StaticPathInfo:
    """ One ranked result from a distance or station-count search """

    cost: int
    path: Path
    end_station: str
    metric: PathMetric


@dataclass
class RouteAnalysisOptions:
    """ Route-timing policies shared by route discovery and analysis """

    allow_transfer_shortcuts: bool = True
    exclude_edge: bool = False


def is_necessary(city: City, route: Route, index: int) -> bool:
    """ Determine if the transfer is necessary to print """
    if index == 0:
        return False
    prev_ld = route[0][index - 1][1]
    line_direction = route[0][index][1]
    assert prev_ld is not None or line_direction is not None, (prev_ld, line_direction)
    if prev_ld is None:
        if index == 1:
            return len([1 for s1, _ in city.virtual_transfers.keys() if s1 == route[0][0][0]]) > 1
        prev2_ld = route[0][index - 2][1]
        assert prev2_ld is not None and line_direction is not None, (route, prev2_ld, prev_ld, line_direction)
        return city.virtual_transfer_times[(prev2_ld[0], line_direction[0])] > 1
    if line_direction is None:
        if index == len(route[0]) - 1:
            return len([1 for _, s2 in city.virtual_transfers.keys() if s2 == route[0][-1][0]]) > 1
        next_ld = route[0][index + 1][1]
        assert prev_ld is not None and next_ld is not None, (route, prev_ld, line_direction, next_ld)
        return city.virtual_transfer_times[(prev_ld[0], next_ld[0])] > 1
    return city.transfer_times[(prev_ld[0], line_direction[0])] > 1


def get_route_row(
    city: City, route: Route,
    *, insert_transfer: Literal["none", "necessary", "all"] = "none"
) -> list[tuple]:
    """ Get row for a route """
    row: list[tuple] = []
    for index, (station, line_direction) in enumerate(route[0]):
        if (insert_transfer == "all" and index > 0) or (
            insert_transfer == "necessary" and is_necessary(city, route, index)
        ):
            row.append((None, None, None, None, None, None, station))
        if line_direction is None:
            row.append((None, "", "black", "white", "", "multiple_stop", ""))
        else:
            line, direction = city.lines[line_direction[0]], line_direction[1]
            row.append((
                line.index, line.get_badge(), line.color or "primary",
                get_text_color(line.color), line.badge_icon or "",
                line.direction_icons[direction] if line.loop and direction in line.direction_icons else "", ""
            ))
    return row


def get_route_html(key: str) -> str:
    """ Get the HTML for the route via field """
    return f"""
<q-td key="{key}" :props="props">
    <span v-for="[index, name, color, textColor, icon, dir_icon, text] in props.value">
        <span v-if="text !== ''" @click.stop="$parent.$emit('stationBadgeClick', text)" class="cursor-pointer pl-[2px] pr-[2px]">
            {{{{ text }}}}
        </span>
        <q-badge v-if="text === ''" :style="{{ background: color }}" :text-color="textColor" @click.stop="$parent.$emit('lineBadgeClick', index)" class="cursor-pointer">
            <span v-if="name !== ''">
                {{{{ name }}}}
                <q-icon v-if="icon !== ''" :name="icon" class="mt-[-1px]" />
                <q-icon v-if="dir_icon !== ''" :name="dir_icon" class="mt-[-1px]" />
            </span>
            <span v-if="name === ''">
                <q-icon v-if="icon !== ''" :name="icon" class="mt-[-1px]" />
                <q-icon v-if="dir_icon !== ''" :name="dir_icon" class="mt-[-1px]" />
            </span>
        </q-badge>
    </span>
</q-td>
    """


def display_route(lines: dict[str, Line], route: Route) -> None:
    """ Display the route """
    for station, line_direction in route[0]:
        get_station_badge(station, show_badges=False, show_code_badges=False, show_line_badges=False)
        if line_direction is None:
            with ui.badge(color="black"):
                ui.icon("multiple_stop")
        else:
            line, direction = lines[line_direction[0]], line_direction[1]
            get_line_badge(line, force_icon_dir=direction, add_click=True)
    get_station_badge(route[1], show_badges=False, show_code_badges=False, show_line_badges=False)


def calculate_route_rows(city: City, routes: list[Route]) -> list[dict]:
    """ Calculate rows for the route table """
    rows = []
    for route in routes:
        transfer_str = ",".join(s for s, _ in route[0][1:])
        rows.append({
            "start_station": get_station_row(route[0][0][0]),
            "start_station_sort": to_pinyin(route[0][0][0])[0],
            "route": get_route_row(city, route),
            "route_sort": "[" + ",".join("0" if ld is None else str(city.lines[ld[0]].index) for _, ld in route[0]) + "]",
            "route_str": route_str(city.lines, route),
            "end_station": get_station_row(route[1]),
            "end_station_sort": to_pinyin(route[1])[0],
            "transfer": transfer_str,
            "transfer_sort": to_pinyin(transfer_str)[0]
        })
    return rows


def route_tab(city: City) -> None:
    """ Routing tab for the main page """
    analysis_options = RouteAnalysisOptions()
    with ui.column():
        with ui.row().classes("w-full items-center"):
            ui.label("Current Routes").classes("text-xl font-semibold mt-6 mb-2")
            with ui.row().classes("flex-1 justify-center items-center gap-x-2"):
                route_invert = ui.button(icon="flip", color="secondary").props("round")
                route_delete = ui.button(icon="delete", color="red").props("round")
                route_delete.set_enabled(False)
                route_swap = ui.button(icon="swap_horiz").props("round")
                route_swap.set_enabled(False)
            route_search = ui.input("Search routes...")
        route_table = ui.table(
            columns=[
                {"name": "start", "label": "Start", "field": "start_station",
                 ":sort": """(a, b, rowA, rowB) => {
                            return rowA["start_station_sort"].localeCompare(rowB["start_station_sort"]);
                         }"""},
                {"name": "startSort", "label": "Start Sort", "field": "start_station_sort", "sortable": False,
                 "classes": "hidden", "headerClasses": "hidden"},
                {"name": "route", "label": "Via", "field": "route", "align": "center",
                 ":sort": """(a, b, rowA, rowB) => {
                            const route_a = JSON.parse(rowA["route_sort"]);
                            const route_b = JSON.parse(rowB["route_sort"]);
                            const len = Math.min(route_a.length, route_b.length);
                            for (let i = 0; i < len; i++) {
                                if (route_a[i] < route_b[i]) return -1;
                                if (route_a[i] > route_b[i]) return 1;
                            }
                            if (route_a.length < route_b.length) return -1;
                            if (route_a.length > route_b.length) return 1;
                            return 0;
                         }"""},
                {"name": "routeSort", "label": "Route Sort", "field": "route_sort", "sortable": False,
                 "classes": "hidden", "headerClasses": "hidden"},
                {"name": "routeString", "label": "Route String", "field": "route_str", "sortable": False,
                 "classes": "hidden", "headerClasses": "hidden"},
                {"name": "end", "label": "End", "field": "end_station",
                 ":sort": """(a, b, rowA, rowB) => {
                            return rowA["end_station_sort"].localeCompare(rowB["end_station_sort"]);
                         }"""},
                {"name": "endSort", "label": "End Sort", "field": "end_station_sort", "align": "left", "sortable": False,
                 "classes": "hidden", "headerClasses": "hidden"},
                {"name": "transfer", "label": "Transfers", "field": "transfer", "align": "center",
                 ":sort": """(a, b, rowA, rowB) => {
                            return rowA["transfer_sort"].localeCompare(rowB["transfer_sort"]);
                         }"""},
                {"name": "transferSort", "label": "Transfer Sort", "field": "transfer_sort", "sortable": False,
                 "classes": "hidden", "headerClasses": "hidden"},
            ],
            column_defaults={"align": "right", "required": True, "sortable": True},
            rows=[],
            row_key="route_str",
            pagination=10,
            selection="multiple",
            on_select=lambda e: on_select_change(e.selection)
        )
    line_indexes = {line.index: line for line in city.lines.values()}
    route_table.on("lineBadgeClick", lambda n: None if n.args is None else refresh_line_drawer(line_indexes[n.args], city.lines))
    route_table.on("stationBadgeClick", lambda n: refresh_station_drawer(n.args, city.station_lines))
    route_table.add_slot("body-cell-start", get_station_html("start"))
    route_table.add_slot("body-cell-route", get_route_html("route"))
    route_table.add_slot("body-cell-end", get_station_html("end"))
    route_search.bind_value(route_table, "filter")

    current_routes: list[Route] = []
    current_route_strs: set[str] = set()
    def on_route_change(new_route: Route | list[Route]) -> None:
        """ Handle route selection changes """
        nonlocal current_routes, current_route_strs
        route_list = new_route if isinstance(new_route, list) else [new_route]
        for single_route in route_list:
            route_repr = route_str(city.lines, single_route)
            if route_repr in current_route_strs:
                continue
            current_routes.append(single_route)
            current_route_strs.add(route_repr)
        route_table.rows = calculate_route_rows(city, current_routes)
        analyze_button.set_enabled(len(route_table.rows) > 0)

    def on_select_change(selection: list[dict]) -> None:
        """ Handle selection changes """
        if len(selection) == 0:
            route_delete.set_enabled(False)
            route_swap.set_enabled(False)
        else:
            route_delete.set_enabled(True)
            route_swap.set_enabled(True)

    def on_route_invert() -> None:
        """ Handle route selection inversion """
        route_table.selected = [
            r for r in route_table.rows
            if all(r["route_str"] != x["route_str"] for x in route_table.selected)
        ]
        on_select_change(route_table.selected)
    route_invert.on_click(on_route_invert)

    def on_route_delete() -> None:
        """ Handle route deletion """
        nonlocal current_routes, current_route_strs
        deleting_str: set[str] = set()
        for selected in route_table.selected:
            deleting_str.add(selected["route_str"])
        new_routes: list[Route] = []
        current_route_strs = set()
        for route in current_routes:
            route_repr = route_str(city.lines, route)
            if route_repr not in deleting_str:
                new_routes.append(route)
                current_route_strs.add(route_repr)
        current_routes = new_routes
        route_table.selected = []
        route_table.rows = calculate_route_rows(city, current_routes)
        analyze_button.set_enabled(len(route_table.rows) > 0)
        on_select_change([])
    route_delete.on_click(on_route_delete)

    def on_route_swap() -> None:
        """ Handle route swap """
        nonlocal current_routes, current_route_strs
        swapping_str: set[str] = set()
        for selected in route_table.selected:
            swapping_str.add(selected["route_str"])
        new_routes: list[Route] = []
        current_route_strs = set()
        for route in current_routes:
            route_repr = route_str(city.lines, route)
            if route_repr in swapping_str:
                new_route = reverse_route(city, route)
                if new_route is not None:
                    new_routes.append(new_route)
                    current_route_strs.add(route_str(city.lines, new_route))
                    continue
            new_routes.append(route)
            current_route_strs.add(route_repr)
        current_routes = new_routes
        route_table.selected = []
        route_table.rows = calculate_route_rows(city, current_routes)
        on_select_change([])
    route_swap.on_click(on_route_swap)

    async def on_start_click() -> None:
        """ Handle start analyze button clicks """
        start_date = parse_date_opt(date_input.value)
        if start_date is None:
            return

        client = analyze_button.client
        analyze_button.set_enabled(False)
        exclude_edge = analysis_options.exclude_edge
        path_list, through_dict = await handle_progress(
            progress, analyze_routes, city, current_routes, start_date,
            allow_transfer_shortcuts=analysis_options.allow_transfer_shortcuts, exclude_edge=exclude_edge
        )
        if client.is_deleted:
            return
        with client:
            ui.notify("Analysis finished!", type="positive")
        analyze_button.set_enabled(True)
        await display_data.refresh(
            start_date=start_date, path_list=path_list, through_dict=through_dict, metric="time",
            exclude_edge=exclude_edge
        )

    with ui.row().classes("w-full items-center justify-center gap-x-4"):
        ui.label("Transfer settings").classes("font-semibold")
        ui.switch("Allow transfer shortcuts").bind_value(analysis_options, "allow_transfer_shortcuts")
        ui.switch("Add transfer buffer").bind_value(analysis_options, "exclude_edge")

    with ui.tabs().classes("w-full") as add_route_tabs:
        ui.tab("Add routes via").props("disable")
        guided_tab = ui.tab("Guided")
        shorthand_tab = ui.tab("Shorthand")
        top_tab = ui.tab("Top")
        map_tab = ui.tab("Map")
    with ui.tab_panels(add_route_tabs, value=guided_tab).classes("w-full"):
        with ui.tab_panel(guided_tab):
            add_route_guided(city, on_route_change)
        with ui.tab_panel(shorthand_tab):
            add_route_shorthand(city, on_route_change)
        with ui.tab_panel(top_tab):
            add_route_top(city, on_route_change, analysis_options)
        with ui.tab_panel(map_tab):
            add_route_map(city, on_route_change, lambda route: display_route(city.lines, route))
    with ui.row().classes("items-center w-full flex-nowrap"):
        date_input = get_date_input(label="Riding date")
        analyze_button = ui.button("Start Analyze", on_click=on_start_click)
        analyze_button.set_enabled(False)
        progress = ui.linear_progress(size="20px", show_value=False).props("instant-feedback").classes("flex-1")
        progress.set_visibility(False)

    ui.separator()
    display_data(city)


def parse_line_direction(ld_str: str) -> tuple[str | None, str | None]:
    """ Parse line[direction] specs """
    if ld_str == "Virtual Transfer":
        return None, None
    if not ld_str.endswith("]"):
        return ld_str, None
    last_index = ld_str.rfind("[")
    assert last_index != -1, ld_str
    return ld_str[:last_index], ld_str[last_index + 1:-1]


def add_route_guided(city: City, on_route_change: Callable[[Route], None]) -> None:
    """ Guided panel to add new routes """
    station_selects: list[Select] = []
    line_selects: list[Select] = []
    add_button: Button | None = None
    confirm_button: Button | None = None
    clear_button: Button | None = None
    container = ui.row().classes("items-center route-tab-guided-selection")

    def delete_buttons() -> None:
        """ Delete all buttons """
        nonlocal add_button, confirm_button, clear_button
        if add_button is not None:
            container.remove(add_button)
            add_button = None
        if confirm_button is not None:
            container.remove(confirm_button)
            confirm_button = None
        if clear_button is not None:
            container.remove(clear_button)
            clear_button = None

    def on_station_select_change(select_index: int) -> None:
        """ Handle station selection changes """
        nonlocal station_selects, line_selects, add_button, confirm_button, clear_button
        assert 0 <= select_index < len(station_selects), (station_selects, select_index)
        for index in range(select_index, len(station_selects)):
            if index > select_index:
                container.remove(station_selects[index])
            if index < len(line_selects):
                container.remove(line_selects[index])
        station_selects = station_selects[:select_index + 1]
        line_selects = line_selects[:select_index]
        delete_buttons()
        with container:
            add_button = ui.button(icon="add", on_click=on_add_button_click).props("round")
            if len(station_selects) > 1:
                confirm_button = ui.button(icon="check", on_click=on_confirm_button_click).props("round")
            clear_button = ui.button(icon="clear", on_click=on_clear_button_click).props("round")

    def on_line_select_change(select_index: int) -> None:
        """ Handle line selection changes """
        nonlocal station_selects, line_selects, add_button, confirm_button, clear_button
        assert 0 <= select_index < len(line_selects), (line_selects, select_index)
        if line_selects[-1].value is not None:
            last_line, last_dir = parse_line_direction(line_selects[-1].value)
            with line_selects[-1].add_slot("selected"):
                if last_line is None:
                    ui.label("Virtual Transfer")
                else:
                    get_line_badge(city.lines[last_line], force_icon_dir=last_dir)
        else:
            last_line = None
        for index in range(select_index + 1, len(station_selects)):
            container.remove(station_selects[index])
            if index < len(line_selects):
                container.remove(line_selects[index])
        station_selects = station_selects[:select_index + 1]
        line_selects = line_selects[:select_index + 1]
        delete_buttons()
        last_station = station_selects[-1].value
        with container:
            station_select2 = ui.select(
                get_station_selector_options(
                    {s: ls for s, ls in city.station_lines.items()
                     if (last_line is None and (last_station, s) in city.virtual_transfers) or
                        (last_line is not None and last_line in [l.name for l in ls] and s != last_station)}
                ), with_input=True
            ).props(add="options-html", remove="fill-input hide-selected")
            station_select2.on_value_change(lambda l=len(station_selects): on_station_select_change(l))
            station_selects.append(station_select2)
            clear_button = ui.button(icon="clear", on_click=on_clear_button_click).props("round")

    def on_add_button_click() -> None:
        """ Handle add button clicks """
        nonlocal station_selects, line_selects, add_button, confirm_button, clear_button
        delete_buttons()
        last_station = station_selects[-1].value
        last_line = None if len(line_selects) == 0 else parse_line_direction(line_selects[-1].value)[0]
        with container:
            line_select = ui.select(
                get_line_selector_options(
                    {l.name: l for l in city.station_lines[last_station] if last_line is None or l.name != last_line},
                    force_direction={l.name for l in city.station_lines[last_station] if l.loop},
                    append_options=None if not (
                        (len(line_selects) == 0 or last_line is not None) and
                        any(s1 == last_station or s2 == last_station for s1, s2 in city.virtual_transfers.keys())
                    ) else {"Virtual Transfer"}
                )
            ).props("use-chips options-html").on_value_change(lambda l=len(line_selects): on_line_select_change(l))
            line_selects.append(line_select)
            clear_button = ui.button(icon="clear", on_click=on_clear_button_click).props("round")

    def on_confirm_button_click() -> None:
        """ Handle confirm button clicks """
        nonlocal station_selects, line_selects, add_button, confirm_button, clear_button
        assert len(line_selects) == len(station_selects) - 1, (station_selects, line_selects)
        route: Route = ([], station_selects[-1].value)
        for index in range(len(line_selects)):
            station = station_selects[index].value
            parse_result = parse_line_direction(line_selects[index].value)
            if parse_result[0] is None:
                route[0].append((station, None))
                continue
            line = city.lines[parse_result[0]]
            next_station = station_selects[-1].value if index == len(line_selects) - 1 else station_selects[index + 1].value
            route[0].append((station, (
                parse_result[0], parse_result[1] or line.determine_direction(station, next_station)
            )))
        on_route_change(route)

    def on_clear_button_click() -> None:
        """ Handle confirm button clicks """
        nonlocal station_selects, line_selects, add_button, confirm_button, clear_button
        container.clear()
        station_selects = []
        line_selects = []
        add_button = None
        confirm_button = None
        clear_button = None
        with container:
            ui.label("Route:")
            station_select2 = ui.select(
                get_station_selector_options(city.station_lines), with_input=True
            ).props(add="options-html", remove="fill-input hide-selected")
            station_select2.on_value_change(lambda: on_station_select_change(0))
            station_selects.append(station_select2)

    on_clear_button_click()


def add_route_shorthand(city: City, on_route_change: Callable[[Route], None]) -> None:
    """ Shorthand panel to add new routes """
    current_route: Route | None = None
    routes: list[Route] = []

    def route_direction(route: Route, index: int) -> str:
        """ Get the direction of a line segment """
        segment = route[0][index][1]
        assert segment is not None
        return segment[1]

    def show_route() -> None:
        """ Show the selected route and report invalid combinations """
        nonlocal current_route
        assert current_route is not None
        route_container.clear()
        with route_container:
            with ui.row().classes("items-center gap-x-0 flex-wrap shorthand-route-result"):
                render_shorthand_choices()
            valid = current_route in routes
            add_button.set_enabled(valid)
            if not valid:
                with ui.row().classes("items-center text-negative"):
                    ui.icon("error")
                    ui.label("These selections do not form a valid route")

    def render_shorthand_choices() -> None:
        """ Render route segments and their selectors in order """
        nonlocal current_route
        assert current_route is not None
        processed = parse_lines_from_shorthand([x.strip() for x in route_input.value.strip().split("-")], city)
        entries = [(i, entry) for i, entry in enumerate(processed) if not isinstance(entry, str)]
        for index, (source_index, entry) in enumerate(entries):
            station = current_route[0][index][0]
            station_selector = False
            # A transfer is explicit when the station precedes this entry in the input.
            if index and not isinstance(processed[source_index - 1], str):
                options = list(dict.fromkeys(r[0][index][0] for r in routes))
                selected = station
                if len(options) > 1:
                    def change_station(event, idx=index):
                        """ Handle station changes """
                        nonlocal current_route
                        assert current_route is not None
                        path = current_route[0][:]
                        path[idx] = (event.value, path[idx][1])
                        for segment_index in (idx - 1, idx):
                            segment_entry = entries[segment_index][1]
                            start = path[segment_index][0]
                            stop = path[segment_index + 1][0] if segment_index + 1 < len(path) else current_route[1]
                            if (
                                segment_entry is not None and segment_entry[1] is None and
                                not segment_entry[0].loop and start != stop and
                                start in segment_entry[0].stations and stop in segment_entry[0].stations
                            ):
                                line = segment_entry[0]
                                path[segment_index] = (start, (line.name, line.determine_direction(start, stop)))
                        current_route = (path, current_route[1])
                        show_route()
                    select = ui.select(
                        get_station_selector_options({s: city.station_lines[s] for s in options}),
                        value=selected, on_change=change_station
                    ).props("dense borderless options-dense options-html").classes("shorthand-route-select")
                    with select.add_slot("selected"):
                        get_station_badge(
                            station, show_badges=False, show_code_badges=False,
                            show_line_badges=False, add_click=False
                        )
                    station_selector = True
            if not station_selector:
                get_station_badge(station, show_badges=False, show_code_badges=False, show_line_badges=False)
            direction_selector = False
            if entry is not None and entry[0].loop and entry[1] is None:
                directions = list(dict.fromkeys(route_direction(r, index) for r in routes))
                selected_dir = route_direction(current_route, index)
                if len(directions) > 1:
                    line = entry[0]
                    start = current_route[0][index][0]
                    stop = current_route[0][index + 1][0] if index + 1 < len(entries) else current_route[1]
                    labels = {d: (f"{d} ({len(line.two_station_intervals(start, stop, d))} stations, "
                                  f"{distance_str(line.two_station_dist(d, start, stop))})")
                              if start != stop and start in line.direction_stations(d) and
                              stop in line.direction_stations(d) else d for d in directions}
                    def change_direction(event, idx=index):
                        """ Handle direction changes """
                        nonlocal current_route
                        assert current_route is not None
                        path = current_route[0][:]
                        segment = path[idx][1]
                        assert segment is not None
                        path[idx] = (path[idx][0], (segment[0], event.value))
                        current_route = (path, current_route[1])
                        show_route()
                    select = ui.select(
                        labels, value=selected_dir, on_change=change_direction
                    ).props("dense borderless options-dense").classes("shorthand-route-select")
                    with select.add_slot("selected"):
                        get_line_badge(line, force_icon_dir=selected_dir)
                    direction_selector = True
            if not direction_selector:
                line_direction = current_route[0][index][1]
                if line_direction is None:
                    with ui.badge(color="black"):
                        ui.icon("multiple_stop")
                else:
                    line = city.lines[line_direction[0]]
                    get_line_badge(line, force_icon_dir=line_direction[1], add_click=True)
        get_station_badge(current_route[1], show_badges=False, show_code_badges=False, show_line_badges=False)

    def on_input_change() -> None:
        """ Handle input changes """
        nonlocal current_route, routes
        current_route = None
        routes = []
        error_message = ""
        if start_station.value is None:
            error_message = "Please provide a start station"
        elif end_station.value is None:
            error_message = "Please provide a end station"
        elif route_input.value is None or route_input.value.strip() == "":
            error_message = "Please provide intermediate routing"
        else:
            shorthand = route_input.value.strip()
            validation_result = validate_shorthand(
                shorthand, city, city.station_lines[start_station.value], city.station_lines[end_station.value]
            )
            if isinstance(validation_result, str):
                error_message = validation_result
            elif not validation_result:
                error_message = "Incorrect routing"
            else:
                routes = shorthand_routes(shorthand, city, start_station.value, end_station.value)
                if routes:
                    current_route = routes[0]
                else:
                    result = parse_shorthand(shorthand, city, start_station.value, end_station.value, interactive=False)
                    error_message = result if isinstance(result, str) else "No valid route found"

        route_container.clear()
        with route_container:
            if error_message != "":
                add_button.set_enabled(False)
                with ui.row().classes("items-center text-negative"):
                    ui.icon("error")
                    ui.label(error_message)
            else:
                add_button.set_enabled(True)
                show_route()

    def on_add_route() -> None:
        """ Handle add route button clicks """
        if current_route is None:
            return
        on_route_change(current_route)

    with ui.row().classes("items-center justify-between route-tab-shorthand-selection"):
        ui.label("Route:")
        start_station = ui.select(
            get_station_selector_options(city.station_lines), with_input=True
        ).props(add="options-html", remove="fill-input hide-selected").on_value_change(on_input_change)
        ui.label("via")
        route_input = ui.input("intermediate lines...", on_change=on_input_change).props("clearable").style("min-width: 300px;")
        ui.label("to")
        end_station = ui.select(
            get_station_selector_options(city.station_lines), with_input=True
        ).props(add="options-html", remove="fill-input hide-selected").on_value_change(on_input_change)

    with ui.row().classes("items-center justify-between route-tab-shorthand-selection"):
        ui.label("Computed route:")
        route_container = ui.element("div")
        add_button = ui.button("Add to current routes")
        add_button.on_click(on_add_route)
        add_button.set_enabled(False)
    on_input_change()


async def get_kth_routes(
    progress_callback: Callable[[int, int], None], city: City, start_station: str, end_station: str,
    start_date: date, start_time: TimeSpec | None, k: int,
    *, metric: RouteMetric, exclude_virtual: bool = False, include_express: bool = False,
    allow_transfer_shortcuts: bool = True, exclude_edge: bool = False
) -> list[PathInfo] | list[StaticPathInfo] | None:
    """ Analyze selected routes """
    lines = city.lines
    if metric in ("time", "recommended", "less_transfer"):
        assert start_time is not None, start_time
        train_dict = parse_all_trains(list(lines.values()))
        _, through_dict = parse_through_train(train_dict, city.through_specs)
        progress_callback(0, k)
        if metric == "time":
            time_results = await run.io_bound(
                k_shortest_path,
                city.lines, train_dict, through_dict, city.transfers,
                {} if exclude_virtual else city.virtual_transfers,
                options=KBFSOptions(end_station, k, BFSOptions(
                    start_station, start_date, start_time,
                    include_express=include_express, exclude_edge=exclude_edge,
                    allow_transfer_shortcuts=allow_transfer_shortcuts
                )),
                progress_callback=progress_callback
            )
        else:
            time_results = await run.io_bound(
                scored_paths, city, train_dict, through_dict, start_station, end_station,
                start_date, start_time, options=ScoredPathOptions(
                    k, metric, virtual_transfers=not exclude_virtual, include_express=include_express,
                    exclude_edge=exclude_edge,
                    allow_transfer_shortcuts=allow_transfer_shortcuts
                ), progress_callback=progress_callback
            )
        if len(time_results) == 0:
            return None
        return [(result.total_duration(), path, result) for result, path in time_results]

    assert metric in ("distance", "station"), metric
    graph = get_dist_graph(city, include_virtual=(not exclude_virtual))
    progress_callback(0, k)
    static_results = await run.io_bound(
        k_shortest_static_path,
        graph, start_station, end_station, k,
        ignore_dists=(metric == "station"), include_express=include_express,
        progress_callback=progress_callback
    )
    if len(static_results) == 0:
        return None
    return [StaticPathInfo(cost, path, end_station, metric) for cost, path in static_results]


def add_route_top(
    city: City, on_route_change: Callable[[Route | list[Route]], None], analysis_options: RouteAnalysisOptions
) -> None:
    """ Top (kth) panel to add new routes """
    def on_input_change() -> None:
        """ Handle input changes """
        calc_button.set_enabled(
            metric_select.value is not None and valid_positive(kth_select.value) is None and
            start_station.value is not None and end_station.value is not None and
            parse_date_opt(date_input.value) is not None and parse_time_opt(time_input.value) is not None
        )
        has_timetable = metric_select.value in ("time", "recommended", "less_transfer")
        on_label.set_visibility(has_timetable)
        date_input.set_visibility(has_timetable)
        at_label.set_visibility(has_timetable)
        time_input.set_visibility(has_timetable)
        if not has_timetable:
            date_input.set_value(date.today().isoformat())
            time_input.set_value(get_time_str(datetime.now().time()))

    def compute_text(value: str) -> str:
        """ Compute what route text to display """
        try:
            return ("routes" if int(value) != 1 else "route") + " from"
        except ValueError:
            return "route from"

    async def on_calc_click() -> None:
        """ Calculate top-kth routes """
        start_date = parse_date_opt(date_input.value)
        start_time = parse_time_opt(time_input.value)
        if start_date is None or start_time is None:
            return

        requested_k = int(kth_select.value)
        exclude_edge = analysis_options.exclude_edge
        metric = metric_select.value
        calc_button.set_enabled(False)
        results = await handle_progress(
            progress, get_kth_routes, city, start_station.value, end_station.value,
            start_date, start_time, requested_k,
            metric=metric, exclude_virtual=(not virtual_switch.value),
            include_express=express_switch.value, allow_transfer_shortcuts=analysis_options.allow_transfer_shortcuts,
            exclude_edge=exclude_edge
        )
        calc_button.set_enabled(True)
        await kth_table.refresh(
            metric=metric, start_date=start_date, results=results, requested_k=requested_k, exclude_edge=exclude_edge
        )

    with ui.column().classes("w-full"):
        with ui.row().classes("w-full items-center gap-x-2"):
            virtual_switch = ui.switch("Allow virtual transfers", value=False, on_change=on_input_change)
            express_switch = ui.switch("Include express lines", value=False, on_change=on_input_change)
        with ui.row().classes("items-center route-tab-top-selection w-full flex-nowrap"):
            metric_select = ui.select(PATH_METRIC_OPTIONS, label="Metric", value="time").on_value_change(on_input_change)
            kth_select = ui.input(
                value="5", label="Kth", validation=valid_positive
            ).props("hide-bottom-space type=number").classes("w-20").on_value_change(on_input_change)
            ui.label("route from").bind_text_from(kth_select, "value", backward=compute_text)
            start_station = ui.select(
                get_station_selector_options(city.station_lines), with_input=True
            ).props(add="options-html", remove="fill-input hide-selected").on_value_change(on_input_change)
            ui.label("to")
            end_station = ui.select(
                get_station_selector_options(city.station_lines), with_input=True
            ).props(add="options-html", remove="fill-input hide-selected").on_value_change(on_input_change)
            on_label = ui.label("on date")
            date_input = get_date_input(lambda _: on_input_change(), label="Riding date").classes("w-40")
            at_label = ui.label("at")
            time_input = get_time_input(lambda _: on_input_change(), label="Departure").classes("w-30")
            calc_button = ui.button("Calculate", on_click=on_calc_click)
            calc_button.set_enabled(False)
            progress = ui.linear_progress(size="20px", show_value=False).props("instant-feedback").classes("flex-1")
            progress.set_visibility(False)
        kth_table(city, on_route_change)


@ui.refreshable
def kth_table(
    city: City, on_route_change: Callable[[Route | list[Route]], None],
    *, metric: RouteMetric | None = None, start_date: date | None = None,
    results: list[PathInfo] | list[StaticPathInfo] | None = None, requested_k: int | None = None,
    exclude_edge: bool = False
) -> None:
    """ Display the top kth route calculated """
    if metric is None or start_date is None:
        return
    if results is None or len(results) == 0:
        ui.label("No routes found.")
        return
    if requested_k is not None and len(results) < requested_k:
        suffix = " within the arrival-time limit" if metric in ("recommended", "less_transfer") else ""
        ui.label(f"Found {len(results)} of {requested_k} requested routes{suffix}.")
    if isinstance(results[0], StaticPathInfo):
        static_results = cast(list[StaticPathInfo], results)
        routes = [(simplify_path(info.path, info.end_station), info.end_station) for info in static_results]
        with ui.row().classes("items-center gap-x-1"):
            ui.label("Computed routes:")
            ui.button("Add All").on_click(lambda: on_route_change(routes))
        with ui.list().props("separator"):
            for index, (static_info, route) in enumerate(zip(static_results, routes)):
                if static_info.metric == "distance":
                    cost = distance_str(static_info.cost)
                else:
                    cost = suffix_s("station", static_info.cost)
                with ui.item():
                    with ui.item_section():
                        with ui.element("div").classes("flex items-center flex-wrap gap-1"):
                            ui.item_label(f"{PATH_METRIC_OPTIONS[metric]} #{index + 1}:")
                            get_station_badge(route[0][0][0], show_badges=False, show_line_badges=False)
                            ui.icon("arrow_right_alt")
                            get_station_badge(static_info.end_station, show_badges=False, show_line_badges=False)
                            ui.item_label(f"({cost})")
                        with ui.item_label().props("caption").add_slot("default"):
                            with ui.row().classes("items-center gap-x-1"):
                                display_route(city.lines, route)
                    with ui.item_section().props("side"):
                        ui.button("Add").on("click.stop", lambda r=route: on_route_change(r))
        return

    time_results = cast(list[PathInfo], results)
    fastest_duration = min(info[0] for info in time_results)
    for _, _, result in time_results:
        if result.fastest_duration is None:
            result.fastest_duration = fastest_duration
    with ui.row().classes("items-center gap-x-1"):
        ui.label("Computed routes:")
        ui.button("Add All").on_click(
            lambda: on_route_change([(to_abstract(p), r.station) for _, p, r in time_results])
        )
    with ui.list().props("separator"):
        for index, time_info in enumerate(time_results):
            name = f"{PATH_METRIC_OPTIONS[metric]} #{index + 1}"
            _, path, bfs_result = time_info
            route = (to_abstract(path), bfs_result.station)
            with ui.item(
                on_click=(lambda n=name, pi=time_info: refresh_train_drawer(
                    pi, start_date, n, None, city.station_lines
                ))
            ):
                with ui.item_section():
                    with ui.element("div").classes("flex items-center flex-wrap gap-1"):
                        ui.item_label(name + ":")
                        get_station_badge(path[0][0], show_badges=False, show_line_badges=False)
                        ui.item_label(bfs_result.initial_time_repr())
                        ui.icon("arrow_right_alt")
                        get_station_badge(bfs_result.station, show_badges=False, show_line_badges=False)
                        score = (
                            "" if bfs_result.generalized_score is None
                            else f" (score: {bfs_result.generalized_score:.1f})"
                        )
                        ui.item_label(bfs_result.arrival_time_repr() + f" ({format_duration(time_info[0])})" + score)
                    with ui.item_label().props("caption").add_slot("default"):
                        with ui.row().classes("items-center gap-x-1"):
                            display_route(city.lines, route)
                with ui.item_section().props("side"):
                    with ui.row().classes("items-center gap-x-1"):
                        ui.button("Add").on("click.stop", lambda r=route: on_route_change(r))
                        ui.icon("navigate_next").props("size=md")


def progress_report(conn: Connection, index: int, total: int) -> None:
    """ Handle callback from inner progress bar """
    conn.send((index, total))


P = ParamSpec("P")
R = TypeVar("R")


async def handle_progress(
    progress_bar: LinearProgress, inner: Callable[Concatenate[Callable[[int, int], None], P], Awaitable[R]],
    *args: P.args, **kwargs: P.kwargs
) -> R:
    """ Handle progress bar updates """
    mp_context = get_context("spawn")
    progress_recv, progress_send = mp_context.Pipe(duplex=False)
    progress_report(progress_send, 0, 0)
    progress_bar.clear()
    with progress_bar:
        progress_label = ui.label("0%").classes("absolute-center text-sm text-white")
    progress_bar.set_value(0.0)
    progress_bar.set_visibility(True)
    await asyncio.sleep(0.1)
    last_progress: tuple[int, int] | None = None

    def update_progress() -> None:
        """ Handle progress bar updates """
        nonlocal last_progress
        while progress_recv.poll():
            last_progress = progress_recv.recv()
        if last_progress is None:
            return
        index, total = last_progress
        value = 0.0 if total == 0 else index / total
        progress_bar.set_value(value)
        progress_label.set_text(f"{index} / {total} ({value * 100:.2f}%)")
    progress_timer = ui.timer(0.1, callback=lambda: update_progress())

    try:
        result = await inner(partial(progress_report, progress_send), *args, **kwargs)
        update_progress()
        progress_bar.set_value(1.0)
        if last_progress is None or last_progress[1] == 0:
            progress_label.set_text("Complete")
        else:
            progress_label.set_text(f"{last_progress[0]} / {last_progress[1]} (complete)")
    finally:
        progress_timer.cancel(with_current_invocation=True)
        progress_send.close()
        progress_recv.close()
    return result


def index_name(index: int) -> str:
    """ String representation for each index """
    return f"Path #{index + 1}"


def parse_index(index_str: str) -> int:
    """ Parse Path #n back into index """
    return int(index_str[index_str.rfind("#") + 1:]) - 1


def get_target_arrival(info_dict: dict[str, PathInfo], cur_time: time) -> tuple[str, str | None, int]:
    """ Get target arrival time from the information dict """
    cur_time_str = get_time_str(cur_time)
    if cur_time_str in info_dict:
        return cur_time_str, info_dict[cur_time_str][2].arrival_time_str(), to_minutes(
            info_dict[cur_time_str][2].arrival_time,
            info_dict[cur_time_str][2].arrival_day or info_dict[cur_time_str][2].force_next_day
        )
    elif get_time_str(cur_time, True) in info_dict:
        key = get_time_str(cur_time, True)
        return key, info_dict[key][2].arrival_time_str(), to_minutes(
            info_dict[key][2].arrival_time, info_dict[key][2].arrival_day or info_dict[key][2].force_next_day
        )
    else:
        return "", None, 24 * 60 * 2


async def analyze_routes(
    progress_callback: Callable[[int, int], None], city: City, routes: list[Route], start_date: date,
    *, allow_transfer_shortcuts: bool = True, exclude_edge: bool = False
) -> tuple[list[PathData], dict[ThroughSpec, list[ThroughTrain]]]:
    """ Analyze selected routes """
    lines = city.lines
    train_dict = parse_all_trains(list(lines.values()))
    _, through_dict = parse_through_train(train_dict, city.through_specs)
    path_dict = await run.io_bound(
        all_time_paths,
        city, train_dict, {
            i: (reduce_abstract_path(city.lines, route[0], route[1]), route[1])
            for i, route in enumerate(routes)
        }, start_date,
        progress_callback=progress_callback, use_process_pool=True, allow_transfer_shortcuts=allow_transfer_shortcuts,
        exclude_edge=exclude_edge
    )
    path_list: list[PathData] = []
    for i, paths in path_dict.items():
        if len(paths) == 0:
            continue
        path_list.append((i, routes[i], paths))
    return path_list, through_dict


def calculate_data_rows(
    city: City, best_dict: dict[str, set[int]], data_list: list[RouteData],
    *, cur_time: time, percentage_field: Literal["best", "one", "tie", "other"] = "best",
    insert_transfer: Literal["none", "necessary", "all"] = "necessary",
    baseline: int | None = None, metric: AnalysisMetric = "time", score_calculator: ScoreCalculator | None = None
) -> list[dict]:
    """ Calculate rows for the data table """
    def metric_value(info: PathInfo) -> float:
        """ Return the selected metric for a concrete journey. """
        if metric == "time":
            return float(info[0])
        assert score_calculator is not None
        return score_calculator.score(info, metric)

    def format_metric(value: float) -> str:
        """ Format durations as time and weighted scores as generalized minutes. """
        return format_duration(value) if metric == "time" else f"{value:.1f}"

    data_dict = {value[0]: value for value in data_list}
    rows = []
    for index, (_, route, info_dict, percentage, percentage_tie, *_) in data_dict.items():
        assert isinstance(route, tuple), route
        if percentage_field == "best":
            per_str = percentage_str(percentage - percentage_tie)
            per_raw = percentage - percentage_tie
            candidate_index = [k for k, v in best_dict.items() if index in v and len(v) == 1]
        elif percentage_field == "one":
            per_str = percentage_str(percentage)
            per_raw = percentage
            candidate_index = [k for k, v in best_dict.items() if index in v]
        elif percentage_field == "tie":
            per_str = percentage_str(percentage_tie)
            per_raw = percentage_tie
            candidate_index = [k for k, v in best_dict.items() if index in v and len(v) > 1]
        elif percentage_field == "other":
            per_str = percentage_str(1 - percentage)
            per_raw = 1 - percentage
            candidate_index = [k for k, v in best_dict.items() if index not in v]
        else:
            assert False, percentage_field
        if len(candidate_index) == 0:
            per_time = ""
        else:
            per_time = candidate_index[0]

        avg_min = average(metric_value(x) for x in info_dict.values())
        avg_duration = average(x[0] for x in info_dict.values())
        min_key, min_info = min(info_dict.items(), key=lambda x: metric_value(x[1]))
        max_key, max_info = max(info_dict.items(), key=lambda x: metric_value(x[1]))
        min_time = min(info_dict.keys())
        max_time = max(info_dict.keys())
        min_arrive = min(info_dict.items(), key=lambda x: x[1][2].arrival_time_str())
        max_arrive = max(info_dict.items(), key=lambda x: x[1][2].arrival_time_str())
        path, end_station = min(info_dict.values(), key=lambda x: x[0])[1], route[1]
        num_station = len(expand_path(path, end_station))
        transfer = total_transfer(path)
        have_dist, sum_walking, sum_stairs = total_walking(
            to_abstract(path), end_station, city.lines, city.transfers, city.virtual_transfers
        )
        distance = path_distance(path, end_station)
        speed_display = speed_str(segment_speed(distance, avg_duration))
        arrival_start, arrival_str, arrival_sort = get_target_arrival(info_dict, cur_time)
        if baseline is None:
            avg_min_str = format_metric(avg_min)
            min_str = format_metric(metric_value(min_info))
            max_str = format_metric(metric_value(max_info))
            station_str = str(num_station)
            transfer_str = str(transfer)
            walking_str = f"{sum_walking}m"
            stairs_str = str(sum_stairs)
            dist_str = distance_str(distance)
            dist_display = str(distance) + "m"
            diff_speed_str = speed_display
        elif index == baseline:
            avg_min_str = "[" + format_metric(avg_min) + "]"
            min_str = "[" + format_metric(metric_value(min_info)) + "]"
            max_str = "[" + format_metric(metric_value(max_info)) + "]"
            station_str = "[" + str(num_station) + "]"
            transfer_str = "[" + str(transfer) + "]"
            walking_str = f"[{sum_walking}m]"
            stairs_str = f"[{sum_stairs}]"
            dist_str = "[" + distance_str(distance) + "]"
            dist_display = str(distance) + "m"
            diff_speed_str = "[" + speed_display + "]"
            if arrival_str is not None:
                arrival_str = "[" + arrival_str + "]"
        else:
            other_avg_min = average(metric_value(x) for x in data_dict[baseline][2].values())
            diff_avg_min = avg_min - other_avg_min
            diff_min = metric_value(min_info) - min(metric_value(x) for x in data_dict[baseline][2].values())
            diff_max = metric_value(max_info) - max(metric_value(x) for x in data_dict[baseline][2].values())
            other_path = data_dict[baseline][-1][1]
            other_route = data_dict[baseline][1]
            assert isinstance(other_route, tuple), other_route
            other_end = other_route[1]
            diff_station = num_station - len(expand_path(other_path, other_end))
            diff_transfer = transfer - total_transfer(other_path)
            other_have_dist, other_walking, other_stairs = total_walking(
                to_abstract(other_path), other_end, city.lines, city.transfers, city.virtual_transfers
            )
            if other_have_dist:
                diff_walking = sum_walking - other_walking
                diff_stairs = sum_stairs - other_stairs
            else:
                diff_walking = sum_walking
                diff_stairs = sum_stairs
            other_dist = path_distance(other_path, other_end)
            diff_dist = distance - other_dist
            other_avg_duration = average(x[0] for x in data_dict[baseline][2].values())
            diff_speed = segment_speed(distance, avg_duration) - segment_speed(other_dist, other_avg_duration)
            _, other_arr, other_sort = get_target_arrival(data_dict[baseline][2], cur_time)
            if arrival_str is not None and other_arr is not None:
                diff_arr = arrival_sort - other_sort
                arrival_str = format_duration(diff_arr)
                if diff_arr > 0:
                    arrival_str = "+" + arrival_str

            avg_min_str = format_metric(diff_avg_min)
            min_str = format_metric(diff_min)
            max_str = format_metric(diff_max)
            station_str = str(diff_station)
            transfer_str = str(diff_transfer)
            walking_str = f"{diff_walking}m"
            stairs_str = str(diff_stairs)
            dist_str = distance_str(diff_dist)
            dist_display = str(diff_dist) + "m"
            diff_speed_str = speed_str(diff_speed)
            if diff_avg_min > 0:
                avg_min_str = "+" + avg_min_str
            if diff_min > 0:
                min_str = "+" + min_str
            if diff_max > 0:
                max_str = "+" + max_str
            if diff_station > 0:
                station_str = "+" + station_str
            if diff_transfer > 0:
                transfer_str = "+" + transfer_str
            if diff_walking > 0:
                walking_str = "+" + walking_str
            if diff_stairs > 0:
                stairs_str = "+" + stairs_str
            if diff_dist > 0:
                dist_str = "+" + dist_str
                dist_display = "+" + dist_display
            if diff_speed > 0:
                diff_speed_str = "+" + diff_speed_str

        rows.append({
            "index": index + 1,
            "map_route_index": index,
            "percentage": (per_str, (index, per_time)),
            "percentage_display": per_str,
            "percentage_sort": per_raw,
            "start_station": get_station_row(route[0][0][0]),
            "start_station_display": route[0][0][0],
            "start_station_sort": to_pinyin(route[0][0][0])[0],
            "route": get_route_row(city, route, insert_transfer=insert_transfer),
            "route_display": route_str(city.lines, route),
            "route_sort": "[" + ",".join("0" if ld is None else str(city.lines[ld[0]].index) for _, ld in route[0]) + "]",
            "end_station": get_station_row(route[1]),
            "end_station_display": route[1],
            "end_station_sort": to_pinyin(route[1])[0],
            "distance": (dist_str, dist_display),
            "distance_display": dist_str,
            "distance_sort": distance,
            "num_stations": station_str,
            "num_stations_sort": num_station,
            "transfer": transfer_str,
            "transfer_sort": transfer,
            "walking": (walking_str, stairs_str) if have_dist else None,
            "walking_display": "" if not have_dist else f"{walking_str} / {stairs_str}",
            "walking_sort": (sum_walking / 80 + sum_stairs / 120) if have_dist else float("inf"),
            "avg_time": (avg_min_str, "Avg speed: " + speed_display),
            "avg_time_display": avg_min_str,
            "avg_time_sort": avg_min,
            "avg_speed": diff_speed_str,
            "min_time": (min_str, (index, min_key)),
            "min_time_display": min_str,
            "min_time_sort": metric_value(min_info),
            "max_time": (max_str, (index, max_key)),
            "max_time_display": max_str,
            "max_time_sort": metric_value(max_info),
            "dep_time": ((index, min_time), (index, max_time)),
            "dep_time_display": f"{min_time} — {max_time}",
            "arr_time": (
                min_arrive[1][2].arrival_time_str(), max_arrive[1][2].arrival_time_str(),
                (index, min_arrive[0]), (index, max_arrive[0])
            ),
            "arr_time_display": (
                f"{min_arrive[1][2].arrival_time_str()} — {max_arrive[1][2].arrival_time_str()}"
            ),
            "target_arrival": (arrival_str, (index, arrival_start)),
            "target_arrival_display": arrival_str or "",
            "target_arrival_sort": arrival_sort,
        })
    return rows


def get_expandable_data_body_html() -> str:
    """ Render analysis rows with an expandable route-map area """
    return r'''
<q-tr :props="props" :key="'route-data-' + props.row.index" class="cursor-pointer"
      @click="props.expand
          ? ($parent.setExpanded([]), $parent.$emit('routeMapCollapse'))
          : ($parent.setExpanded([props.row.index]), $parent.$emit('routeMapExpand', props.row.map_route_index))">
    <q-td auto-width @click.stop>
        <q-checkbox v-model="props.selected" @click.stop />
    </q-td>
    <q-td v-for="col in props.cols" :key="col.name" :props="props">
        <template v-if="col.name === 'percentage'">
            <span v-if="props.row.percentage[1][1] !== ''"
                  @click.stop="$parent.$emit('depTimeClick', props.row.percentage[1])"
                  class="cursor-pointer">{{ props.row.percentage[0] }}</span>
            <span v-else>{{ props.row.percentage[0] }}</span>
        </template>

        <template v-else-if="col.name === 'start' || col.name === 'end'">
            <span @click.stop="$parent.$emit('stationBadgeClick', props.row[col.name + '_station'][0])"
                  class="cursor-pointer">
                {{ props.row[col.name + '_station'][0] }}
            </span>
            <q-badge v-for="[index, name, color, textColor, icon] in (props.row[col.name + '_station'][1] || [])"
                     :style="{ background: color }" :text-color="textColor"
                     @click.stop="$parent.$emit('lineBadgeClick', index)" class="cursor-pointer">
                {{ name }}
                <q-icon v-if="icon !== ''" :name="icon" class="q-ml-xs" />
            </q-badge>
        </template>

        <template v-else-if="col.name === 'route'">
            <span v-for="[index, name, color, textColor, icon, dirIcon, text] in props.row.route">
                <span v-if="text !== ''" @click.stop="$parent.$emit('stationBadgeClick', text)"
                      class="cursor-pointer px-[2px]">{{ text }}</span>
                <q-badge v-else :style="{ background: color }" :text-color="textColor"
                         @click.stop="$parent.$emit('lineBadgeClick', index)" class="cursor-pointer">
                    <span v-if="name !== ''">
                        {{ name }}
                        <q-icon v-if="icon !== ''" :name="icon" class="mt-[-1px]" />
                        <q-icon v-if="dirIcon !== ''" :name="dirIcon" class="mt-[-1px]" />
                    </span>
                    <span v-else>
                        <q-icon v-if="icon !== ''" :name="icon" class="mt-[-1px]" />
                        <q-icon v-if="dirIcon !== ''" :name="dirIcon" class="mt-[-1px]" />
                    </span>
                </q-badge>
            </span>
        </template>

        <template v-else-if="col.name === 'distance'">
            <span v-html="props.row.distance[0]" />
            <q-tooltip v-html="props.row.distance[1]" />
        </template>

        <template v-else-if="col.name === 'walking'">
            <div v-if="props.row.walking !== null" class="row items-center justify-center gap-0 no-wrap">
                <q-icon name="directions_walk" />
                <div>{{ props.row.walking[0] }}</div>
                <q-icon name="stairs" class="mx-[2px]" />
                <div>{{ props.row.walking[1] }}</div>
            </div>
        </template>

        <template v-else-if="col.name === 'avgTime'">
            <span v-html="props.row.avg_time[0]" />
            <q-tooltip
                v-if="props.cols.some(innerCol => innerCol.name === 'avgSpeed' && innerCol.classes === 'hidden')"
                v-html="props.row.avg_time[1]"
            />
        </template>

        <template v-else-if="col.name === 'minTime' || col.name === 'maxTime'">
            <span @click.stop="$parent.$emit('depTimeClick', props.row[col.name === 'minTime' ? 'min_time' : 'max_time'][1])"
                  class="cursor-pointer">
                {{ props.row[col.name === 'minTime' ? 'min_time' : 'max_time'][0] }}
            </span>
        </template>

        <template v-else-if="col.name === 'depTime'">
            <span @click.stop="$parent.$emit('depTimeClick', props.row.dep_time[0])" class="cursor-pointer">
                {{ props.row.dep_time[0][1] }}
            </span>
            &mdash;
            <span @click.stop="$parent.$emit('depTimeClick', props.row.dep_time[1])" class="cursor-pointer">
                {{ props.row.dep_time[1][1] }}
            </span>
        </template>

        <template v-else-if="col.name === 'arrTime'">
            <span @click.stop="$parent.$emit('depTimeClick', props.row.arr_time[2])" class="cursor-pointer">
                {{ props.row.arr_time[0] }}
            </span>
            &mdash;
            <span @click.stop="$parent.$emit('depTimeClick', props.row.arr_time[3])" class="cursor-pointer">
                {{ props.row.arr_time[1] }}
            </span>
        </template>

        <template v-else-if="col.name === 'targetArrival'">
            <span v-if="props.row.target_arrival[1][1] !== ''"
                  @click.stop="$parent.$emit('depTimeClick', props.row.target_arrival[1])"
                  class="cursor-pointer">{{ props.row.target_arrival[0] }}</span>
        </template>

        <template v-else>{{ col.value }}</template>
    </q-td>
</q-tr>
<q-tr v-show="props.expand" :props="props" :key="'route-map-' + props.row.index"
      v-memo="[props.expand, props.row.map_route_index]">
    <q-td colspan="100%" class="q-pa-none">
        <div :id="'route-map-result-' + props.row.map_route_index"
             class="q-pa-md sticky left-0"
             style="width: min(1200px, calc(100vw - 96px)); min-height: 64px;"></div>
    </q-td>
</q-tr>
'''


@ui.refreshable
def display_data(
    city: City, *, start_date: date | None = None,
    path_list: list[PathData] | None = None,
    through_dict: dict[ThroughSpec, list[ThroughTrain]] | None = None,
    metric: AnalysisMetric = "time", exclude_edge: bool = False
) -> None:
    """ Display analysis data """
    if start_date is None or path_list is None or through_dict is None:
        return

    # FIXME: Correctly handle path that goes into +2 days
    path_list = [x for x in path_list if len(x[-1]) > 0]
    if len(path_list) == 0:
        ui.notify("No available starting time found for any of the paths!", type="negative")
        return
    for _, _, infos in path_list:
        fastest_duration = min(info[0] for info in infos)
        for _, _, result in infos:
            result.fastest_duration = fastest_duration
    score_calculator = ScoreCalculator(city.transfers, through_dict)
    stripped = strip_routes(path_list, strip_first=True)
    _, best_dict, data_list = calculate_data(
        stripped, city.transfers, through_dict,
        time_only_mode=True, exclude_next_day=True
    )
    if len(data_list) == 0:
        _, best_dict, data_list = calculate_data(
            stripped, city.transfers, through_dict, time_only_mode=True
        )
        forced_next = True
        assert len(data_list) > 0, (stripped, path_list)
    else:
        forced_next = False
    data_dict = {value[0]: value for value in data_list}
    best_options = {"best": "Best", "one": "One of Best", "tie": "Tie", "other": "Other"}

    def on_select_change(selection: list[dict]) -> None:
        """ Handle selection changes """
        on_chart_select_change({index_name(row["index"] - 1): True for row in selection}, callback=False)

    def on_switch_change() -> None:
        """ Handle switch changes """
        nonlocal best_dict, data_list, data_dict
        cur_time = parse_time_opt(time_input.value)
        if cur_time is None:
            return
        metric: AnalysisMetric = metric_select.value
        path_list2 = stripped[:] if strip_first_switch.value else path_list[:]
        exclude_next_day = not forced_next and next_day_switch.value
        [col for col in data_table.columns if col["name"] == "percentage"][0]["label"] = best_options[percentage_select.value]
        for name, prefix in (("avgTime", "Avg"), ("minTime", "Min"), ("maxTime", "Max")):
            label = prefix + " " + ("Time" if metric == "time" else "Score")
            [col for col in data_table.columns if col["name"] == name][0]["label"] = label
            switches[name].set_text(label)
        _, best_dict, data_list = calculate_data(
            path_list2, city.transfers, through_dict,
            time_only_mode=True, exclude_next_day=exclude_next_day,
            metric=(None if metric == "time" else lambda info: score_calculator.tenths(info, metric))
        )
        data_dict = {value[0]: value for value in data_list}
        graph_baseline_options = ["None"] + [index_name(index) for index, *_ in data_list] + ["Time"]
        graph_baseline_select.set_options(graph_baseline_options)
        if len(data_list) <= 1 or graph_baseline_select.value not in graph_baseline_options:
            graph_baseline_select.set_value("None")
        graph_baseline_select.set_visibility(len(data_list) > 1)
        data_table.run_method("setExpanded", [])
        clear_expanded_route_map()
        data_table.rows = calculate_data_rows(
            city, best_dict, data_list, cur_time=cur_time[0],
            percentage_field=percentage_select.value, insert_transfer=transfer_select.value.lower(),
            baseline=(None if baseline_select.value == "None" else parse_index(baseline_select.value)),
            metric=metric, score_calculator=score_calculator
        )
        data_table.selected = data_table.rows[:]
        on_chart_data_change()

    async def on_reassign_click() -> None:
        """ Handle reassigning indexes """
        sorted_rows = await data_table.get_filtered_sorted_rows()
        indexes = [row["index"] - 1 for row in sorted_rows]
        await display_data.refresh(
            start_date=start_date,
            path_list=reassign_index(sorted(path_list, key=lambda x: indexes.index(x[0]))),
            metric=metric_select.value
        )

    data_rows = calculate_data_rows(city, best_dict, data_list, cur_time=datetime.now().time())
    data_table_columns: list[dict[str, str | bool]] = [
        {"name": "index", "label": "Index", "field": "index"},
        {"name": "percentage", "label": "Best", "field": "percentage_display", "align": "center",
         ":sort": """(a, b, rowA, rowB) => {
                                return rowA["percentage_sort"] - rowB["percentage_sort"];
                             }"""},
        {"name": "percentageSort", "label": "Percentage Sort", "field": "percentage_sort", "sortable": False,
         "classes": "hidden", "headerClasses": "hidden"},
        {"name": "start", "label": "Start", "field": "start_station_display",
         ":sort": """(a, b, rowA, rowB) => {
                                return rowA["start_station_sort"].localeCompare(rowB["start_station_sort"]);
                             }"""},
        {"name": "startSort", "label": "Start Sort", "field": "start_station_sort", "sortable": False,
         "classes": "hidden", "headerClasses": "hidden"},
        {"name": "route", "label": "Via", "field": "route_display", "align": "center",
         ":sort": """(a, b, rowA, rowB) => {
                                const route_a = JSON.parse(rowA["route_sort"]);
                                const route_b = JSON.parse(rowB["route_sort"]);
                                const len = Math.min(route_a.length, route_b.length);
                                for (let i = 0; i < len; i++) {
                                    if (route_a[i] < route_b[i]) return -1;
                                    if (route_a[i] > route_b[i]) return 1;
                                }
                                if (route_a.length < route_b.length) return -1;
                                if (route_a.length > route_b.length) return 1;
                                return 0;
                             }"""},
        {"name": "routeSort", "label": "Route Sort", "field": "route_sort", "sortable": False,
         "classes": "hidden", "headerClasses": "hidden"},
        {"name": "end", "label": "End", "field": "end_station_display",
         ":sort": """(a, b, rowA, rowB) => {
                                return rowA["end_station_sort"].localeCompare(rowB["end_station_sort"]);
                             }"""},
        {"name": "endSort", "label": "End Sort", "field": "end_station_sort", "align": "left", "sortable": False,
         "classes": "hidden", "headerClasses": "hidden"},
        {"name": "distance", "label": "Distance", "field": "distance_display",
         ":sort": """(a, b, rowA, rowB) => {
                        return parseFloat(rowA["distance_sort"]) - parseFloat(rowB["distance_sort"]);
                             }"""},
        {"name": "distanceSort", "label": "Distance Sort", "field": "distance_sort", "sortable": False,
         "classes": "hidden", "headerClasses": "hidden"},
        {"name": "stationNum", "label": "Stations", "field": "num_stations",
         ":sort": """(a, b, rowA, rowB) => {
                        return parseFloat(rowA["num_stations_sort"]) - parseFloat(rowB["num_stations_sort"]);
                             }"""},
        {"name": "stationNumSort", "label": "Stations Sort", "field": "num_stations_sort", "sortable": False,
         "classes": "hidden", "headerClasses": "hidden"},
        {"name": "transfer", "label": "Transfers", "field": "transfer",
         ":sort": """(a, b, rowA, rowB) => {
                        return parseFloat(rowA["transfer_sort"]) - parseFloat(rowB["transfer_sort"]);
                             }"""},
        {"name": "transferSort", "label": "Transfers Sort", "field": "transfer_sort", "sortable": False,
         "classes": "hidden", "headerClasses": "hidden"},
        {"name": "walking", "label": "Walking", "field": "walking_display", "align": "center",
         ":sort": """(a, b, rowA, rowB) => {
                        return parseFloat(rowA["walking_sort"]) - parseFloat(rowB["walking_sort"]);
                             }"""},
        {"name": "walkingSort", "label": "Walking Sort", "field": "walking_sort", "sortable": False,
         "classes": "hidden", "headerClasses": "hidden"},
        {"name": "avgTime", "label": "Avg Time", "field": "avg_time_display",
         ":sort": """(a, b, rowA, rowB) => {
                        return parseFloat(rowA["avg_time_sort"]) - parseFloat(rowB["avg_time_sort"]);
                             }"""},
        {"name": "avgTimeSort", "label": "Avg Time Sort", "field": "avg_time_sort", "sortable": False,
         "classes": "hidden", "headerClasses": "hidden"},
        {"name": "avgSpeed", "label": "Avg Speed", "field": "avg_speed",
         ":sort": """(a, b, rowA, rowB) => {
                        return parseFloat(a) - parseFloat(b);
                             }"""},
        {"name": "minTime", "label": "Min Time", "field": "min_time_display",
         ":sort": """(a, b, rowA, rowB) => {
                        return parseFloat(rowA["min_time_sort"]) - parseFloat(rowB["min_time_sort"]);
                             }"""},
        {"name": "minTimeSort", "label": "Min Time Sort", "field": "min_time_sort", "sortable": False,
         "classes": "hidden", "headerClasses": "hidden"},
        {"name": "maxTime", "label": "Max Time", "field": "max_time_display",
         ":sort": """(a, b, rowA, rowB) => {
                        return parseFloat(rowA["max_time_sort"]) - parseFloat(rowB["max_time_sort"]);
                             }"""},
        {"name": "maxTimeSort", "label": "Max Time Sort", "field": "max_time_sort", "sortable": False,
         "classes": "hidden", "headerClasses": "hidden"},
        {"name": "depTime", "label": "Departure Range", "field": "dep_time_display", "align": "center"},
        {"name": "arrTime", "label": "Arrival Range", "field": "arr_time_display", "align": "center"},
        {"name": "targetArrival", "label": "Arrival", "field": "target_arrival_display", "align": "center",
         ":sort": """(a, b, rowA, rowB) => {
                        return rowA["target_arrival_sort"] - rowB["target_arrival_sort"];
                             }"""},
        {"name": "targetArrivalSort", "label": "Arrival Sort", "field": "target_arrival_sort", "sortable": False,
         "classes": "hidden", "headerClasses": "hidden"},
    ]

    with ui.column():
        with ui.row().classes("w-full items-center"):
            next_day_switch = ui.switch("Exclude next day", value=(not forced_next), on_change=on_switch_change)
            if forced_next:
                next_day_switch.set_enabled(False)
            strip_first_switch = ui.switch("Strip first", value=True, on_change=on_switch_change)
            percentage_select = ui.select(
                best_options, label="Percentage", value="best", on_change=on_switch_change
            ).classes("min-w-25")
            transfer_select = ui.select(
                ["None", "Necessary", "All"], label="Transfer", value="Necessary", on_change=on_switch_change
            ).classes("min-w-25")
            metric_select = ui.select(
                {"time": "Time", "recommended": "Recommended", "less_transfer": "Fewer transfers"},
                label="Metric", value=metric, on_change=on_switch_change
            ).classes("min-w-25")
            baseline_select = ui.select(
                ["None"] + [index_name(index) for index, *_ in data_list], label="Baseline", value="None",
                on_change=on_switch_change
            ).classes("min-w-25")
            time_input = get_time_input(lambda _: on_switch_change(), label="Departure").classes("w-30")
            ui.button("Reassign Indexes", on_click=on_reassign_click)

    switches: dict[str, Switch] = {}
    with ui.column():
        with ui.row().classes("w-full items-center justify-between"):
            ui.label("Route Basic Data").classes("text-xl font-semibold mt-6 mb-2")
            with ui.button(icon="menu"):
                with ui.menu(), ui.column().classes("gap-0 p-2"):
                    for column in data_table_columns:
                        if "classes" in column and column["classes"] == "hidden":
                            continue
                        assert isinstance(column["name"], str) and isinstance(column["label"], str), column
                        switches[column["name"]] = ui.switch(
                            column["label"], value=True,
                            on_change=lambda e, n=column["name"]: on_table_column_toggle(n, e.value)
                        )
            data_search = ui.input("Search data...")
        data_table = ui.table(
            columns=data_table_columns[:],
            column_defaults={"align": "right", "required": True, "sortable": True},
            rows=data_rows,
            row_key="index",
            pagination=10,
            selection="multiple",
            on_select=lambda e: on_select_change(e.selection)
        )
        data_table.add_slot("body", get_expandable_data_body_html())

    expanded_map_viewers: dict[int, Element] = {}
    attachment_key = "route-map-result-expanded"
    map_viewer_host = ui.element("div").classes("hidden")

    def clear_expanded_route_map() -> None:
        """ Remove the current fixed-route viewer """
        ui.run_javascript(f"window.routeMapStopAttachment?.('{attachment_key}')")
        for viewer in expanded_map_viewers.values():
            viewer.delete()
        expanded_map_viewers.clear()

    def on_route_map_expand(event: GenericEventArguments) -> None:
        """ Lazily create the fixed-route map for an expanded analysis row """
        route_index = int(event.args)
        clear_expanded_route_map()
        route = data_dict[route_index][1]
        assert isinstance(route, tuple), route
        with map_viewer_host:
            viewer = ui.element("div").classes("w-full")
            with viewer:
                add_route_map_viewer(city, route)
        expanded_map_viewers[route_index] = viewer
        ui.run_javascript(
            f"window.routeMapAttach?.("
            f"'{attachment_key}', 'route-map-result-{route_index}', '{viewer.html_id}', "
            f"'{map_viewer_host.html_id}')"
        )

    data_table.selected = data_rows[:]
    line_indexes = {line.index: line for line in city.lines.values()}
    data_table.on("lineBadgeClick", lambda n: None if n.args is None else refresh_line_drawer(line_indexes[n.args], city.lines))
    data_table.on("stationBadgeClick", lambda n: refresh_station_drawer(n.args, city.station_lines))
    data_table.on("depTimeClick", lambda n: refresh_train_drawer(
        data_dict[n.args[0]][2][n.args[1]], start_date, index_name(n.args[0]), None, city.station_lines
    ))
    data_table.on("routeMapExpand", on_route_map_expand)
    data_table.on("routeMapCollapse", lambda _: clear_expanded_route_map())
    data_search.bind_value(data_table, "filter")

    def on_table_column_toggle(column_name: str, visible: bool) -> None:
        """ Handle column toggle changes """
        target = [c for c in data_table.columns if c["name"] == column_name][0]
        target["classes"] = "" if visible else "hidden"
        target["headerClasses"] = "" if visible else "hidden"
        data_table.update()
    if all(c["walking"] is None for c in data_rows):
        on_table_column_toggle("walking", False)
        switches["walking"].set_value(False)

    def on_chart_data_change() -> None:
        """ Handle data switch changes """
        try:
            moving_average = int(moving_avg_input.value)
            if moving_average <= 0:
                return
        except ValueError:
            return

        dataset: dict[str, dict[str, float]] = {}
        dimensions_set: set[str] = set()
        for index, _, info_dict, *_ in data_list:
            if data_select.value == "Total Duration":
                dataset[index_name(index)] = {time_str: data[0] for time_str, data in info_dict.items()}
            elif data_select.value in ("Recommended Score", "Transfers Score"):
                score_mode: ScoreMode = "recommended" if data_select.value == "Recommended Score" else "less_transfer"
                dataset[index_name(index)] = {
                    time_str: score_calculator.score(data, score_mode) for time_str, data in info_dict.items()
                }
            elif data_select.value == "Arrival Time":
                dataset[index_name(index)] = {
                    time_str: to_minutes(data[2].arrival_time, data[2].arrival_day or data[2].force_next_day)
                    for time_str, data in info_dict.items()
                }
            elif data_select.value in ["Outside Trains", "Total Waiting"]:
                dataset[index_name(index)] = {time_str: get_waiting_time(
                    data, city.transfers, exclude_transfer=(data_select.value == "Total Waiting"),
                    through_dict=through_dict, calculator=score_calculator
                ) for time_str, data in info_dict.items()}
            elif data_select.value == "Moving Time":
                dataset[index_name(index)] = {time_str: data[0] - get_waiting_time(
                    data, city.transfers, through_dict=through_dict, calculator=score_calculator
                ) for time_str, data in info_dict.items()}
            else:
                assert False, data_select.value
            dimensions_set.update(info_dict.keys())
        if moving_average > 1:
            dimensions_set, dataset = calculate_moving_average(dataset, moving_average)
        dimensions = sorted(dimensions_set)

        baseline_mode = graph_baseline_select.value
        selected_time = parse_time_opt(graph_time_input.value) if baseline_mode == "Time" else None
        time_key = get_time_str(*selected_time) if selected_time is not None else None
        if baseline_mode == "Time" and (time_key is None or time_key not in dimensions_set):
            return

        time_chart.options["legend"]["data"] = sorted(dataset.keys(), key=lambda x: parse_index(x))
        time_chart.options["xAxis"]["data"] = dimensions
        if tooltip_select.value == "Auto":
            time_chart.options["xAxis"]["axisLabel"]["interval"] = "auto"
        elif tooltip_select.value == "All":
            time_chart.options["xAxis"]["axisLabel"]["interval"] = 0
        time_chart.options["tooltip"]["trigger"] = "axis" if tooltip_select.value == "Hover" else "item"
        show_arrival_time = data_select.value == "Arrival Time" and baseline_mode == "None"
        time_chart.options["yAxis"]["name"] = (
            "Arrival Time" if show_arrival_time else data_select.value + " (min)"
        )
        # Use extended hours (e.g. 25:30) for the next service day, matching departure labels.
        time_formatter = """(value) => {
            const seconds = Math.round(value * 60);
            const sign = seconds < 0 ? '-' : '';
            const absolute = Math.abs(seconds);
            const hours = Math.floor(absolute / 3600);
            const minutes = Math.floor((absolute % 3600) / 60);
            const remainder = absolute % 60;
            return sign + String(hours).padStart(2, '0') + ':' + String(minutes).padStart(2, '0')
                + (remainder ? ':' + String(remainder).padStart(2, '0') : '');
        }"""
        time_chart.options["yAxis"]["axisLabel"] = {
            ":formatter": time_formatter if show_arrival_time else "(value) => value"
        }
        time_chart.options["tooltip"][":valueFormatter"] = (
            time_formatter if show_arrival_time else "(value) => value"
        )

        mark_point_label = {
            "show": True,
            ":formatter": f"(params) => ({time_formatter})(params.value)" if show_arrival_time else (
                "(params) => params.value.toFixed(2)" if moving_average > 1 else "(params) => params.value"
            )
        }
        def get_series_data(inner_data_dict: dict[str, float]) -> list[float | None]:
            """ Get the displayed values, relative to the selected path or time. """
            if baseline_mode == "None":
                return [inner_data_dict.get(t) for t in dimensions]
            if baseline_mode == "Time":
                baseline_value = inner_data_dict.get(time_key) if time_key is not None else None
                return [
                    None if t not in inner_data_dict or baseline_value is None
                    else round(inner_data_dict[t] - baseline_value, 10) for t in dimensions
                ]
            baseline_data = dataset.get(baseline_mode, {})
            return [
                None if t not in inner_data_dict or t not in baseline_data
                else round(inner_data_dict[t] - baseline_data[t], 10) for t in dimensions
            ]

        def get_mark_point(series_data: list[float | None]) -> list[dict]:
            """ Get specification for mark point array """
            mark_point_array: list[dict] = []
            plotted = {t: value for t, value in zip(dimensions, series_data) if value is not None}
            if not plotted:
                return mark_point_array
            if max_switch.value:
                mark_point_array.append({
                    "type": "max", "id": "_marker", "name": "Max (" + max(plotted, key=plotted.__getitem__) + ")"
                })
            if min_switch.value:
                mark_point_array.append({
                    "type": "min", "id": "_marker", "name": "Min (" + min(plotted, key=plotted.__getitem__) + ")"
                })
            return mark_point_array

        time_chart.options["series"] = [
            {
                "name": series_name,
                "type": "line",
                "data": get_series_data(inner_data_dict),
                "smooth": True,
                "showSymbol": tooltip_select.value not in ["Hover", "None"],
                "markPoint": {
                    "data": get_mark_point(get_series_data(inner_data_dict)),
                    "label": mark_point_label
                } if max_switch.value or min_switch.value else None
            } for series_name, inner_data_dict in sorted(dataset.items(), key=lambda x: parse_index(x[0]))
        ]

    def on_chart_select_change(selection: bool | dict[str, bool], *, callback: bool = True) -> None:
        """ Handle select button changes """
        if isinstance(selection, bool):
            time_chart.options["legend"]["selected"] = dict.fromkeys(time_chart.options["legend"]["data"], selection)
            keys = {parse_index(x) for x in time_chart.options["legend"]["data"]} if selection else {}
        else:
            time_chart.options["legend"]["selected"] = {
                x: selection.get(x, False) for x in time_chart.options["legend"]["data"]
            }
            keys = {parse_index(x) for x, t in selection.items() if t}
        if callback:
            data_table.selected = [row for row in data_table.rows if row["index"] - 1 in keys]

    with ui.row().classes("w-full items-center justify-center"):
        data_select = ui.select([
            "Total Duration", "Recommended Score", "Transfers Score", "Arrival Time", "Moving Time",
            "Outside Trains", "Total Waiting"
        ], value="Total Duration", label="Viewing data", on_change=on_chart_data_change)
        graph_baseline_select = ui.select(
            ["None"] + [index_name(index) for index, *_ in data_list] + ["Time"], label="Baseline", value="None",
            on_change=on_chart_data_change
        ).classes("min-w-25")
        graph_baseline_select.set_visibility(len(data_list) > 1)
        common_times = set.intersection(*(set(info_dict) for _, _, info_dict, *_ in data_list))
        default_time = min(common_times) if common_times else min(data_list[0][2])
        graph_time_input = get_time_input(
            lambda _: on_chart_data_change(), label="Target time", value=default_time
        ).classes("w-30")
        graph_time_input.bind_visibility_from(graph_baseline_select, "value", backward=lambda value: value == "Time")
        max_switch = ui.switch("Add max marker", on_change=on_chart_data_change)
        min_switch = ui.switch("Add min marker", on_change=on_chart_data_change)
        ui.label("Symbol:")
        tooltip_select = ui.select(["Hover", "None", "Auto", "All"], value="Hover", on_change=on_chart_data_change)
        ui.label("Moving average:")
        moving_avg_input = ui.input(
            value="1", label="minutes", validation=valid_positive, on_change=on_chart_data_change
        ).props("type=number").classes("w-20")

    time_chart = ui.echart({
        **get_chart_options(),
        "xAxis": {
            "type": "category", "name": "Time", "nameLocation": "middle", "nameGap": 25,
            "boundaryGap": False, "axisLabel": {}
        },
        "yAxis": {"type": "value", "name": "Total Duration (min)", "scale": True},
        "tooltip": {"trigger": "axis"},
        "dataZoom": [{
            "id": "dataZoomX",
            "type": "slider",
            "xAxisIndex": [0],
            "filterMode": "filter"
        }]
    }).classes("h-200")
    time_chart.on("chart:legendselectchanged", lambda e: on_chart_select_change(e.args["selected"]))
    time_chart.on("chart:legendselectall", lambda e: on_chart_select_change(e.args["selected"]))
    time_chart.on("chart:legendinverseselect", lambda e: on_chart_select_change(e.args["selected"]))
    if metric == "time":
        on_chart_data_change()
    else:
        on_switch_change()
