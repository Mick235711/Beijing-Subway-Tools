#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Frontend - Main Page - Drawers """

# Libraries
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from functools import partial
from typing import Any, Literal

from nicegui import binding, ui
from nicegui.elements.drawer import RightDrawer
from nicegui.elements.tabs import Tab

from src.bfs.avg_shortest_time import PathInfo, get_waiting_time
from src.bfs.bfs import expand_path, path_distance, total_transfer, total_transfer_duration
from src.bfs.score import ScoreCalculator
from src.city.city import City, parse_station_lines
from src.city.line import Line
from src.city.through_spec import ThroughSpec
from src.city.transfer import Transfer, TransferData, get_station_transfer_time, terminal_transfer_data
from src.common.common import get_text_color, distance_str, speed_str, percentage_str, to_pinyin, get_time_str, \
    get_time_repr, format_duration, suffix_s, diff_time_tuple, segment_speed, TimeSpec, unequal, zero_div
from src.routing.show_express_trains import find_overtaken
from src.routing.through_train import ThroughTrain, find_through_train, parse_through_train, get_train_id, \
    get_train_id_through
from src.routing.train import Train, parse_all_trains
from src.stats.common import get_virtual_dict
from src.ui.common import LINE_TYPES, ROUTE_TYPES, count_trains, get_date_input, get_all_trains, find_train_id, \
    find_first_train

RIGHT_DRAWER: RightDrawer | None = None
SELECTED_LINE: Line | None = None
SELECTED_STATION: str | None = None
SELECTED_TRAIN: tuple[Train | PathInfo, date, str] | None = None  # (train, train_id)
AVAILABLE_LINES: dict[str, Line] = {}
AVAILABLE_STATIONS: dict[str, set[Line]] = {}
CARD_CAPTION = "font-bold"
CARD_TEXT = "text-h6"
BADGE_TEXT = "text-h5 text-bold"


@dataclass(frozen=True)
class TimelineTransferData:
    """ Transfer timing details rendered between two timeline entries """

    transfer_time: TransferData
    regular_transfer_time: TransferData
    waiting_time: float | None
    is_special: bool


def get_badge(tag: str, color: str, icon: str | None = None) -> None:
    """ Get a generic badge """
    with ui.badge(tag, color=color):
        if icon is not None and icon != "":
            ui.icon(icon).classes("q-ml-xs")


def get_line_badge(
    line: Line, *, code_str: str | None = None, force_icon_dir: str | None = None,
    show_name: bool = True, add_click: bool = False, add_through: bool = False,
    classes: str | None = None, add_icon: tuple[str, Callable[[Line], Any]] | None = None
) -> None:
    """ Get line badge """
    global AVAILABLE_LINES
    line_name = line.name if show_name else line.get_badge()
    with ui.badge(
        line_name if code_str is None else code_str,
        color=line.color, text_color=get_text_color(line.color)
    ) as badge:
        if classes is not None:
            badge.classes(classes)
        if add_click:
            badge.classes("cursor-pointer")
            badge.on("click.stop", lambda l=line: refresh_line_drawer(l, AVAILABLE_LINES))
        if line.badge_icon is not None:
            ui.icon(line.badge_icon).classes("q-ml-xs")
        if line.loop and force_icon_dir is not None and force_icon_dir in line.direction_icons:
            ui.icon(line.direction_icons[force_icon_dir]).classes("q-ml-xs")
        if add_through:
            ui.icon(LINE_TYPES["Through"][1]).classes("q-ml-xs")
        if add_icon is not None:
            ui.icon(add_icon[0]).classes("q-ml-xs cursor-pointer").on("click.stop.prevent", lambda: add_icon[1](line))


def get_station_badge(
    station: str, line: Line | list[Line] | None = None, *,
    show_badges: bool = True, show_code_badges: bool = True, show_line_badges: bool = True,
    prefer_line: Line | None = None, label_at_end: bool = False,
    add_click: bool = True, add_line_click: bool | Callable[[str], bool] = True,
    classes: str | None = None
) -> None:
    """ Get station label & badge """
    global AVAILABLE_STATIONS
    if isinstance(line, list):
        line_list = line[:]
    elif isinstance(line, Line):
        line_list = [line]
    else:
        line_list = sorted(AVAILABLE_STATIONS[station],
                           key=lambda l: (0 if prefer_line is not None and l.name == prefer_line.name else 1, l.index))
    badges = {x for x in {line.station_badges[line.stations.index(station)] for line in line_list} if x is not None}
    station_label = None
    if not label_at_end:
        station_label = ui.label(station)
        if show_badges:
            for badge in badges:
                with ui.badge():
                    ui.icon(badge)
    for inner_line in line_list:
        if not show_code_badges:
            break
        if not show_line_badges and inner_line.code is None:
            continue
        click = add_line_click if isinstance(add_line_click, bool) else add_line_click(inner_line.name)
        get_line_badge(inner_line, code_str=(None if inner_line.code is None else inner_line.station_code(station)),
                       show_name=False, add_click=click)
    if label_at_end:
        station_label = ui.label(station)
        if show_badges:
            for badge in badges:
                with ui.badge():
                    ui.icon(badge)
    if station_label is not None:
        if classes is not None:
            station_label.classes(classes)
        if add_click:
            station_label.classes("cursor-pointer").on(
                "click.stop", lambda s=station: refresh_station_drawer(s, AVAILABLE_STATIONS)
            )


def get_line_direction_repr(line: Line, direction: str | None = None, *, add_click: bool = True) -> None:
    """ Display line directions """
    with ui.element("div").classes(
        "inline-flex flex-wrap items-center leading-tight gap-x-1"
    ):
        stations = line.stations if direction is None else line.direction_stations(direction)
        get_station_badge(
            stations[0], line,
            show_badges=False, show_line_badges=False, add_line_click=False, add_click=add_click
        )
        if direction is None and not line.loop:
            ui.label("—")
        else:
            ui.icon(line.get_direction_icon(direction))
        get_station_badge(
            stations[0] if line.loop else stations[-1], line,
            show_badges=False, show_line_badges=False, add_line_click=False, add_click=add_click
        )


def line_train_type_card(line: Line | Train | ThroughTrain) -> None:
    """ Display card on a line or train's train type """
    with ui.card().classes("col-span-2 q-pa-sm"):
        with ui.card_section().classes("p-0"):
            ui.label("Train Type").classes(CARD_CAPTION)
            with ui.row().classes("items-center"):
                ui.label(line.train_formal_name()).classes(CARD_TEXT)
                ui.badge(line.train_code())
            ui.label(f"Capacity: {line.train_capacity()} people")


def line_drawer(city: City, line: Line, switch_to_trains: Callable[[Line, str], None]) -> None:
    """ Create line drawer """
    global AVAILABLE_LINES
    get_line_badge(line, classes=BADGE_TEXT)
    with ui.element("div").classes("flex items-center flex-wrap gap-1"):
        get_line_badge(line, show_name=False)
        line_types = line.line_type()
        if any(
            any(l.name == line.name for l, *_ in spec.spec) and
            all(l.name in AVAILABLE_LINES.keys() for l, *_ in spec.spec) for spec in city.through_specs
        ):
            line_types += ["Through"]
        for line_type in line_types:
            get_badge(line_type, *LINE_TYPES[line_type])

    ui.separator()
    direction_tabs: dict[str, Tab] = {}
    with ui.tabs() as tabs:
        info_tab = ui.tab("Info")
        for direction in line.directions.keys():
            with ui.tab(direction) as inner_tab:
                with ui.badge().props("floating").classes("cursor-pointer").on(
                    "click.stop.prevent",
                    lambda l=line, d=direction: switch_to_trains(l, d)
                ):
                    ui.tooltip("View routes and trains")
                    ui.icon("launch")
            direction_tabs[direction] = inner_tab

    virtual_transfers_set: set[str] = set()
    for station1, station2 in city.virtual_transfers.keys():
        virtual_transfers_set.add(station1)
        virtual_transfers_set.add(station2)

    with ui.tab_panels(tabs, value=info_tab).classes("w-full h-full"):
        with ui.tab_panel(info_tab).classes("p-1"):
            with ui.card().classes("q-pa-sm w-full"):
                with ui.card_section().classes("w-full p-0"):
                    ui.label("Directions").classes(CARD_CAPTION + " mb-2")
                    with ui.list().props("dense"):
                        for direction, direction_stations in line.directions.items():
                            with ui.item().classes("mb-2").props("dense").style("padding: 0"):
                                with ui.item_section():
                                    get_line_direction_repr(line, direction)
                                with ui.item_section().props("side"):
                                    ui.label(direction)

            with ui.grid(rows=4, columns=2):
                with ui.card().classes("q-pa-sm"):
                    if line.end_circle_start is None:
                        ui.tooltip(str(int(line.total_distance())) + "m")
                    else:
                        ui.tooltip(" / ".join(
                            f"{direction}: {line.total_distance(direction)}m" for direction in line.directions.keys()
                        ))
                    with ui.card_section().classes("p-0"):
                        ui.label("Distance").classes(CARD_CAPTION)
                        ui.label(distance_str(line.total_distance())).classes(CARD_TEXT)
                with ui.card().classes("q-pa-sm"):
                    num_intervals = len(line.stations)
                    if not line.loop:
                        num_intervals -= 1
                    ui.tooltip("Average distance: " + distance_str(line.total_distance() / num_intervals))
                    with ui.card_section().classes("p-0"):
                        ui.label("Stations").classes(CARD_CAPTION)
                        ui.label(str(len(line.stations))).classes(CARD_TEXT)
                with ui.card().classes("q-pa-sm"):
                    with ui.card_section().classes("p-0"):
                        ui.label("Index").classes(CARD_CAPTION)
                        ui.label(str(line.index)).classes(CARD_TEXT)
                with ui.card().classes("q-pa-sm"):
                    with ui.card_section().classes("p-0"):
                        ui.label("Design Speed").classes(CARD_CAPTION)
                        ui.label(speed_str(line.design_speed)).classes(CARD_TEXT)
                line_train_type_card(line)

                station_lines = parse_station_lines(AVAILABLE_LINES)
                num_transfer = len([s for s in line.stations if len(station_lines[s]) > 1])
                num_virtual = len([s for s in line.stations if s in virtual_transfers_set and len(station_lines[s]) == 1])
                with ui.card().classes("q-pa-sm"):
                    if num_virtual > 0:
                        ui.tooltip("real + virtual")
                    with ui.card_section().classes("p-0"):
                        ui.label("# Transfer").classes(CARD_CAPTION)
                        with ui.row().classes("items-center"):
                            ui.label(str(num_transfer)).classes(CARD_TEXT)
                            if num_virtual > 0:
                                ui.label("+" + str(num_virtual))
                with ui.card().classes("q-pa-sm"):
                    if num_virtual > 0:
                        ui.tooltip("Each virtual counts as half")
                    with ui.card_section().classes("p-0"):
                        ui.label("% Transfer").classes(CARD_CAPTION)
                        ui.label(percentage_str((num_transfer + num_virtual / 2) / len(line.stations))).classes(CARD_TEXT)

        for direction, tab in direction_tabs.items():
            with ui.tab_panel(tab).classes("p-0 flex flex-col h-full drawers-line-timeline"):
                with ui.column().classes("gap-y-0"):
                    ui.switch("Show tally distance", value=True,
                              on_change=lambda v: line_timeline.refresh(show_tally=v.value))
                    if line.have_express(direction):
                        ui.switch("Show express skips", value=True,
                                  on_change=lambda v: line_timeline.refresh(show_skips=v.value))
                with ui.scroll_area().classes("flex-grow"):
                    line_timeline(city, line, direction, show_tally=True, show_skips=True)


@ui.refreshable
def line_timeline(city: City, line: Line, direction: str, *, show_tally: bool, show_skips: bool) -> None:
    """ Create a timeline for this line """
    global AVAILABLE_LINES
    dists = line.direction_dists(direction)[:]
    stations = line.direction_stations(direction)[:]
    station_lines = parse_station_lines(AVAILABLE_LINES)
    if line.loop:
        stations.append(stations[0])
    virtual_dict = get_virtual_dict(city, AVAILABLE_LINES)
    express_skips = {
        station for route in line.train_routes[direction].values()
        for station in route.internal_skips()
    } if show_skips else set()

    tally = 0
    with ui.timeline(side="right", color=f"line-{line.index}", layout=("comfortable" if show_tally else "dense")):
        for i, station in enumerate(stations):
            if i > 0:
                tally += dists[i - 1]
            express_icon = line.station_badges[line.stations.index(station)]
            if station in express_skips:
                express_icon = "keyboard_double_arrow_down"

            with ui.timeline_entry(
                subtitle=(None if not show_tally or i == 0 else distance_str(tally)),
                side="right",
                icon=(express_icon if (i != 0 and i != len(stations) - 1) or not line.loop else line.get_direction_icon(direction))
            ) as entry:
                if station in virtual_dict:
                    with ui.card().classes("q-pa-sm mb-2"):
                        with ui.card_section().classes("p-0"):
                            ui.label("Virtual transfer:")
                            station2_set = set(virtual_dict[station].keys())
                            for station2 in sorted(station2_set, key=lambda x: to_pinyin(x)[0]):
                                with ui.row().classes("items-center gap-x-1 gap-y-0 mt-1"):
                                    get_station_badge(station2)
                if i != len(stations) - 1:
                    ui.label(f"{dists[i]}m")

            prev_lines: set[str] = set()
            next_lines: set[str] = set()
            for spec in city.through_specs:
                prev_ld = spec.query_prev_line(station, line, direction)
                if prev_ld is not None:
                    prev_lines.add(prev_ld[0].name)
                next_ld = spec.query_next_line(station, line, direction)
                if next_ld is not None:
                    next_lines.add(next_ld[0].name)

            with entry.add_slot("title"):
                with ui.column().classes("gap-y-1"):
                    with ui.row().classes("items-center gap-1"):
                        get_station_badge(
                            station, prefer_line=line, show_badges=False, show_line_badges=False,
                            add_line_click=lambda l: l != line.name
                        )
                    if len(station_lines[station]) > 1:
                        with ui.row().classes("items-center gap-x-1"):
                            for line2 in sorted(station_lines[station], key=lambda l: l.index):
                                if line2.name == line.name:
                                    continue
                                get_line_badge(line2, show_name=False, add_click=True,
                                               add_through=(line2.name in prev_lines or line2.name in next_lines))


def station_drawer(city: City, station: str, switch_to_timetable: Callable[[str, date], None]) -> None:
    """ Create station drawer """
    global AVAILABLE_STATIONS
    lines = sorted(AVAILABLE_STATIONS[station], key=lambda l: l.index)
    with ui.element("div").classes("flex items-center flex-wrap gap-1"):
        get_station_badge(
            station, show_line_badges=False, add_click=False, classes=BADGE_TEXT
        )
    with ui.element("div").classes("flex items-center flex-wrap gap-1"):
        for line in lines:
            get_line_badge(line, add_click=True)

    ui.separator()
    with ui.column().classes("w-full gap-y-0"):
        date_input = get_date_input(lambda d: station_cards.refresh(cur_date=d))
        ui.switch("Full-Distance only", on_change=lambda v: station_cards.refresh(full_only=v.value))
        ui.switch("Show ending trains", on_change=lambda v: station_cards.refresh(show_ending=v.value))
    station_cards(city, station, lines, cur_date=date.today())

    ui.button(
        "Show Timetable", icon="launch",
        on_click=lambda: switch_to_timetable(station, date.fromisoformat(date_input.value))
    ).props("outline").classes("w-full")


class LineTable:
    """ Class for displaying a table of lines, directions and data """

    def __init__(self, display_type: Literal["count", "first", "last"]) -> None:
        """ Constructor """
        self.display_type = display_type

    @ui.refreshable_method
    def create_table(
        self, station: str, station_lines: dict[str, set[Line]], start_date: date, train_list: list[Train | ThroughTrain],
        *, split_direction: bool = False
    ) -> None:
        """ Create a table for train counts """
        global AVAILABLE_LINES
        train_dict = count_trains(train_list, split_direction=split_direction)

        with ui.list().props("dense"):
            for line_names, direction_dict in sorted(
                train_dict.items(), key=lambda x: [len(x[0])] + [AVAILABLE_LINES[y].index for y in x[0]]
            ):
                for directions, trains in sorted(direction_dict.items(), key=lambda x: [to_pinyin(y)[0] for y in x[0]]):
                    if len(trains) == 0:
                        continue
                    with ui.item().classes("mb-2").props("dense").style("padding: 0"):
                        with ui.item_section().style("min-width: 10% !important"):
                            if self.display_type == "count":
                                ui.label(str(len(trains)))
                            elif self.display_type == "first":
                                first_train, first_time = find_first_train(trains, station)
                                first_dict = get_train_id_through(train_list, first_train.line, first_train.direction)
                                first_id = find_train_id(first_dict, first_train)
                                ui.label(first_time).on("click", partial(
                                    refresh_train_drawer,
                                    first_train, start_date, first_id, first_dict, station_lines
                                )).classes("cursor-pointer")
                            elif self.display_type == "last":
                                last_train, last_time = find_first_train(trains, station, reverse=True)
                                last_dict = get_train_id_through(train_list, last_train.line, last_train.direction)
                                last_id = find_train_id(last_dict, last_train)
                                ui.label(last_time).on("click", partial(
                                    refresh_train_drawer,
                                    last_train, start_date, last_id, last_dict, station_lines
                                )).classes("cursor-pointer")
                            else:
                                assert False, self.display_type
                        with ui.item_section().props("side"):
                            with ui.row().classes("items-center gap-x-1 gap-y-0"):
                                first = True
                                if split_direction:
                                    for line_name, direction in zip(line_names, directions):
                                        if first:
                                            first = False
                                        else:
                                            ui.icon("arrow_right_alt")
                                        get_line_badge(AVAILABLE_LINES[line_name], add_click=True)
                                        ui.label(direction)
                                else:
                                    for line_name in sorted(line_names, key=lambda x: AVAILABLE_LINES[x].index):
                                        if first:
                                            first = False
                                        else:
                                            ui.icon(LINE_TYPES["Through"][1])
                                        get_line_badge(AVAILABLE_LINES[line_name], add_click=True)


@binding.bindable_dataclass
class StationCardData:
    """ Data for station cards """
    count_icon: Literal["expand", "compress"] = "expand"
    first_icon: Literal["expand", "compress"] = "expand"
    show_first: Literal["First Train", "Last Train"] = "First Train"

    def count_clicked(self, train_count_table: LineTable) -> None:
        """ Toggle button visibility and refresh table """
        if self.count_icon == "expand":
            self.count_icon = "compress"
            train_count_table.create_table.refresh(split_direction=True)
        elif self.count_icon == "compress":
            self.count_icon = "expand"
            train_count_table.create_table.refresh(split_direction=False)
        else:
            assert False, self.count_icon

    def first_clicked(self, first_train_table: LineTable, *, toggle_expand: bool = True) -> None:
        """ Toggle button visibility and refresh table """
        if self.show_first == "First Train":
            first_train_table.display_type = "first"
        else:
            first_train_table.display_type = "last"
        if toggle_expand:
            self.first_icon = "compress" if self.first_icon == "expand" else "expand"
        first_train_table.create_table.refresh(split_direction=(self.first_icon == "compress"))


@ui.refreshable
def station_cards(
    city: City, station: str, lines: list[Line],
    *, cur_date: date, full_only: bool = False, show_ending: bool = False,
    card_data: StationCardData = StationCardData()
) -> None:
    """ Create cards for this station """
    global AVAILABLE_LINES

    all_trains, virtual_dict = get_all_trains(
        city, AVAILABLE_LINES, cur_date,
        include_relevant_lines_only={l.name for l in lines}, full_only=full_only, show_ending=show_ending
    )
    train_list = all_trains[station]
    virtual_transfers = [] if station not in virtual_dict else sorted(
        set(virtual_dict[station].keys()), key=lambda x: to_pinyin(x[0])[0]
    )

    with ui.column().classes("gap-y-4 w-full"):
        num_transfer = len(lines)
        num_virtual = len(virtual_transfers)
        with ui.grid(rows=(2 if num_virtual > 0 else 1), columns=2).classes("w-full"):
            if num_virtual > 0:
                with ui.card().classes("col-span-2 q-pa-sm"):
                    with ui.card_section().classes("p-0"):
                        ui.label("Virtual Transfers").classes(CARD_CAPTION)
                        for station2 in virtual_transfers:
                            with ui.row().classes("items-center gap-x-1 gap-y-0 mt-1"):
                                get_station_badge(station2)
            with ui.card().classes("q-pa-sm"):
                if num_virtual > 0:
                    ui.tooltip("real + virtual")
                with ui.card_section().classes("p-0"):
                    ui.label("# Lines").classes(CARD_CAPTION)
                    with ui.row().classes("items-center"):
                        ui.label(str(num_transfer)).classes(CARD_TEXT)
                        if num_virtual > 0:
                            ui.label("+" + str(num_virtual))
            with ui.card().classes("q-pa-sm"):
                with ui.card_section().classes("p-0"):
                    ui.label("# Trains").classes(CARD_CAPTION)
                    ui.label(str(len(train_list))).classes(CARD_TEXT)
        with ui.card().classes("col-span-2 q-pa-sm").classes("w-full"):
            with ui.card_section().classes("w-full p-0"):
                train_count_table = LineTable("count")
                with ui.row().classes("items-center justify-between"):
                    ui.label("Train For Each Line").classes(CARD_CAPTION)
                    ui.button(
                        icon=card_data.count_icon, on_click=lambda: card_data.count_clicked(train_count_table)
                    ).props("flat").classes("p-0").bind_icon(card_data, "count_icon")
                train_count_table.create_table(
                    station, city.station_lines, cur_date, train_list,
                    split_direction=(card_data.count_icon == "compress")
                )
        with ui.card().classes("col-span-2 q-pa-sm").classes("w-full"):
            with ui.card_section().classes("w-full p-0"):
                first_train_table = LineTable("first" if card_data.show_first == "First Train" else "last")
                with ui.row().classes("items-center justify-between"):
                    ui.toggle(
                        ["First Train", "Last Train"], value=card_data.show_first,
                        on_change=lambda: card_data.first_clicked(first_train_table, toggle_expand=False)
                    ).props("flat padding=0 no-caps").classes("gap-x-2").bind_value(card_data, "show_first")
                    ui.button(
                        icon=card_data.first_icon, on_click=lambda: card_data.first_clicked(first_train_table)
                    ).props("flat").classes("p-0").bind_icon(card_data, "first_icon")
                first_train_table.create_table(
                    station, city.station_lines, cur_date, train_list,
                    split_direction=(card_data.first_icon == "compress")
                )


def get_train_type(train: Train | ThroughTrain | PathInfo) -> list[str]:
    """ Get route types for train """
    if isinstance(train, tuple):
        return []
    elif isinstance(train, Train):
        stations = train.line.direction_stations(train.direction)
        start, end = stations[0], stations[-1]
        last_train = train
    else:
        start = train.first_train().line.direction_stations(train.first_train().direction)[0]
        end = train.last_train().line.direction_stations(train.last_train().direction)[-1]
        last_train = train.last_train()

    types: list[str] = []
    if last_train.loop_next is not None:
        types.append("Loop")
    elif (train.real_end if isinstance(train, Train) else train.last_train().real_end) != end:
        types.append("Short-Turn")
    else:
        types.append("Full")
    if (train.real_start if isinstance(train, Train) else train.first_train().real_start) != start:
        if types[0] == "Full":
            types = types[1:]
        types = ["Middle-Start"] + types
    if train.is_express():
        types.append("Express")
    return types


def get_train_repr(
    through_dict: dict[ThroughSpec, list[ThroughTrain]], train: Train | PathInfo
) -> tuple[Train | ThroughTrain | PathInfo, list[str], Train | None, Train | None, list[tuple[Line, str]]]:
    """ Display train timings """
    if isinstance(train, tuple):
        full_train: Train | ThroughTrain | PathInfo = train
        first_t = train[1][0][1]
        first_train = first_t if isinstance(first_t, Train) else None
        last_t = train[1][-1][1]
        last_train = last_t if isinstance(last_t, Train) else None
        start_repr = train[2].initial_time_repr()
        end_repr = train[2].arrival_time_repr()
        trains = {t.line.name: t for _, t in train[1] if isinstance(t, Train)}
        stations = [x[0] for x in expand_path(train[1], train[2].station)] + [train[2].station]
        lines = [(t.line, t.direction) for _, t in train[1] if isinstance(t, Train)]
    else:
        result = find_through_train(through_dict, train)
        if result is None:
            full_train = train
            start_repr = train.start_time_repr()
            end_repr = train.end_time_repr()
            first_train = train
            last_train = train
            trains = {train.line.name: train}
            stations = train.stations[:]
            if train.loop_next is not None:
                stations.append(train.loop_next.stations[0])
            lines = [(train.line, train.direction)]
        else:
            full_train = result[1]
            start_repr = full_train.start_time_repr()
            end_repr = full_train.end_time_repr()
            first_train = full_train.first_train()
            last_train = full_train.last_train()
            trains = full_train.trains
            stations = full_train.stations
            lines = [(t.line, t.direction) for t in full_train.trains.values()]

    with ui.element("div").classes("inline-flex flex-wrap items-center leading-tight gap-x-1"):
        get_station_badge(
            stations[0] if isinstance(train, tuple) or first_train is None else first_train.real_start,
            None if first_train is None else first_train.line,
            show_badges=False, show_line_badges=False
        )
        ui.label(start_repr)

        if len(lines) > 1 and not isinstance(train, tuple):
            for prev_line, inner_line in zip(lines, lines[1:]):
                inner_train = trains[inner_line[0].name]
                ui.icon("arrow_right_alt")
                get_station_badge(
                    inner_train.real_start, [prev_line[0], inner_train.line],
                    show_badges=False, show_line_badges=False
                )
                ui.label(inner_train.start_time_repr())

        ui.icon(
            last_train.line.get_direction_icon(last_train.direction) if not isinstance(train, tuple) and
            last_train is not None and last_train.loop_next is not None
            else "arrow_right_alt"
        )
        get_station_badge(
            stations[-1] if isinstance(train, tuple) or last_train is None or last_train.loop_next is not None
            else last_train.real_end, None if last_train is None else last_train.line,
            show_badges=False, show_line_badges=False
        )
        ui.label(
            last_train.loop_next.start_time_repr() if not isinstance(train, tuple) and
            last_train is not None and last_train.loop_next is not None
            else end_repr
        )

    return full_train, stations,\
        None if isinstance(train, tuple) else first_train, None if isinstance(train, tuple) else last_train, lines


def show_transfer_data(sum_walking: int, sum_stairs: int) -> None:
    """ Display transfer data neatly """
    with ui.row().classes("items-center gap-0 no-wrap"):
        ui.icon("directions_walk")
        ui.label(f"{sum_walking}m")
        ui.icon("stairs").classes("mx-[2px]")
        ui.label(str(sum_stairs))


def get_walking_html(key: str) -> str:
    """ Get the HTML for the walking distance + stair field """
    return f"""
<q-td key="{key}" :props="props">
    <div class="row items-center justify-center gap-0 no-wrap" v-if="props.value !== null">
        <q-icon name="directions_walk" />
        <div>{{{{ props.value[0] }}}}</div>
        <q-icon name="stairs" class="mx-[2px]" />
        <div>{{{{ props.value[1] }}}}</div>
    </div>
</q-td>
    """


def get_train_id_context(
    train_dict: dict[str, dict[str, dict[str, list[Train]]]], train: Train
) -> tuple[str, dict[str, Train]] | None:
    """ Get a full date-group ID context for a train. """
    date_group_dict = train_dict.get(train.line.name, {}).get(train.direction, {})
    train_list = date_group_dict.get(train.date_group)
    if train_list is None:
        return None
    id_dict = get_train_id(train_list)
    return find_train_id(id_dict, train), id_dict


def train_drawer(
    city: City, train: Train | PathInfo, start_date: date, train_id: str, train_id_dict: dict[str, Train] | None = None
) -> None:
    """ Create train drawer """
    global AVAILABLE_LINES, AVAILABLE_STATIONS
    train_dict = parse_all_trains(list(AVAILABLE_LINES.values()))
    _, through_dict = parse_through_train(train_dict, city.through_specs)

    ui.label(train_id).classes(BADGE_TEXT)
    full_train, stations, first_train, last_train, lines = get_train_repr(through_dict, train)
    is_route = isinstance(full_train, tuple)
    with ui.element("div").classes("flex items-center flex-wrap gap-1"):
        for line, direction in lines:
            get_line_badge(line, add_click=True)
            if not is_route:
                ui.label(direction)
        if len(lines) > 1 and not is_route:
            get_badge("Through", *ROUTE_TYPES["Through"])
    with ui.element("div").classes("flex items-center flex-wrap gap-1"):
        route_types = get_train_type(full_train)
        for route_type in route_types:
            get_badge(route_type, *ROUTE_TYPES[route_type])

    ui.separator()
    with ui.tabs() as tabs:
        info_tab = ui.tab("Info")
        timetable_tab = ui.tab("Timetable")

    physical = None
    if isinstance(full_train, tuple):
        skip_stations = [ss for _, t in full_train[1] if isinstance(t, Train) for ss in t.skip_stations]
        num_stations = len([s for s in stations if s not in skip_stations]) - 1
        distance = path_distance(full_train[1], full_train[2].station)
        duration = full_train[2].total_duration()
        calculator = ScoreCalculator(city.transfers, through_dict)
        total_outside = get_waiting_time(full_train, city.transfers, through_dict=through_dict, calculator=calculator)
        total_waiting = get_waiting_time(
            full_train, city.transfers, exclude_transfer=True, through_dict=through_dict, calculator=calculator
        )
        speed = segment_speed(distance, duration)
        op_speed = segment_speed(distance, duration - total_outside)
        has_skipped_stations = any(station in skip_stations for station in stations)
        num_lines = (
            full_train[2].actual_changes if full_train[2].actual_changes is not None
            else total_transfer(full_train[1], through_dict=through_dict)
        )
    else:
        if isinstance(full_train, Train):
            skip_stations = list(full_train.skip_stations)
            num_stations = len(full_train.service_stations()) - len(full_train.internal_skips())
        else:
            skip_stations = [s for t in full_train.trains.values() for s in t.skip_stations]
            num_stations = sum(len(t.service_stations()) - len(t.internal_skips())
                               for t in full_train.trains.values()) - len(full_train.trains) + 1
        distance = full_train.distance()
        duration = full_train.duration()
        speed = full_train.speed()
        physical = full_train if full_train.has_physical_extension() else None
        total_outside, total_waiting, op_speed = 0, 0, 0
        if isinstance(full_train, Train):
            has_skipped_stations = bool(full_train.skip_stations)
        else:
            has_skipped_stations = any(t.skip_stations for t in full_train.trains.values())
        num_lines = 0

    physical_duration = None if physical is None else physical.physical_duration()
    with ui.tab_panels(tabs, value=info_tab).classes("w-full h-full"):
        with ui.tab_panel(info_tab).classes("p-1"):
            with ui.grid(rows=(3 if is_route else 4), columns=2).classes("w-full"):
                with ui.card().classes("q-pa-sm"):
                    ui.tooltip(str(distance) + "m")
                    with ui.card_section().classes("p-0"):
                        ui.label("Distance").classes(CARD_CAPTION)
                        ui.label(distance_str(distance)).classes(CARD_TEXT)
                        if physical is not None:
                            ui.label(f"Full: {distance_str(physical.physical_distance())}")
                with ui.card().classes("q-pa-sm"):
                    with ui.card_section().classes("p-0"):
                        ui.label("Stations").classes(CARD_CAPTION)
                        ui.label(str(num_stations)).classes(CARD_TEXT)
                        if len(skip_stations) > 0:
                            ui.label(f"Skips: {len(skip_stations)}")
                with ui.card().classes("q-pa-sm"):
                    ui.tooltip(suffix_s("minute", duration))
                    with ui.card_section().classes("p-0"):
                        ui.label("Duration").classes(CARD_CAPTION)
                        ui.label(format_duration(duration)).classes(CARD_TEXT)
                        if physical is not None and physical_duration is not None:
                            ui.label(f"Full: {format_duration(physical_duration)}")
                with ui.card().classes("q-pa-sm"):
                    if isinstance(full_train, tuple):
                        have_dist, _, sum_walking, sum_stairs = total_transfer_duration(
                            start_date, full_train[1], city.transfers, through_dict,
                            allow_transfer_shortcuts=full_train[2].allow_transfer_shortcuts,
                            transfer_overrides=full_train[2].transfer_overrides
                        )
                        num_virtual = len([1 for _, t in full_train[1] if not isinstance(t, Train)])
                        if num_virtual > 0:
                            ui.tooltip(f"Virtual transfers: {num_virtual}")
                        with ui.card_section().classes("p-0"):
                            ui.label("Transfers").classes(CARD_CAPTION)
                            ui.label(str(num_lines)).classes(CARD_TEXT)
                            if have_dist:
                                show_transfer_data(sum_walking, sum_stairs)
                    else:
                        avg_dist = zero_div(distance, (num_stations - (
                            1 if last_train is not None and last_train.loop_next is None else 0
                        )))
                        ui.tooltip(f"{avg_dist:.2f}m")
                        with ui.card_section().classes("p-0"):
                            ui.label("Average Distance").classes(CARD_CAPTION)
                            ui.label(distance_str(avg_dist)).classes(CARD_TEXT)
                            if physical is not None:
                                ui.label(f"Full: {distance_str(zero_div(physical.physical_distance(), physical.physical_intervals()))}")
                with ui.card().classes("col-span-2 q-pa-sm"):
                    if is_route:
                        ui.tooltip("Operation speed: " + speed_str(op_speed))
                    with ui.card_section().classes("p-0"):
                        ui.label("Average Speed").classes(CARD_CAPTION)
                        ui.label(speed_str(speed)).classes(CARD_TEXT)
                        if physical is not None and physical_duration is not None:
                            ui.label(f"Full: {speed_str(segment_speed(physical.physical_distance(), physical_duration))}")
                        if is_route:
                            transfer_text = f"Waiting: {format_duration(total_waiting)}"
                            if total_outside > total_waiting:
                                transfer_text = f"Transfer: {format_duration(total_outside - total_waiting)} / {transfer_text}"
                            ui.label(transfer_text)
                if not isinstance(full_train, tuple):
                    line_train_type_card(full_train)

            if isinstance(full_train, tuple):
                ui.separator()
                ui.label("Score").classes(CARD_TEXT + " font-bold w-full text-center")
                with ui.grid(rows=1, columns=2).classes("w-full"):
                    score = calculator.breakdown(full_train)
                    for label, weights in (
                        ("Recommended", calculator.weights(full_train, "recommended")),
                        ("Transfers", calculator.weights(full_train, "less_transfer")),
                    ):
                        with ui.card().classes("q-pa-sm"):
                            ui.tooltip(score.tooltip(weights)).classes("whitespace-pre-line")
                            with ui.card_section().classes("p-0"):
                                ui.label(label).classes(CARD_CAPTION)
                                ui.label(f"{score.tenths(weights) / 10:.1f}").classes(CARD_TEXT)

        with ui.tab_panel(timetable_tab).classes("p-0 flex flex-col h-full drawers-train-timeline"):
            select_opt_default: Literal["all", "stop", "none"] = "none" if is_route else "all"
            with ui.column().classes("gap-y-0 w-full"):
                with ui.row().classes("w-full items-center"):
                    train_select = ui.select(
                        {
                            "none": "None", "num_station": "Station",
                            "duration": "Duration", "distance": "Distance", "speed": "Speed"
                        },
                        value="none", label="Show interval as",
                        on_change=lambda v: train_timeline.refresh(interval_metric=v.value)
                    ).classes("flex-1")
                    select_opt = {"all": "All"}
                    if has_skipped_stations:
                        select_opt["stop"] = "Stopping"
                    if is_route:
                        select_opt["none"] = "None"
                    ui.select(
                        select_opt, value=select_opt_default, label="Show station",
                        on_change=lambda v: train_timeline.refresh(show_station=v.value)
                    ).classes("flex-1")
                ui.switch(
                    "Show tally for each station", value=True,
                    on_change=lambda v: train_timeline.refresh(show_tally=v.value)
                ).bind_visibility_from(train_select, "value", backward=lambda v: v != "none")

            prev_train: Train | None = None
            if first_train is not None:
                prev_train = first_train.loop_prev
            if prev_train is not None:
                prev_context = get_train_id_context(train_dict, prev_train)
            else:
                prev_context = None
            if prev_context is not None and prev_train is not None:
                prev_id, prev_id_dict = prev_context
                ui.button(
                    "Previous: " + prev_id, icon="keyboard_double_arrow_up",
                    on_click=lambda t=prev_train, i=prev_id, d=prev_id_dict: refresh_train_drawer(
                        t, start_date, i, d, AVAILABLE_STATIONS
                    )
                ).props("no-caps outline").classes("gap-y-0 w-full")

            with ui.scroll_area().classes("flex-grow"):
                timeline_train_id_dict = train_id_dict
                if isinstance(full_train, Train):
                    current_context = get_train_id_context(train_dict, full_train)
                    timeline_train_id_dict = None if current_context is None else current_context[1]
                train_timeline(
                    train_dict, through_dict, timeline_train_id_dict, full_train, start_date,
                    city.transfers, city.virtual_transfers,
                    show_tally=True, show_station=select_opt_default
                )

            next_train: Train | None = None
            if last_train is not None:
                next_train = last_train.loop_next
            if next_train is not None:
                next_context = get_train_id_context(train_dict, next_train)
            else:
                next_context = None
            if next_context is not None and next_train is not None:
                next_id, next_id_dict = next_context
                ui.button(
                    "Next: " + next_id, icon="keyboard_double_arrow_down",
                    on_click=lambda t=next_train, i=next_id, d=next_id_dict: refresh_train_drawer(
                        t, start_date, i, d, AVAILABLE_STATIONS
                    )
                ).props("no-caps outline").classes("gap-y-0 w-full")


def in_display(station_list: list[tuple[str, str | None]], station_key: tuple[str, str | None]) -> bool:
    """ Determine if station element is in display list """
    return any(True for s, ln in station_list if s == station_key[0] and ln == station_key[1])


def timeline_station_skipped(
    station: str, line_train: tuple[str, bool, Line, Train] | str | None
) -> bool:
    """ Determine whether a concrete timeline entry passes rather than stops """
    return isinstance(line_train, tuple) and station in line_train[3].skip_stations


def get_transfer_waiting_time(
    transfer_time: TransferData, prev_time: TimeSpec, departure_time: TimeSpec, *, force_next_day: bool = False
) -> tuple[float, bool]:
    """ Return a transfer's wait and updated day rollover flag """
    prev_time = (prev_time[0], prev_time[1] or force_next_day)
    if diff_time_tuple(departure_time, prev_time) < 0:
        force_next_day = True
    adjusted_departure = (departure_time[0], departure_time[1] or force_next_day)
    return diff_time_tuple(adjusted_departure, prev_time) - transfer_time[0], force_next_day


def get_train_transfer_waiting_time(
    transfer_dict: dict[str, Transfer], start_date: date, prev_station: str, station: str,
    prev_train: Train, train: Train, *, force_next_day: bool = False,
    allow_transfer_shortcuts: bool = True,
    transfer_override: tuple[TransferData, bool] | None = None
) -> tuple[TimelineTransferData, bool]:
    """ Return a normal transfer's duration, wait, and updated day rollover flag """
    prev_time = prev_train.arrival_time_after(prev_station, station)
    if transfer_override is not None:
        transfer_time, is_special = transfer_override
    else:
        transfer_time, is_special = get_station_transfer_time(
            transfer_dict, station,
            prev_train.line, prev_train.direction, train.line, train.direction,
            start_date, *prev_time,
            allow_transfer_shortcuts=allow_transfer_shortcuts
        )
    if prev_train.line.name == train.line.name:
        regular_transfer_time: tuple[float, int | None, int | None] = (0.0, 0, 0)
    else:
        regular_transfer_time = transfer_dict[station].get_regular_transfer_time(
            prev_train.line, prev_train.direction, train.line, train.direction
        )
    waiting_time, force_next_day = get_transfer_waiting_time(
        transfer_time, prev_time, train.departure_time[station], force_next_day=force_next_day
    )
    return TimelineTransferData(
        transfer_time, regular_transfer_time, waiting_time, is_special
    ), force_next_day


def show_special_transfer_badge(regular_transfer_time: TransferData) -> None:
    """ Mark a time-limited shortcut and expose its regular transfer time """
    with ui.badge("Special", color="warning", text_color="black"):
        ui.tooltip("Normal transfer time: " + format_duration(regular_transfer_time[0]))


@ui.refreshable
def train_timeline(
    train_dict: dict[str, dict[str, dict[str, list[Train]]]], through_dict: dict[ThroughSpec, list[ThroughTrain]],
    train_id_dict: dict[str, Train] | None, train: Train | ThroughTrain | PathInfo, start_date: date,
    transfer_dict: dict[str, Transfer], virtual_dict: dict[tuple[str, str], Transfer], *,
    show_station: Literal["all", "stop", "none"] = "all",
    interval_metric: Literal["none", "num_station", "duration", "distance", "speed"] = "none", show_tally: bool
) -> None:
    """ Create a timeline for this train """
    global AVAILABLE_LINES
    train_id_dicts: dict[tuple[str, str], dict[str, Train]] | None = None
    transfer_time_dict: dict[tuple[str, str | None], TimelineTransferData] = {}
    if isinstance(train, tuple):
        allow_transfer_shortcuts = train[2].allow_transfer_shortcuts
        first_t = train[1][0][1]
        first_train = first_t if isinstance(first_t, Train) else None
        last_t = train[1][-1][1]
        last_train = last_t if isinstance(last_t, Train) else None

        # station, (first station, is through, line, train), arrival time
        stations: list[tuple[str, tuple[str, bool, Line, Train] | str | None, TimeSpec | None]] = []
        prev_train: Train | None = None
        last_station = train[1][0][0]
        is_first = True
        expanded_times: list[TimeSpec | None]
        if show_station == "none":
            expanded = train[1]
            expanded_times = [
                inner_train.arrival_time.get(inner_station) if isinstance(inner_train, Train) else None
                for inner_station, inner_train in expanded
            ]
        else:
            expanded = []
            expanded_times = []
            for path_index, (path_station, path_train) in enumerate(train[1]):
                if not isinstance(path_train, Train):
                    expanded.append((path_train[0], path_train))
                    expanded_times.append(None)
                    continue
                path_end = train[2].station if path_index == len(train[1]) - 1 else train[1][path_index + 1][0]
                path_times = path_train.arrival_time_virtual(path_station)
                for expanded_station in path_train.two_station_interval(
                    path_station, path_end, expand_all=True
                ):
                    expanded.append((expanded_station, path_train))
                    expanded_times.append(path_times.get(expanded_station))
        for i, (inner_station, inner_train) in enumerate(expanded):
            if isinstance(inner_train, Train):
                is_through = False
                if inner_train is not prev_train:
                    last_station = inner_station
                    query_result = find_through_train(through_dict, inner_train)
                    if query_result is not None:
                        query_prev = query_result[1].prev_train(inner_train)
                        is_through = False if query_prev is None else query_prev == prev_train
                stations.append((
                    inner_station,
                    (last_station, is_through, inner_train.line, inner_train),
                    expanded_times[i]
                ))
                prev_train = inner_train
            else:
                if is_first:
                    stations.append((
                        inner_station, train[2].initial_time_repr(), (train[2].initial_time, train[2].initial_day)
                    ))
                else:
                    prev_entry = expanded[i - 1][1]
                    previous_time = (
                        prev_entry.arrival_time_after(expanded[i - 1][0], inner_train[0])
                        if isinstance(prev_entry, Train) else None
                    )
                    stations.append((inner_station, None, previous_time))
                prev_train = None
            if is_first:
                is_first = False
        if last_train is None:
            stations.append((
                train[2].station, train[2].arrival_time_repr(), (train[2].arrival_time, train[2].arrival_day)
            ))
        else:
            stations.append((
                train[2].station, (train[1][-1][0], False, last_train.line, last_train),
                (train[2].arrival_time, train[2].arrival_day)
            ))
        overtaken: list[tuple[str, str, Train]] = []
        train_id_dicts = {}
        station_list: list[tuple[str, str | None]] = []  # (station, line), None if virtual
        if first_train is None:
            station_list.append((train[1][0][0], None))
        if last_train is None:
            station_list.append((train[2].station, None))
        force_next_day = False
        for i, (inner_station, inner_train) in enumerate(train[1]):
            if not isinstance(inner_train, Train):
                if i > 0:
                    station_list.append((inner_station, None))
                continue

            if i > 0:
                prev_station, prev_train_tuple = train[1][i - 1]
                if isinstance(prev_train_tuple, Train):
                    transfer_data, force_next_day = get_train_transfer_waiting_time(
                        transfer_dict, start_date, prev_station, inner_station, prev_train_tuple, inner_train,
                        force_next_day=force_next_day, allow_transfer_shortcuts=allow_transfer_shortcuts,
                        transfer_override=(
                            None if train[2].transfer_overrides is None
                            else train[2].transfer_overrides.get(i - 1)
                        )
                    )
                else:
                    first_virtual = i - 1
                    while first_virtual > 0 and not isinstance(train[1][first_virtual - 1][1], Train):
                        first_virtual -= 1
                    virtual_steps = [entry[1] for entry in train[1][first_virtual:i]]
                    assert all(not isinstance(step, Train) for step in virtual_steps)
                    virtual_data = [step[3] for step in virtual_steps if not isinstance(step, Train)]
                    if first_virtual == 0:
                        prev_time = (train[2].initial_time, train[2].initial_day)
                    else:
                        prev_prev = train[1][first_virtual - 1][1]
                        assert isinstance(prev_prev, Train), (train, i)
                        prev_time = prev_prev.arrival_time_after(
                            train[1][first_virtual - 1][0], train[1][first_virtual][0]
                        )
                    transfer_time = (
                        sum(data[0] for data in virtual_data),
                        sum(data[1] or 0 for data in virtual_data) if all(data[1] is not None for data in virtual_data) else None,
                        sum(data[2] or 0 for data in virtual_data) if all(data[2] is not None for data in virtual_data) else None
                    )
                    waiting_time, force_next_day = get_transfer_waiting_time(
                        transfer_time, prev_time, inner_train.departure_time[inner_station],
                        force_next_day=force_next_day
                    )
                    regular_transfer_time = virtual_dict[
                        (prev_train_tuple[0], prev_train_tuple[1])
                    ].get_regular_transfer_time(*prev_train_tuple[2])
                    transfer_data = TimelineTransferData(
                        transfer_time, regular_transfer_time, waiting_time, prev_train_tuple[4]
                    )
                transfer_time_dict[(inner_station, inner_train.line.name)] = transfer_data

            next_station = train[2].station if i == len(train[1]) - 1 else train[1][i + 1][0]
            station_list.extend([
                (s, inner_train.line.name)
                for s in inner_train.arrival_time_two_station(inner_station, next_station, inclusive=True).keys()
            ])
            train_id_dicts[(inner_train.line.name, inner_train.direction)] = get_train_id(
                train_dict[inner_train.line.name][inner_train.direction][inner_train.date_group]
            )
            force_next_day = force_next_day or inner_train.arrival_time_after(inner_station, next_station)[1]
            if not inner_train.is_express():
                continue
            overtaken += find_overtaken(
                inner_train, train_dict[inner_train.line.name][inner_train.direction][inner_train.date_group]
            )

        last_train_tuple = train[1][-1][1]
        if not isinstance(last_train_tuple, Train):
            # Add final virtual transfer text
            regular_transfer_time = terminal_transfer_data(virtual_dict[
                (last_train_tuple[0], last_train_tuple[1])
            ].get_regular_transfer_time(*last_train_tuple[2]))
            transfer_time_dict[(train[2].station, None)] = TimelineTransferData(
                terminal_transfer_data(last_train_tuple[3]), regular_transfer_time, None, last_train_tuple[4]
            )
    elif isinstance(train, Train):
        stations = [(s, (train.real_start, False, train.line, train), train.arrival_time.get(s)) for s in train.stations]
        first_train = train
        last_train = train
        overtaken = []
        if train.is_express():
            overtaken = find_overtaken(train, train_dict[train.line.name][train.direction][train.date_group])
        station_list = [(st, train.line.name) for st in train.stations if st in train.arrival_time.keys()]
    else:
        station_lines_temp = train.station_lines(prev_on_transfer=False)
        stations = [(s, (
            station_lines_temp[s][2].real_start, True, station_lines_temp[s][0], station_lines_temp[s][2]
        ), t) for s, _, t in train.arrival_times(with_passing=True)]
        first_train = train.first_train()
        last_train = train.last_train()
        overtaken = []
        for inner_line, inner_train in train.trains.items():
            if inner_train.is_express():
                overtaken += find_overtaken(
                    inner_train, train_dict[inner_line][inner_train.direction][inner_train.date_group]
                )
        station_list = [(st, ln) for st, ln, _ in train.arrival_times()]
    overtaken_dict: dict[str, list[tuple[str, Train]]] = {}
    for station1, station2, overtaken_train in overtaken:
        if station1 not in overtaken_dict:
            overtaken_dict[station1] = []
        overtaken_dict[station1].append((station2, overtaken_train))

    station_lines = parse_station_lines(AVAILABLE_LINES)
    if not isinstance(train, tuple) and last_train is not None and last_train.loop_next is not None:
        stations.append((last_train.loop_next.stations[0], (
            last_train.loop_next.stations[0], False, last_train.loop_next.line, last_train.loop_next
        ), last_train.loop_next.arrival_time.get(last_train.loop_next.stations[0])))

    if show_station != "all" and not isinstance(train, tuple):
        while stations and timeline_station_skipped(stations[0][0], stations[0][1]):
            stations.pop(0)
        while stations and timeline_station_skipped(stations[-1][0], stations[-1][1]):
            stations.pop()

    tally_num_sta = 0
    interval_num_sta: int | None = 0
    tally_duration = 0
    interval_duration: int | None = 0
    real_interval_duration: float | None = 0
    tally_dist = 0
    interval_dist: int | None = 0
    next_station = ""
    with ui.timeline(side="right", layout="comfortable"):
        for i, (station, line_train, arrival_time) in enumerate(stations):
            station_key = (station, line_train[2].name if isinstance(line_train, tuple) else None)
            in_service = not isinstance(line_train, tuple) or station in line_train[3].service_stations()
            if timeline_station_skipped(station, line_train) and show_station != "all":
                continue

            transfer_str: tuple[str, str, int | None, int | None] = ("", "", None, None)
            special_transfer: TimelineTransferData | None = None
            if i < len(stations) - 1:
                next_station = stations[i + 1][0]
                next_key_lt = stations[i + 1][1]
                next_time = stations[i + 1][2]
                next_key = (next_station, next_key_lt[2].name if isinstance(next_key_lt, tuple) else None)
                interval_num_sta = 1
                if i == len(stations) - 2 and isinstance(next_key_lt, tuple) and (
                    last_train is not None and last_train.loop_next is not None and next_key_lt[3] is last_train.loop_next
                ):
                    transfer_time_value: TimelineTransferData | None = None
                else:
                    j = min(i + 2, len(stations))
                    if show_station != "all" or (in_display(station_list, station_key) and not in_display(station_list, next_key)):
                        while timeline_station_skipped(next_station, next_key_lt) and j < len(stations):
                            next_station = stations[j][0]
                            next_key_lt = stations[j][1]
                            next_time = stations[j][2]
                            next_key = (next_station, next_key_lt[2].name if isinstance(next_key_lt, tuple) else None)
                            j += 1
                            interval_num_sta += 1
                        if timeline_station_skipped(next_station, next_key_lt):
                            next_station, next_key_lt, next_time = stations[i + 1]
                            next_key = (next_station, next_key_lt[2].name if isinstance(next_key_lt, tuple) else None)
                            interval_num_sta = 1
                    transfer_time_value = transfer_time_dict.get(next_key)
                if next_time is None or arrival_time is None:
                    interval_num_sta = None
                    interval_duration = None
                    real_interval_duration = None
                    interval_dist = None
                else:
                    interval_start = arrival_time
                    if isinstance(line_train, tuple) and station in line_train[3].departure_time:
                        interval_start = line_train[3].departure_time[station]
                    interval_duration = diff_time_tuple(next_time, interval_start)
                    if transfer_time_value is None:
                        real_interval_duration = interval_duration
                    elif transfer_time_value.waiting_time is None:
                        transfer_str = (
                            f"Transfer: {format_duration(transfer_time_value.transfer_time[0])}", "",
                            transfer_time_value.transfer_time[1], transfer_time_value.transfer_time[2]
                        )
                        real_interval_duration = interval_duration - transfer_time_value.transfer_time[0]
                    else:
                        transfer_str = (
                            f"Transfer: {format_duration(transfer_time_value.transfer_time[0])}",
                            f"Waiting: {format_duration(transfer_time_value.waiting_time)}",
                            transfer_time_value.transfer_time[1], transfer_time_value.transfer_time[2]
                        )
                        real_interval_duration = interval_duration - (
                            transfer_time_value.transfer_time[0] + transfer_time_value.waiting_time
                        )
                    if transfer_time_value is not None and transfer_time_value.is_special:
                        special_transfer = transfer_time_value
                    if isinstance(line_train, tuple):
                        if station in line_train[3].arrival_time:
                            interval_num_sta = len(line_train[3].two_station_interval(station, next_station, expand_all=True))
                            interval_dist = line_train[3].two_station_dist(station, next_station)
                        else:
                            next_train = line_train[3].loop_next
                            assert next_train is not None and station in next_train.arrival_time, (line_train, station)
                            interval_num_sta = len(next_train.two_station_interval(station, next_station, expand_all=True))
                            interval_dist = next_train.two_station_dist(station, next_station)
                    else:
                        interval_num_sta = 1
                        interval_dist = 0
            if isinstance(line_train, tuple) and (not in_service or (
                i < len(stations) - 1 and next_station in line_train[3].stations and
                next_station not in line_train[3].service_stations() and line_train[3].loop_next is None
            )):
                interval_num_sta = None
                interval_duration = None
                real_interval_duration = None
                interval_dist = None
            if interval_metric == "none" or i == len(stations) - 1:
                interval_str: str | None = None
            elif interval_metric == "num_station":
                interval_str = None if interval_num_sta is None or (
                    (not isinstance(line_train, tuple) or show_station != "none") and interval_num_sta == 1
                ) else suffix_s("station", interval_num_sta)
            elif interval_metric == "duration":
                interval_str = None if real_interval_duration is None else format_duration(
                    real_interval_duration, consider_zero=True
                )
            elif interval_metric == "distance":
                interval_str = None if interval_dist is None else distance_str(interval_dist)
            elif interval_metric == "speed":
                interval_str = None if real_interval_duration is None or interval_dist is None else speed_str(
                    segment_speed(interval_dist, real_interval_duration)
                )
            if interval_metric == "none" or i == 0:
                tally_str: str | None = None
            elif interval_metric == "num_station":
                tally_str = None if interval_num_sta is None else "+" + str(tally_num_sta)
            elif interval_metric == "duration":
                tally_str = None if interval_duration is None else "+" + format_duration(tally_duration)
            elif interval_metric == "distance":
                tally_str = None if interval_dist is None else "+" + distance_str(tally_dist)
            elif interval_metric == "speed":
                tally_str = None if interval_duration is None or interval_dist is None else speed_str(
                    segment_speed(tally_dist, tally_duration)
                )
            if interval_num_sta is not None:
                tally_num_sta += interval_num_sta
            if interval_duration is not None:
                tally_duration += interval_duration
                if isinstance(line_train, tuple):
                    tally_duration += line_train[3].stopping_time(station)
            if interval_dist is not None:
                tally_dist += interval_dist

            if arrival_time is None:
                subtitle = line_train if isinstance(line_train, str) else "passing"
            elif i == 0 and isinstance(line_train, tuple) and station in line_train[3].departure_time:
                subtitle = get_time_repr(*line_train[3].departure_time[station])
            else:
                subtitle = get_time_repr(*arrival_time)
                if i < len(stations) - 1 and isinstance(line_train, tuple) and station in line_train[3].departure_time:
                    depart_time = line_train[3].departure_time[station]
                    if depart_time != arrival_time:
                        subtitle += "/" + get_time_repr(*depart_time)
            if show_tally and in_service and tally_str is not None:
                subtitle += "\n" + tally_str

            if not isinstance(line_train, tuple):
                with ui.timeline_entry(
                    subtitle=subtitle, side="right", color="black",
                    icon=(None if i == len(stations) - 1 else "multiple_stop")
                ) as entry:
                    if i < len(stations) - 1:
                        ui.label("Virtual transfer")
                        if transfer_str[0] != "":
                            ui.label(transfer_str[0])
                        if special_transfer is not None:
                            show_special_transfer_badge(special_transfer.regular_transfer_time)
                        if transfer_str[2] is not None and transfer_str[3] is not None:
                            show_transfer_data(transfer_str[2], transfer_str[3])
                        if transfer_str[1] != "":
                            ui.label(transfer_str[1])
                with entry.add_slot("subtitle"):
                    ui.label(subtitle).classes("whitespace-pre-line")
                with entry.add_slot("title"):
                    with ui.column().classes("gap-y-1"):
                        with ui.row().classes("items-center gap-1"):
                            get_station_badge(station, show_badges=False, show_line_badges=False)
                continue

            last_station, is_through, line, single_train = line_train
            express_icon = line.station_badges[line.stations.index(station)]
            if 0 < i < len(stations) - 1 and station == last_station:
                previous_line_train = stations[i - 1][1]
                is_same_line_change = isinstance(previous_line_train, tuple) and (
                    previous_line_train[3] is not single_train and
                    previous_line_train[2].name == line.name and
                    previous_line_train[3].direction == single_train.direction
                )
                if is_through:
                    express_icon = "south"
                elif is_same_line_change:
                    express_icon = "alt_route"
                else:
                    express_icon = "sync"
            elif timeline_station_skipped(station, line_train):
                express_icon = "keyboard_double_arrow_down"
            elif line_train[3].stopping_time(station) > 0:
                express_icon = "pause"

            if isinstance(train, tuple):
                display_icon = express_icon
            elif i == 0 and first_train is not None and first_train.loop_prev is not None:
                display_icon = first_train.line.get_direction_icon(first_train.direction)
            elif i == len(stations) - 1 and last_train is not None and last_train.loop_next is not None:
                display_icon = last_train.line.get_direction_icon(last_train.direction)
            else:
                display_icon = express_icon
            with ui.timeline_entry(
                subtitle=subtitle, side="right", color=f"line-{line.index}", icon=display_icon
            ) as entry:
                if (
                    i == len(stations) - 1 or not in_display(station_list, station_key) or
                    len(stations) == 1 or not in_display(station_list, next_key)
                ):
                    between_stations: list[str] = []
                elif station not in single_train.arrival_time:
                    assert single_train.loop_next is not None and station in single_train.loop_next.arrival_time, (single_train, station)
                    between_stations = single_train.loop_next.two_station_interval(
                        station, next_station, expand_all=True
                    )
                else:
                    between_stations = single_train.two_station_interval(
                        station, next_station, expand_all=True
                    )
                if i != len(stations) - 1 and any(s in overtaken_dict for s in between_stations) and train_id_dict is not None:
                    with ui.card().props("flat").classes("q-pa-sm mb-2 bg-secondary"):
                        with ui.card_section().classes("p-0"):
                            with ui.row().classes("items-center gap-x-1"):
                                ui.icon("double_arrow")
                                ui.label("Overtaken:")
                            for overtaken_next, overtaken_train in sorted(
                                [t for s in between_stations if s in overtaken_dict for t in overtaken_dict[s]],
                                key=lambda x: get_time_str(*x[1].departure_time[station]), reverse=True
                            ):
                                if diff_time_tuple(
                                    overtaken_train.departure_time[station], line_train[3].departure_time[station]
                                ) < 0 and interval_num_sta is not None and interval_num_sta > 1:
                                    overtaken_next = next_station
                                with ui.row().classes("items-center gap-x-1 gap-y-0 mt-1"):
                                    overtaken_id = find_train_id(train_id_dict, overtaken_train)
                                    with ui.label(overtaken_id).classes("cursor-pointer").on(
                                        "click", lambda t=overtaken_train, d=overtaken_id: refresh_train_drawer(
                                            t, start_date, d, train_id_dict, station_lines
                                        )
                                    ):
                                        with ui.tooltip().add_slot("default"):
                                            with ui.element("div").classes("inline-flex flex-wrap items-center leading-tight gap-x-1"):
                                                ui.label(station)
                                                if overtaken_next == station:
                                                    ui.label(get_time_repr(*overtaken_train.arrival_time[station]))
                                                else:
                                                    ui.label(get_time_repr(*overtaken_train.departure_time[station]))
                                                ui.icon("arrow_right_alt")
                                                if overtaken_next == station:
                                                    ui.label(get_time_repr(*overtaken_train.departure_time[station]))
                                                else:
                                                    ui.label(overtaken_next)
                                                    ui.label(get_time_repr(*overtaken_train.arrival_time[overtaken_next]))
                if i != len(stations) - 1:
                    if interval_str is not None:
                        ui.label(interval_str)
                    next_tuple = stations[i + 1][1]
                    if not isinstance(next_tuple, tuple) or not next_tuple[1]:
                        is_same_line_change = isinstance(next_tuple, tuple) and (
                            next_tuple[3] is not single_train and
                            next_tuple[2].name == line.name and
                            next_tuple[3].direction == single_train.direction
                        )
                        if transfer_str[0] != "" and not is_same_line_change:
                            ui.label(transfer_str[0])
                        if special_transfer is not None and not is_same_line_change:
                            show_special_transfer_badge(special_transfer.regular_transfer_time)
                        if not is_same_line_change and transfer_str[2] is not None and transfer_str[3] is not None:
                            show_transfer_data(transfer_str[2], transfer_str[3])
                        if transfer_str[1] != "":
                            ui.label(transfer_str[1])

            with entry.add_slot("subtitle"):
                ui.label(subtitle).classes("whitespace-pre-line")
            with entry.add_slot("title"):
                with ui.column().classes("gap-y-1"):
                    with ui.row().classes("items-center gap-1"):
                        get_station_badge(
                            station, prefer_line=line, show_badges=False, show_line_badges=False,
                            add_line_click=unequal(line.name)
                        )

                    if isinstance(train, tuple):
                        if i == 0 or station == last_station:
                            with ui.row().classes("items-center gap-x-1 gap-y-1"):
                                get_line_badge(line, add_click=True, force_icon_dir=single_train.direction)
                                assert train_id_dicts is not None, train_id_dicts
                                train_id = find_train_id(
                                    train_id_dicts[(single_train.line.name, single_train.direction)], single_train
                                )
                                ui.label(train_id).classes("cursor-pointer text-sm font-normal leading-none whitespace-nowrap").on(
                                    "click", lambda t=single_train, tid=train_id: refresh_train_drawer(
                                        t, start_date, tid, train_id_dicts[(t.line.name, t.direction)], station_lines
                                    )
                                )
                    else:
                        prev_lt = line_train if i == 0 else stations[i - 1][1]
                        assert isinstance(prev_lt, tuple), prev_lt
                        other_lines = [l for l in station_lines[station] if l.name != line.name and l.name != prev_lt[2].name]
                        if len(other_lines) > 0:
                            with ui.row().classes("items-center gap-x-1"):
                                for line2 in sorted(other_lines, key=lambda l: l.index):
                                    get_line_badge(line2, show_name=False, add_click=True)


@ui.refreshable
def right_drawer(
    city: City, drawer: RightDrawer,
    switch_to_trains: Callable[[Line, str], None], switch_to_timetable: Callable[[str, date], None], *,
    drawer_type: Literal["line", "station", "train"] | None = None, train_dict: dict[str, Train] | None = None
) -> None:
    """ Create the right drawer """
    global RIGHT_DRAWER, SELECTED_LINE, SELECTED_STATION, SELECTED_TRAIN
    RIGHT_DRAWER = drawer
    if drawer_type is None:
        return
    elif drawer_type == "line":
        if SELECTED_LINE is None:
            return
        SELECTED_STATION = None
        SELECTED_TRAIN = None
        line_drawer(city, SELECTED_LINE, switch_to_trains)
    elif drawer_type == "station":
        if SELECTED_STATION is None:
            return
        SELECTED_LINE = None
        SELECTED_TRAIN = None
        station_drawer(city, SELECTED_STATION, switch_to_timetable)
    elif drawer_type == "train":
        if SELECTED_TRAIN is None:
            return
        SELECTED_LINE = None
        SELECTED_STATION = None
        train_drawer(city, SELECTED_TRAIN[0], SELECTED_TRAIN[1], SELECTED_TRAIN[2], train_dict)


def refresh_line_drawer(selected_line: Line, lines: dict[str, Line]) -> None:
    """ Refresh line drawer """
    global RIGHT_DRAWER, SELECTED_LINE, AVAILABLE_LINES, AVAILABLE_STATIONS
    assert RIGHT_DRAWER is not None, (RIGHT_DRAWER, SELECTED_LINE, selected_line)
    changed = (SELECTED_LINE is None or SELECTED_LINE.name != selected_line.name)
    SELECTED_LINE = selected_line
    AVAILABLE_LINES = lines
    AVAILABLE_STATIONS = parse_station_lines(lines)
    if SELECTED_LINE.name not in AVAILABLE_LINES:
        RIGHT_DRAWER.hide()
        return

    right_drawer.refresh(drawer_type="line")
    if changed:
        RIGHT_DRAWER.show()
    else:
        RIGHT_DRAWER.toggle()


def refresh_station_drawer(selected_station: str, station_lines: dict[str, set[Line]]) -> None:
    """ Refresh station drawer """
    global RIGHT_DRAWER, SELECTED_STATION, AVAILABLE_LINES, AVAILABLE_STATIONS
    assert RIGHT_DRAWER is not None, (RIGHT_DRAWER, SELECTED_STATION, selected_station)
    changed = (SELECTED_STATION is None or SELECTED_STATION != selected_station)
    SELECTED_STATION = selected_station
    AVAILABLE_LINES = {l.name: l for ls in station_lines.values() for l in ls}
    AVAILABLE_STATIONS = station_lines
    if SELECTED_STATION not in AVAILABLE_STATIONS:
        RIGHT_DRAWER.hide()
        return

    right_drawer.refresh(drawer_type="station")
    if changed:
        RIGHT_DRAWER.show()
    else:
        RIGHT_DRAWER.toggle()


def have_unavailable_line(selected_train: Train | PathInfo) -> bool:
    """ Determine if there are unavailable lines """
    if isinstance(selected_train, Train):
        if selected_train.line.name not in AVAILABLE_LINES:
            return True
    elif any(train.line.name not in AVAILABLE_LINES for _, train in selected_train[1] if isinstance(train, Train)):
        return True
    return False


def refresh_train_drawer(
    selected_train: Train | PathInfo, start_date: date, train_id: str, train_dict: dict[str, Train] | None,
    station_lines: dict[str, set[Line]]
) -> None:
    """ Refresh train drawer """
    global RIGHT_DRAWER, SELECTED_TRAIN, AVAILABLE_LINES, AVAILABLE_STATIONS
    assert RIGHT_DRAWER is not None, (RIGHT_DRAWER, SELECTED_TRAIN, selected_train)
    changed = (SELECTED_TRAIN is None or SELECTED_TRAIN != selected_train)
    SELECTED_TRAIN = (selected_train, start_date, train_id)
    AVAILABLE_LINES = {l.name: l for ls in station_lines.values() for l in ls}
    AVAILABLE_STATIONS = station_lines
    if have_unavailable_line(selected_train):
        RIGHT_DRAWER.hide()
        return

    right_drawer.refresh(train_dict=train_dict, drawer_type="train")
    if changed:
        RIGHT_DRAWER.show()
    else:
        RIGHT_DRAWER.toggle()


def assign_globals(lines: dict[str, Line], station_lines: dict[str, set[Line]]) -> None:
    """ Assign global variables """
    global AVAILABLE_LINES, AVAILABLE_STATIONS
    AVAILABLE_LINES = lines
    AVAILABLE_STATIONS = station_lines


def refresh_drawer(lines: dict[str, Line], station_lines: dict[str, set[Line]]) -> None:
    """ Refresh drawer on change """
    global RIGHT_DRAWER, SELECTED_LINE
    assert RIGHT_DRAWER is not None, (RIGHT_DRAWER, SELECTED_LINE, lines)
    assign_globals(lines, station_lines)
    if SELECTED_LINE is not None and SELECTED_LINE.name not in lines:
        RIGHT_DRAWER.hide()
        return
    if SELECTED_STATION is not None and SELECTED_STATION not in station_lines:
        RIGHT_DRAWER.hide()
        return
    if SELECTED_TRAIN is not None and have_unavailable_line(SELECTED_TRAIN[0]):
        RIGHT_DRAWER.hide()
        return
    right_drawer.refresh()
