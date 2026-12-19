#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Frontend - Main Page - Timetable Tab """

# Libraries
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import partial
from typing import TypeVar

from nicegui import background_tasks, binding, run, ui

from src.city.city import City
from src.city.line import Line
from src.city.through_spec import ThroughSpec
from src.city.train_route import TrainRoute
from src.common.common import get_time_str, direction_repr, suffix_s, to_pinyin, TimeSpec, to_minutes, from_minutes
from src.routing.through_train import ThroughTrain, parse_through_train, find_through_train
from src.routing.train import Train, parse_trains, parse_all_trains, get_train_id
from src.ui.common import get_date_input, get_time_input, get_default_station, get_station_selector_options, \
    get_line_selector_options, find_train_id, ROUTE_TYPES, get_time_range
from src.ui.drawers import get_line_badge, get_line_direction_repr, get_station_badge, refresh_train_drawer, \
    get_train_repr, get_train_type, get_badge
from src.ui.info_tab import InfoData
from src.ui.timetable.rendering import HourRow, render_token
from src.ui.timetable.style_editor import open_style_editor
from src.ui.timetable.styles import RouteKey, ResolvedStyle, StyleMode, FilterMode, \
    TimetablePresentation, css_color, format_time, route_key, table_css
from src.ui.upcoming_departures import TrainDict, UpcomingDeparture, build_upcoming_board, countdown_label, \
    get_upcoming_filter_departures

FilterOption = TypeVar("FilterOption")
UPCOMING_COMBINED = "Combined"
UPCOMING_PER_LINE = "Per line"
UPCOMING_PER_DIRECTION = "Per direction"


@binding.bindable_dataclass
class TimetableData:
    """ Data for the timetable tab """
    info_data: InfoData
    station: str
    cur_date: date
    train_dict: dict[tuple[str, str], list[Train]]
    through_dict: dict[ThroughSpec, list[ThroughTrain]]
    train_dict_key: tuple[str, date, tuple[str, ...]] | None
    through_dict_key: tuple[str, ...] | None


@dataclass(frozen=True)
class FilterTrain:
    """ Filterable properties of one line segment or canonical Upcoming departure """
    train: Train
    route_keys: tuple[tuple[str, str], ...]
    start_station: str
    end_station: str
    tags: tuple[str, ...]
    departure_minute: int
    start_minute: int
    end_minute: int
    duration: int


def get_filter_train(train: Train, station: str, *, is_through: bool) -> FilterTrain:
    """ Adapt a train to the shared filter model """
    tags = get_train_type(train)
    if is_through:
        tags.append("Through")
    if len(tags) > 1 and "Full" in tags:
        tags.remove("Full")
    end_station = train.loop_next.stations[0] if train.loop_next is not None else train.stations[-1]
    return FilterTrain(
        train=train,
        route_keys=tuple((train.direction, route.name) for route in train.routes),
        start_station=train.stations[0],
        end_station=end_station,
        tags=tuple(dict.fromkeys(tags)),
        departure_minute=to_minutes(*train.departure_time[station]),
        start_minute=to_minutes(*train.start_time()),
        end_minute=to_minutes(*train.last_time()),
        duration=train.duration(),
    )


class TrainFilterState:
    """ Composed, card-local filtering state shared by timetable and Upcoming cards """
    RANGE_NAMES = ("departure", "start", "end", "duration")

    def __init__(self, items: Iterable[FilterTrain]) -> None:
        """ Constructor """
        self.active_menu: FilterMode = "route"
        self.route_defs: dict[tuple[str, str], TrainRoute] = {}
        self.route_options: set[tuple[str, str]] = set()
        self.start_options: set[str] = set()
        self.end_options: set[str] = set()
        self.tag_options: set[str] = set()
        self.selected_routes: set[tuple[str, str]] = set()
        self.selected_starts: set[str] = set()
        self.selected_ends: set[str] = set()
        self.selected_tags: set[str] = set()
        self.bounds: dict[str, tuple[int, int]] = {}
        self.ranges: dict[str, tuple[int, int]] = {}
        self.update_options(items, initial=True)

    @staticmethod
    def _bounds(values: Iterable[int]) -> tuple[int, int]:
        """ Return stable slider bounds, including for cards without filterable trains """
        value_list = list(values)
        return (0, 0) if not value_list else (min(value_list), max(value_list))

    @staticmethod
    def _reconcile_selection(
        selected: set[FilterOption], old: set[FilterOption], new: set[FilterOption]
    ) -> set[FilterOption]:
        """ Preserve choices while selecting options newly introduced by a live schedule change """
        return (selected & new) | (new - old)

    def update_options(self, items: Iterable[FilterTrain], *, initial: bool = False) -> None:
        """ Refresh option domains without losing active filters during live clock updates """
        item_list = list(items)
        old_routes = self.route_options
        old_starts = self.start_options
        old_ends = self.end_options
        old_tags = self.tag_options
        old_bounds = self.bounds.copy()

        self.route_defs = {
            (item.train.direction, route.name): route
            for item in item_list for route in item.train.routes
        }
        self.route_options = set(self.route_defs)
        self.start_options = {item.start_station for item in item_list}
        self.end_options = {item.end_station for item in item_list}
        self.tag_options = {tag for item in item_list for tag in item.tags}
        self.bounds = {
            "departure": self._bounds(item.departure_minute for item in item_list),
            "start": self._bounds(item.start_minute for item in item_list),
            "end": self._bounds(item.end_minute for item in item_list),
            "duration": self._bounds(item.duration for item in item_list),
        }
        if initial:
            self.reset()
            return

        self.selected_routes = self._reconcile_selection(
            self.selected_routes, old_routes, self.route_options
        )
        self.selected_starts = self._reconcile_selection(
            self.selected_starts, old_starts, self.start_options
        )
        self.selected_ends = self._reconcile_selection(
            self.selected_ends, old_ends, self.end_options
        )
        self.selected_tags = self._reconcile_selection(
            self.selected_tags, old_tags, self.tag_options
        )
        for name in self.RANGE_NAMES:
            old_range = self.ranges.get(name, old_bounds.get(name, self.bounds[name]))
            old_bound = old_bounds.get(name, self.bounds[name])
            new_bound = self.bounds[name]
            if old_range == old_bound:
                self.ranges[name] = new_bound
            else:
                self.ranges[name] = (
                    max(new_bound[0], min(old_range[0], new_bound[1])),
                    max(new_bound[0], min(old_range[1], new_bound[1])),
                )

    def reset(self) -> None:
        """ Restore every filter pane to its complete option domain """
        self.selected_routes = self.route_options.copy()
        self.selected_starts = self.start_options.copy()
        self.selected_ends = self.end_options.copy()
        self.selected_tags = self.tag_options.copy()
        self.ranges = self.bounds.copy()

    def is_dirty(self) -> bool:
        """ Whether this card currently excludes any trains """
        return any((
            self.selected_routes != self.route_options,
            self.selected_starts != self.start_options,
            self.selected_ends != self.end_options,
            self.selected_tags != self.tag_options,
            self.ranges != self.bounds,
        ))

    def matches(self, item: FilterTrain) -> bool:
        """ Apply OR within categories and AND between categories/ranges """
        if self.route_options and not any(key in self.selected_routes for key in item.route_keys):
            return False
        if self.start_options and item.start_station not in self.selected_starts:
            return False
        if self.end_options and item.end_station not in self.selected_ends:
            return False
        if self.tag_options and not any(tag in self.selected_tags for tag in item.tags):
            return False
        values = {
            "departure": item.departure_minute,
            "start": item.start_minute,
            "end": item.end_minute,
            "duration": item.duration,
        }
        return all(self.ranges[name][0] <= values[name] <= self.ranges[name][1]
                   for name in self.RANGE_NAMES)


def get_train_dicts(lines: Iterable[Line], dates: Iterable[date]) -> dict[date, TrainDict]:
    """ Get train dictionaries for several dates while parsing every line only once """
    date_list = list(dict.fromkeys(dates))
    result: dict[date, TrainDict] = {cur_date: {} for cur_date in date_list}
    for line in lines:
        single_dict = parse_trains(line)
        for direction, direction_dict in single_dict.items():
            for cur_date in date_list:
                for date_group, train_list in direction_dict.items():
                    if not line.date_groups[date_group].covers(cur_date):
                        continue
                    result[cur_date][(line.name, direction)] = train_list
                    break
    return result


def get_train_dict(lines: Iterable[Line], cur_date: date) -> TrainDict:
    """ Get a dictionary of (line, direction) -> trains for one date """
    return get_train_dicts(lines, [cur_date])[cur_date]


def timetable_tab(city: City, data: TimetableData) -> None:
    """ Timetable tab for the main page """
    rendered_mode: str | None = None
    presentations: dict[tuple[str, str, str | None], TimetablePresentation] = {}
    adjacent_train_cache: dict[tuple[str, date, tuple[str, ...]], TrainDict] = {}
    upcoming_filter_states: dict[tuple[str, str | None], TrainFilterState] = {}
    upcoming_time: TimeSpec = (datetime.now().time().replace(second=0, microsecond=0), False)
    upcoming_live = True
    upcoming_view = UPCOMING_COMBINED
    syncing_time_input = False

    def current_clock_time() -> TimeSpec:
        """ Current local wall-clock time at timetable precision """
        return datetime.now().time().replace(second=0, microsecond=0), False

    with ui.row().classes("items-center justify-between timetable-tab-selection"):
        async def refresh_timetables() -> None:
            """ Refresh timetables in the background """
            nonlocal rendered_mode
            loading.set_visibility(True)
            try:
                station = data.station
                cur_date = data.cur_date
                active_lines = tuple(data.info_data.station_lines.get(station, set()))
                line_names = tuple(sorted(line.name for line in active_lines))
                key = (station, cur_date, line_names)
                display_mode = display_toggle.value.lower()
                is_upcoming = display_mode == "upcoming"
                previous_train_dict: TrainDict = {}
                next_train_dict: TrainDict = {}
                if is_upcoming:
                    adjacent_dates = (cur_date - timedelta(days=1), cur_date + timedelta(days=1))
                    missing_dates = [
                        adjacent_date for adjacent_date in adjacent_dates
                        if (station, adjacent_date, line_names) not in adjacent_train_cache
                    ]
                    if data.train_dict_key != key:
                        missing_dates.append(cur_date)
                    if missing_dates:
                        loaded_dicts = await run.io_bound(get_train_dicts, active_lines, missing_dates)
                        current_line_names = tuple(sorted(
                            line.name for line in data.info_data.station_lines.get(data.station, set())
                        ))
                        if (station, cur_date, line_names) != (data.station, data.cur_date, current_line_names):
                            return
                        for loaded_date, loaded_dict in loaded_dicts.items():
                            if loaded_date == cur_date:
                                data.train_dict = loaded_dict
                                data.train_dict_key = key
                            else:
                                adjacent_train_cache[(station, loaded_date, line_names)] = loaded_dict
                    previous_train_dict = adjacent_train_cache[(station, adjacent_dates[0], line_names)]
                    next_train_dict = adjacent_train_cache[(station, adjacent_dates[1], line_names)]
                elif data.train_dict_key != key:
                    train_dict = await run.io_bound(get_train_dict, active_lines, cur_date)
                    current_line_names = tuple(sorted(
                        line.name for line in data.info_data.station_lines.get(data.station, set())
                    ))
                    if key != (data.station, data.cur_date, current_line_names):
                        return
                    data.train_dict = train_dict
                    data.train_dict_key = key

                if not data.through_dict:
                    return

                skipped_switch.set_visibility(not is_upcoming and any(
                    data.station in train.arrival_time and data.station in train.skip_stations
                    for train_list in data.train_dict.values() for train in train_list
                ))
                upcoming_controls.set_visibility(is_upcoming)
                layout_controls.set_visibility(not is_upcoming)
                wrap_switch.set_visibility(display_mode != "list")
                stacked_switch.set_visibility(display_mode != "combined")

                new_rendered_mode = "upcoming" if is_upcoming else "timetable"
                if rendered_mode != new_rendered_mode:
                    timetables_container.clear()
                    rendered_mode = new_rendered_mode
                    with timetables_container:
                        if is_upcoming:
                            upcoming_board(
                                city, station_lines=data.info_data.station_lines, station=data.station,
                                selected_date=data.cur_date, current_time=upcoming_time, is_live=upcoming_live,
                                selected_view=upcoming_view, filter_states=upcoming_filter_states,
                                train_dict=data.train_dict, previous_train_dict=previous_train_dict,
                                next_train_dict=next_train_dict, through_dict=data.through_dict
                            )
                        else:
                            timetables(
                                city, station_lines=data.info_data.station_lines, station=data.station,
                                start_date=data.cur_date, train_dict=data.train_dict, through_dict=data.through_dict,
                                hour_display=display_mode, show_skipped=skipped_switch.value,
                                presentations=presentations, stacked=stacked_switch.value, wrap=wrap_switch.value
                            )
                elif is_upcoming:
                    await upcoming_board.refresh(
                        city, station_lines=data.info_data.station_lines, station=data.station,
                        selected_date=data.cur_date, current_time=upcoming_time, is_live=upcoming_live,
                        selected_view=upcoming_view, filter_states=upcoming_filter_states,
                        train_dict=data.train_dict, previous_train_dict=previous_train_dict,
                        next_train_dict=next_train_dict, through_dict=data.through_dict
                    )
                else:
                    await timetables.refresh(
                        city, station_lines=data.info_data.station_lines, station=data.station,
                        start_date=data.cur_date, train_dict=data.train_dict, through_dict=data.through_dict,
                        hour_display=display_mode, show_skipped=skipped_switch.value,
                        presentations=presentations, stacked=stacked_switch.value, wrap=wrap_switch.value
                    )
            finally:
                loading.set_visibility(False)

        async def load_through_dict() -> None:
            """ Load through-train dictionary in the background """
            lines_key = tuple(sorted(data.info_data.lines.keys()))
            if data.through_dict_key == lines_key and data.through_dict:
                on_any_change()
                return
            loading.set_visibility(True)
            through_dict = await run.io_bound(
                lambda: parse_through_train(
                    parse_all_trains(list(data.info_data.lines.values())),
                    city.through_specs
                )[1]
            )
            data.through_dict = through_dict
            data.through_dict_key = lines_key
            loading.set_visibility(False)
            on_any_change()

        def on_any_change() -> None:
            """ Update the train dict based on current data """
            background_tasks.create_lazy(refresh_timetables(), name="timetable_tab_refresh")

        def set_upcoming_to_now(*, refresh: bool = True) -> None:
            """ Return Upcoming to its automatically advancing wall-clock state """
            nonlocal upcoming_live, upcoming_time, syncing_time_input
            upcoming_live = True
            upcoming_time = current_clock_time()
            syncing_time_input = True
            time_input.set_value(get_time_str(*upcoming_time))
            syncing_time_input = False
            if refresh and display_toggle.value == "Upcoming":
                on_any_change()

        def on_station_change(station: str | None = None, new_date: date | None = None) -> None:
            """ Update the data based on selection states """
            if len(data.info_data.lines) == 0:
                select_station.set_options([])
                select_station.set_value(None)
                select_station.clear()
                return

            station_temp = station or select_station.value
            if station_temp is None:
                station_temp = get_default_station(set(city.station_lines.keys()))
            if station_temp != data.station or new_date is not None:
                upcoming_filter_states.clear()
            data.station = station_temp

            select_station.set_options(get_station_selector_options(city.station_lines))
            select_station.set_value(data.station)
            select_station.update()
            update_upcoming_view_selector()

            if new_date is not None:
                data.cur_date = new_date
                date_input.set_value(new_date.isoformat())
                date_input.update()

            on_any_change()

        def on_date_change(new_date: date) -> None:
            """ Update the current date and refresh the train list """
            data.cur_date = new_date
            upcoming_filter_states.clear()
            on_any_change()

        data.info_data.on_line_change.append(lambda: on_station_change(data.station, data.cur_date))

        ui.label("Viewing timetable for station ")
        select_station = ui.select(
            [], with_input=True
        ).props(add="options-html", remove="fill-input hide-selected").on_value_change(on_station_change)
        ui.label(" on date ")
        date_input = get_date_input(on_date_change, label=None)
        loading = ui.spinner(size="lg").classes("ml-2")
        loading.set_visibility(False)

    def on_display_change() -> None:
        """ Reset card filters when changing the top-level timetable presentation """
        upcoming_filter_states.clear()
        on_any_change()

    with ui.row().classes("items-center gap-4"):
        ui.label("Hour display mode: ")
        display_toggle = ui.toggle(
            ["Prefix", "Title", "List", "Combined", "Upcoming"], value="Prefix", on_change=on_display_change
        )
        with ui.row().classes("items-center gap-4") as layout_controls:
            wrap_switch = ui.switch("Wrap crowded hours", on_change=on_any_change)
            stacked_switch = ui.switch("Stack directions at full width", on_change=on_any_change)
        skipped_switch = ui.switch("Show skipping trains", on_change=on_any_change)

    def on_upcoming_time_change(new_time: TimeSpec) -> None:
        """ Freeze Upcoming at a manually selected time """
        nonlocal upcoming_live, upcoming_time
        if syncing_time_input:
            return
        upcoming_live = False
        upcoming_time = new_time[0], False
        on_any_change()

    def update_upcoming_view_selector(view_name: str | None = None) -> None:
        """ Refresh the station-specific Upcoming view while preserving valid selections """
        nonlocal upcoming_view
        available_lines = {
            line.name: line for line in data.info_data.station_lines.get(data.station, set())
        }
        modes = [UPCOMING_COMBINED, UPCOMING_PER_DIRECTION]
        if len(available_lines) > 1:
            modes.insert(1, UPCOMING_PER_LINE)
        valid_views = set(modes) | (set(available_lines) if len(available_lines) > 1 else set())
        requested_view = view_name or upcoming_view
        new_view = requested_view if requested_view in valid_views else UPCOMING_COMBINED
        if new_view != upcoming_view:
            upcoming_filter_states.clear()
        upcoming_view = new_view
        options = {
            mode: f'<div class="w-full" data-autocomplete="{mode}">{mode}</div>'
            for mode in modes
        }
        if len(available_lines) > 1:
            options.update(get_line_selector_options(available_lines))
        view_input.set_options(options)
        view_input.set_value(upcoming_view)
        with view_input.add_slot("selected"):
            if upcoming_view in modes:
                ui.label(upcoming_view)
            else:
                get_line_badge(available_lines[upcoming_view])
        view_input.update()

    def on_upcoming_view_change(view_name: str | None = None) -> None:
        """ Apply the selected Upcoming grouping without changing the selected time """
        update_upcoming_view_selector(view_name)
        if display_toggle.value == "Upcoming":
            on_any_change()

    with ui.row().classes(
        "w-full items-center justify-center gap-x-3 gap-y-1 timetable-tab-selection"
    ) as upcoming_controls:
        ui.label("Current time:")
        time_input = get_time_input(on_upcoming_time_change, label=None).classes("w-36")
        with ui.row().classes("items-center gap-2"):
            ui.label("View:")
            view_input = ui.select(
                {UPCOMING_COMBINED: UPCOMING_COMBINED}, value=UPCOMING_COMBINED
            ).props(
                "use-chips options-html options-dense"
            ).classes("min-w-40 max-w-64").on_value_change(
                lambda event: on_upcoming_view_change(event.value)
            )
        ui.button("Return to now", icon="schedule", on_click=set_upcoming_to_now).props(
            "outline no-caps color=primary"
        ).classes("bg-transparent")
    upcoming_controls.set_visibility(False)

    def update_live_board() -> None:
        """ Advance the live board when the wall-clock minute changes """
        nonlocal upcoming_time, syncing_time_input
        if not upcoming_live:
            return
        new_time = current_clock_time()
        if new_time == upcoming_time:
            return
        upcoming_time = new_time
        syncing_time_input = True
        time_input.set_value(get_time_str(*upcoming_time))
        syncing_time_input = False
        if display_toggle.value == "Upcoming":
            on_any_change()

    ui.timer(15, update_live_board)

    timetables_container = ui.column().classes("w-full")
    on_station_change(data.station, data.cur_date)
    background_tasks.create(load_through_dict(), name="timetable_through_dict")


def _boundary_notice(city: City, departure: UpcomingDeparture) -> None:
    """ Render a primarily textual first/last passenger notice """
    assert departure.primary_boundary is not None
    label = departure.primary_boundary
    for prefix in ("Last through to ", "First through to "):
        if not label.startswith(prefix):
            continue
        ui.label(prefix)
        for line_name in label.removeprefix(prefix).split(" / "):
            line = city.lines.get(line_name)
            if line is None:
                ui.label(line_name)
            else:
                get_line_badge(line, add_click=True)
        return

    if label in {"First train", "Last train"}:
        ui.label(f"{label} for")
        get_line_badge(
            departure.line, add_click=True, force_icon_dir=departure.direction
        )
        ui.label(departure.direction)
        return
    ui.label(label)


def _departure_id_context(
    departure: UpcomingDeparture, selected_date: date,
    train_dict: TrainDict, previous_train_dict: TrainDict, next_train_dict: TrainDict
) -> tuple[str, dict[str, Train]]:
    """ Find the existing detail-drawer ID context for a departure's service date """
    if departure.service_date < selected_date:
        source_dict = previous_train_dict
    elif departure.service_date > selected_date:
        source_dict = next_train_dict
    else:
        source_dict = train_dict
    train_id_dict = get_train_id(source_dict[(departure.line.name, departure.direction)])
    return find_train_id(train_id_dict, departure.train), train_id_dict


def _render_upcoming_departure(
    city: City, departure: UpcomingDeparture, reference_minute: int | None, selected_date: date,
    train_dict: TrainDict, previous_train_dict: TrainDict, next_train_dict: TrainDict,
    station_lines: dict[str, set[Line]], *, relative_label: str | None = None
) -> None:
    """ Render one responsive clickable PIDS departure row """
    train_id, train_id_dict = _departure_id_context(
        departure, selected_date, train_dict, previous_train_dict, next_train_dict
    )
    def open_train() -> None:
        """ Open the clicked train """
        refresh_train_drawer(
            departure.train, departure.service_date, train_id, train_id_dict, station_lines
        )

    with ui.element("div").classes("pids-departure-row").props(
        f'role="button" tabindex="0" aria-label="{get_time_str(departure.departure_time[0])} '
        f'{departure.line.name} to {departure.destination}"'
    ).on("click", open_train).on("keydown.enter", open_train):
        with ui.element("div").classes("pids-cell-time"):
            ui.label(get_time_str(departure.departure_time[0])).classes("pids-departure-time")
            if departure.departure_time[1]:
                ui.label("after midnight").classes("pids-secondary")

        with ui.element("div").classes("pids-cell-countdown"):
            if relative_label is None:
                assert reference_minute is not None
                relative = countdown_label(departure, reference_minute)
            else:
                relative = relative_label
            ui.label(relative).classes("font-semibold " + ("text-orange-8" if relative == "Departing Now" else ""))

        with ui.element("div").classes("pids-cell-destination"):
            with ui.element("div").classes("flex flex-wrap items-center gap-1"):
                destination_line = (
                    departure.physical_train.last_train().line
                    if isinstance(departure.physical_train, ThroughTrain)
                    else departure.line
                )
                get_station_badge(
                    departure.destination, destination_line,
                    show_badges=False, show_line_badges=False, add_line_click=False,
                    classes="pids-destination"
                )
                route_types = get_train_type(departure.physical_train)
                if departure.is_through:
                    route_types.append("Through")
                for route_type in dict.fromkeys(route_types):
                    get_badge(route_type, *ROUTE_TYPES[route_type])

            if departure.continuation_lines:
                with ui.element("div").classes("flex flex-wrap items-center gap-1 pids-secondary"):
                    ui.label("On ")
                    get_line_badge(departure.line, add_click=True)
                    ui.label(f" until {departure.train.last_station()}")

        with ui.element("div").classes("pids-cell-line"):
            with ui.element("div").classes("flex flex-wrap items-center gap-1"):
                get_line_badge(departure.line, add_click=True, force_icon_dir=departure.direction)
                ui.label(departure.direction).classes("font-medium")
            with ui.element("div").classes("pids-line-range"):
                get_line_direction_repr(departure.line, departure.direction)

        with ui.element("div").classes("pids-cell-route"):
            ui.label(train_id).classes("font-medium")
            ui.label(departure.physical_train.train_formal_name()).classes("pids-secondary")

        with ui.element("div").classes("pids-cell-notice"):
            if departure.primary_boundary is not None:
                with ui.element("div").classes("flex flex-wrap items-center gap-1"):
                    _boundary_notice(city, departure)


def _render_upcoming_board_table(
    city: City, *, station_lines: dict[str, set[Line]], station: str, selected_date: date,
    current_time: TimeSpec, line_name: str | None, direction: str | None,
    train_dict: TrainDict, previous_train_dict: TrainDict, next_train_dict: TrainDict,
    through_dict: dict[ThroughSpec, list[ThroughTrain]], filter_state: TrainFilterState | None = None,
    responsive: bool = False
) -> None:
    """ Render one flat Upcoming board, optionally filtered within an expansion card """
    departure_filter: Callable[[UpcomingDeparture], bool] | None = None
    if filter_state is not None and filter_state.is_dirty():
        departure_filter = lambda dep: filter_state.matches(get_filter_train(
            dep.train, station, is_through=dep.is_through
        ))
    board = build_upcoming_board(
        station, selected_date, current_time, train_dict, previous_train_dict, next_train_dict,
        through_dict, line_name=line_name, direction=direction, departure_filter=departure_filter
    )

    board_classes = "pids-board" + (" pids-board-responsive" if responsive else "")
    with ui.element("div").classes(board_classes):
        with ui.element("div").classes("pids-board-header"):
            for class_name, title in (
                ("pids-cell-time", "Departure"),
                ("pids-cell-countdown", "Leaves in"),
                ("pids-cell-line", "Line / direction"),
                ("pids-cell-destination", "Destination / service"),
                ("pids-cell-route", "Train"),
                ("pids-cell-notice", "Notices"),
            ):
                ui.label(title).classes(class_name)

        for departure in board.departures:
            _render_upcoming_departure(
                city, departure, board.reference_minute, selected_date,
                train_dict, previous_train_dict, next_train_dict, station_lines
            )

        if board.shows_end_of_service:
            with ui.column().classes("pids-board-footer w-full items-center gap-1 q-pa-md"):
                with ui.row().classes("items-center gap-2"):
                    filtered_service_ends_early = (
                        board.filter_active and board.active_unfiltered_count > len(board.departures)
                    )
                    if filtered_service_ends_early:
                        ui.icon("filter_alt_off", color="blue-grey-6")
                        message = (
                            "No more departures match the current filters"
                            if board.departures else "No departures match the current filters"
                        )
                    else:
                        ui.icon("bedtime", color="blue-grey-6")
                        message = "End of service" if board.departures else "Service has ended for this date"
                    ui.label(message).classes("font-semibold")

            if board.next_departures:
                next_date = board.next_departures[0].service_date.isoformat()
                prefix = "First matching services" if board.filter_active else "First services"
                ui.label(f"{prefix} on {next_date}").classes(
                    "pids-board-footer pids-service-divider"
                )
                for departure in board.next_departures:
                    _render_upcoming_departure(
                        city, departure, None, selected_date,
                        train_dict, previous_train_dict, next_train_dict, station_lines
                    )
            elif board.filter_active:
                with ui.row().classes("pids-board-footer w-full items-center justify-center gap-2 q-pa-md"):
                    ui.icon("event_busy", color="blue-grey-6")
                    ui.label("No departures match the filters on the next service day")


@ui.refreshable
def upcoming_board(
    city: City, *, station_lines: dict[str, set[Line]], station: str, selected_date: date,
    current_time: TimeSpec, is_live: bool, selected_view: str,
    filter_states: dict[tuple[str, str | None], TrainFilterState],
    train_dict: TrainDict, previous_train_dict: TrainDict, next_train_dict: TrainDict,
    through_dict: dict[ThroughSpec, list[ThroughTrain]]
) -> None:
    """ Render the passenger-facing Upcoming display and its selected grouping """
    if station not in station_lines:
        return
    lines = sorted(station_lines[station], key=lambda item: item.index)
    meta_board = build_upcoming_board(
        station, selected_date, current_time, train_dict, previous_train_dict, next_train_dict,
        through_dict
    )

    def filter_items(line: Line, direction: str | None) -> list[FilterTrain]:
        """ Build filter domains from the active and following service schedules """
        departures = get_upcoming_filter_departures(
            station, selected_date, current_time, train_dict, previous_train_dict, next_train_dict,
            through_dict, line_name=line.name, direction=direction
        )
        return [
            get_filter_train(departure.train, station, is_through=departure.is_through)
            for departure in departures
        ]

    def render_card(line: Line, direction: str | None, *, split_direction: bool) -> None:
        """ Render one independently filtered line or line-direction expansion """
        key = (line.name, direction)
        items = filter_items(line, direction)
        if key not in filter_states:
            filter_states[key] = TrainFilterState(items)
        else:
            filter_states[key].update_options(items)
        state = filter_states[key]

        @ui.refreshable
        def body() -> None:
            """ Render the current card's filtered Upcoming board """
            _render_upcoming_board_table(
                city, station_lines=station_lines, station=station, selected_date=selected_date,
                current_time=current_time, line_name=line.name, direction=direction,
                train_dict=train_dict, previous_train_dict=previous_train_dict,
                next_train_dict=next_train_dict, through_dict=through_dict,
                filter_state=state, responsive=split_direction
            )

        with ui.expansion(value=True).classes("w-[48%]" if split_direction else "w-full") as expansion:
            body()
        with expansion.add_slot("header"):
            with ui.row().classes("w-full items-center justify-between no-wrap gap-1"):
                if direction is None:
                    with ui.row().classes("inline-flex flex-wrap items-center leading-tight gap-x-2"):
                        get_line_badge(line, add_click=True)
                        get_line_direction_repr(line)
                else:
                    show_line_direction(line, direction)
                show_filter_menu(state, line, direction, body.refresh)

    with ui.column().classes("w-full gap-y-3"):
        with ui.row().classes("w-full items-end justify-between gap-2"):
            with ui.column().classes("gap-0"):
                ui.label("Upcoming Departures").classes("text-xl font-semibold")
                with ui.row().classes("items-center gap-1"):
                    ui.label(("As of " if is_live else "Viewing ") + get_time_str(current_time[0])).classes(
                        "pids-secondary"
                    )
                    if is_live:
                        ui.badge("Live", color="positive")
            if meta_board.service_date != selected_date:
                ui.badge(
                    f"Overnight service from {meta_board.service_date.isoformat()}", color="blue-grey-7"
                )

        if selected_view not in {UPCOMING_PER_LINE, UPCOMING_PER_DIRECTION}:
            _render_upcoming_board_table(
                city, station_lines=station_lines, station=station, selected_date=selected_date,
                current_time=current_time,
                line_name=None if selected_view == UPCOMING_COMBINED else selected_view,
                direction=None, train_dict=train_dict, previous_train_dict=previous_train_dict,
                next_train_dict=next_train_dict, through_dict=through_dict
            )
        elif selected_view == UPCOMING_PER_LINE:
            for index, line in enumerate(lines):
                if index:
                    ui.separator()
                render_card(line, None, split_direction=False)
        else:
            for index, line in enumerate(lines):
                if index:
                    ui.separator()
                with ui.row().classes("w-full items-start justify-between"):
                    for direction in sorted(
                        line.directions, key=lambda value: (0 if value == line.base_direction() else 1)
                    ):
                        render_card(line, direction, split_direction=True)


def get_train_list(
    line: Line, direction: str | None, station: str | None, train_dict: dict[tuple[str, str], list[Train]],
    *, show_skipped: bool = False, full_only: bool = False
) -> list[Train]:
    """ Get train list from train dict """
    if direction is None:
        result = [
            t for direction in line.directions.keys() for t in train_dict[(line.name, direction)]
            if station is None or (station in t.arrival_time and (show_skipped or station not in t.skip_stations))
        ]
    else:
        result = [
            t for t in train_dict[(line.name, direction)]
            if station is None or (station in t.arrival_time and (show_skipped or station not in t.skip_stations))
        ]
    if full_only:
        result = [t for t in result if t.is_full()]
    return result


def timetable_expansion(
    city: City, line: Line, direction: str | None, station: str, start_date: date,
    *, train_dict: TrainDict, through_dict: dict[ThroughSpec, list[ThroughTrain]],
    hour_display: StyleMode, presentation: TimetablePresentation,
    edit: Callable[[str | RouteKey, str | None], None], full_train_dict: TrainDict,
    wrap: bool = False, show_skipped: bool = False, filter_active: bool = False
) -> None:
    """ Render with card-owned formatting, independent of the filtered train set """
    train_list = get_train_list(line, direction, station, train_dict, show_skipped=show_skipped)
    if not train_list:
        with ui.row().classes("w-full items-center justify-center gap-2 q-pa-md text-blue-grey-7"):
            ui.icon("filter_alt_off" if filter_active else "event_busy")
            ui.label("No trains match the current filters" if filter_active else "No trains are available")
        return
    full_list = get_train_list(line, direction, None, full_train_dict, show_skipped=True)
    train_ids = get_train_id(full_list)
    hour_dict, _ = group_trains(station, train_list)
    render_traditional_table(
        city, line, station, start_date, hour_dict, presentation, train_ids, through_dict,
        mode=hour_display, wrap=wrap, edit=edit
    )
    show_format_legend(line, train_list, presentation, hour_display, edit)


def show_line_direction(line: Line, direction: str) -> None:
    """ Show title segment for direction of a line """
    with ui.row().classes("inline-flex flex-wrap items-center leading-tight gap-x-2"):
        get_line_badge(line, add_click=True)
        ui.label(direction)
        get_line_direction_repr(line, direction)


@ui.refreshable
def timetables(
    city: City, *, station_lines: dict[str, set[Line]], station: str, start_date: date,
    train_dict: dict[tuple[str, str], list[Train]], through_dict: dict[ThroughSpec, list[ThroughTrain]],
    hour_display: StyleMode = "prefix", show_skipped: bool = False,
    presentations: dict[tuple[str, str, str | None], TimetablePresentation] | None = None,
    stacked: bool = False, wrap: bool = False
) -> None:
    """ Display the timetables """
    if station not in station_lines:
        return
    lines = sorted(station_lines[station], key=lambda l: l.index)
    if presentations is None:
        presentations = {}
    cache = presentations

    def direction_presentation(line: Line, direction: str) -> TimetablePresentation:
        """ Get persistent formatting for one unfiltered direction """
        key = (station, line.name, direction)
        all_trains = get_train_list(line, direction, station, train_dict, show_skipped=True)
        if key not in cache:
            cache[key] = TimetablePresentation()
            cache[key].regenerate(all_trains)
        else:
            generated = TimetablePresentation()
            known = {
                route_key(r) for t in all_trains for r in t.routes
                if r != line.direction_base_route[t.direction]
            }
            if known - cache[key].routes.keys():
                generated.regenerate(all_trains)
                for new_key in generated.priority:
                    if new_key not in cache[key].routes:
                        cache[key].routes[new_key] = generated.routes[new_key]
                        cache[key].priority.append(new_key)
        return cache[key]

    def render_card(line: Line, direction: str | None) -> None:
        """ Render one existing timetable card with composed, card-local filtering """
        direction_states = {
            d: direction_presentation(line, d)
            for d in line.directions if direction is None or d == direction
        }
        if direction is None:
            combined_key = (station, line.name, None)
            if combined_key not in cache:
                cache[combined_key] = TimetablePresentation()
            presentation = cache[combined_key]
            presentation.direction_minutes = {d: state.minutes for d, state in direction_states.items()}
            presentation.routes = {k: v for state in direction_states.values() for k, v in state.routes.items()}
            presentation.priority = [k for k in presentation.priority if k in presentation.routes]
            presentation.priority.extend(
                k for state in direction_states.values() for k in state.priority
                if k not in presentation.priority
            )
        else:
            presentation = direction_states[direction]
        all_trains = get_train_list(line, direction, station, train_dict, show_skipped=True)
        route_defs = {route_key(r): r for t in all_trains for r in t.routes}
        train_list = get_train_list(line, direction, station, train_dict, show_skipped=show_skipped)
        filter_items = [
            get_filter_train(
                train, station, is_through=find_through_train(through_dict, train) is not None
            )
            for train in train_list
        ]
        items_by_train = {id(item.train): item for item in filter_items}
        state = TrainFilterState(filter_items)

        def filtered_train_dict() -> TrainDict:
            """ Apply the complete card state to a shallow copy of the source timetable """
            result = {key: values[:] for key, values in train_dict.items()}
            directions = line.directions if direction is None else [direction]
            for inner_direction in directions:
                result[(line.name, inner_direction)] = [
                    train for train in train_dict[(line.name, inner_direction)]
                    if id(train) not in items_by_train or state.matches(items_by_train[id(train)])
                ]
            return result

        inner = ui.refreshable(timetable_expansion)

        def refresh_inner() -> None:
            """ Refresh only this card body after a filter-state mutation """
            inner.refresh(train_dict=filtered_train_dict(), filter_active=state.is_dirty())

        def edit(target: str | RouteKey = "minutes", edit_direction: str | None = None) -> None:
            """ Open a draft editor for the selected card target """
            editor_direction = edit_direction or (target[0] if isinstance(target, tuple) else direction) or line.base_direction()
            source = direction_states[editor_direction]
            editable = TimetablePresentation(
                minutes=source.minutes, hours=presentation.hours, table=presentation.table,
                routes=source.routes, priority=source.priority
            )

            def applied() -> None:
                """ Synchronize direction styles and refresh the edited card """
                source.minutes = editable.minutes
                source.routes = editable.routes
                source.priority = editable.priority
                presentation.hours = editable.hours
                presentation.table = editable.table
                if direction is None:
                    presentation.routes = {k: v for state in direction_states.values() for k, v in state.routes.items()}
                    presentation.priority = [k for state in direction_states.values() for k in state.priority]
                    presentation.direction_minutes = {d: state.minutes for d, state in direction_states.items()}
                refresh_inner()
            open_style_editor(
                editable, [train for train in all_trains if train.direction == editor_direction], route_defs,
                lambda route: get_route_repr(line, route, show_name=False), applied,
                visible_trains=[
                    train for train in train_list
                    if train.direction == editor_direction and state.matches(items_by_train[id(train)])
                ], mode=hour_display, line=line, direction=editor_direction, initial=target
            )

        with ui.expansion(value=True).classes("w-full" if direction is None or stacked else "w-[48%]") as expansion:
            inner(
                city, line, direction, station, start_date, train_dict=train_dict, through_dict=through_dict,
                full_train_dict=train_dict, hour_display=hour_display, show_skipped=show_skipped,
                presentation=presentation, wrap=wrap, edit=edit
            )
        with expansion.add_slot("header"):
            with ui.row().classes("w-full items-center justify-between no-wrap gap-1"):
                if direction is None:
                    with ui.row().classes("inline-flex flex-wrap items-center leading-tight gap-x-2"):
                        get_line_badge(line, add_click=True)
                        get_line_direction_repr(line)
                else:
                    show_line_direction(line, direction)
                with ui.row().classes("items-center no-wrap gap-0"):
                    if direction is None:
                        with ui.button(icon="palette").props(
                            'flat round dense aria-label="Format timetable"'
                        ).tooltip("Format timetable").on("click.stop", js_handler="() => {}"):
                            with ui.menu():
                                for d in sorted(line.directions, key=lambda value: value != line.base_direction()):
                                    with ui.menu_item(on_click=lambda value=d: edit(edit_direction=value)):
                                        with ui.row().classes("items-center gap-2"):
                                            ui.label(d)
                                            get_line_direction_repr(line, d, add_click=False)
                    else:
                        ui.button(icon="palette").props(
                            'flat round dense aria-label="Format timetable"'
                        ).tooltip("Format timetable").on("click.stop", lambda: edit())
                    show_filter_menu(state, line, direction, refresh_inner)

    first = True
    with ui.column().classes("gap-y-4 w-full"):
        for line in lines:
            if first:
                first = False
            else:
                ui.separator()

            if hour_display == "combined":
                render_card(line, None)
                continue

            with ui.element("div").classes(
                "flex flex-col w-full gap-4" if stacked else "flex flex-wrap w-full items-start justify-between gap-y-4"
            ):
                for direction, _ in sorted(
                    line.directions.items(), key=lambda x: (0 if x[0] == line.base_direction() else 1)
                ):
                    render_card(line, direction)


def group_trains(
    station: str, train_list: list[Train]
) -> tuple[dict[tuple[int, bool], list[Train]], dict[TrainRoute, int]]:
    """ Group trains into (hour, next_day) -> train list, also collect the routes """
    hour_dict: dict[tuple[int, bool], list[Train]] = {}
    routes: dict[TrainRoute, int] = {}
    for train in sorted(train_list, key=lambda t: get_time_str(*t.departure_time[station])):
        depart_time, next_day = train.departure_time[station]
        key = (depart_time.hour, next_day)
        if key not in hour_dict:
            hour_dict[key] = []
        hour_dict[key].append(train)
        for route in train.routes:
            if route != train.line.direction_base_route[train.direction]:
                if route not in routes:
                    routes[route] = 0
                routes[route] += 1
    return hour_dict, routes


def get_route_repr(line: Line, route: TrainRoute, *, show_name: bool = True) -> None:
    """ Display a route path with optional name and station code badges """
    if show_name:
        with ui.label(route.name + ":"):
            if len(route.skip_stations) > 0:
                ui.tooltip("Skips " + suffix_s("station", len(route.skip_stations)))

    route_repr = direction_repr([s for s in route.stations if s not in route.skip_stations], route.loop)
    with ui.element("div").classes(
        "inline-flex flex-wrap items-center leading-tight gap-x-1"
    ):
        first = True
        for station in route_repr.split("->"):
            if first:
                first = False
            else:
                ui.icon("arrow_right_alt")
            get_station_badge(station.strip(), line, show_badges=False, show_line_badges=False, add_line_click=False)


def show_filter_menu(
    state: TrainFilterState, line: Line, direction: str | None, on_filter_change: Callable[[], object]
) -> None:
    """ Display composed filters and a card-local reset control """
    def apply_change() -> None:
        """ Refresh the card and synchronize the reset affordance """
        on_filter_change()
        reset_button.set_enabled(state.is_dirty())

    def update_selection(options: set, key: object, selected: bool) -> None:
        """ Mutate one checkbox-backed category """
        if selected:
            options.add(key)
        else:
            options.discard(key)
        apply_change()

    @ui.refreshable
    def filter_inner() -> None:
        """ Render the currently selected filter pane from the shared state model """
        menu_type = state.active_menu
        if menu_type == "route":
            directions = (
                sorted(line.directions, key=lambda value: (0 if value == line.base_direction() else 1))
                if direction is None else [direction]
            )
            rendered = False
            for inner_direction in directions:
                route_keys = [key for key in state.route_options if key[0] == inner_direction]
                if not route_keys:
                    continue
                rendered = True
                if direction is None:
                    show_line_direction(line, inner_direction)
                for key in sorted(
                    route_keys,
                    key=lambda value: line.route_sort_key(value[0], [state.route_defs[value]])
                ):
                    checkbox = ui.checkbox(
                        value=key in state.selected_routes,
                        on_change=lambda event, value=key: update_selection(
                            state.selected_routes, value, event.value
                        )
                    ).classes("w-full")
                    with checkbox.add_slot("default"):
                        get_route_repr(line, state.route_defs[key])
            if not rendered:
                ui.label("No route filters are available").classes("text-blue-grey-7 q-pa-sm")
        elif menu_type in {"start", "end"}:
            options = state.start_options if menu_type == "start" else state.end_options
            selected = state.selected_starts if menu_type == "start" else state.selected_ends
            if not options:
                ui.label("No station filters are available").classes("text-blue-grey-7 q-pa-sm")
            for station_name in sorted(options, key=lambda value: to_pinyin(value)[0]):
                checkbox = ui.checkbox(
                    value=station_name in selected,
                    on_change=lambda event, value=station_name: update_selection(
                        selected, value, event.value
                    )
                ).classes("w-full")
                with checkbox.add_slot("default"):
                    get_station_badge(
                        station_name, line,
                        show_badges=False, show_line_badges=False, add_line_click=False
                    )
        elif menu_type == "tag":
            if not state.tag_options:
                ui.label("No tag filters are available").classes("text-blue-grey-7 q-pa-sm")
            for tag in sorted(state.tag_options, key=lambda value: list(ROUTE_TYPES).index(value)):
                checkbox = ui.checkbox(
                    value=tag in state.selected_tags,
                    on_change=lambda event, value=tag: update_selection(
                        state.selected_tags, value, event.value
                    )
                ).classes("w-full")
                with checkbox.add_slot("default"):
                    get_badge(tag, *ROUTE_TYPES[tag])
        elif menu_type == "time":
            if not state.route_options:
                ui.label("No time filters are available").classes("text-blue-grey-7 q-pa-sm")
                return

            def update_range(name: str, start: TimeSpec, end: TimeSpec) -> None:
                """ Store one time range and recompute the composed predicate """
                state.ranges[name] = (to_minutes(*start), to_minutes(*end))
                apply_change()

            def update_duration(value: dict[str, int]) -> None:
                """ Store the duration range and recompute the composed predicate """
                state.ranges["duration"] = (value["min"], value["max"])
                apply_change()

            for name, label in (
                ("departure", "Departure Time"),
                ("start", "Start Time"),
                ("end", "End Time"),
            ):
                with ui.row().classes("w-full no-wrap"):
                    get_time_range(
                        min_time=from_minutes(state.bounds[name][0]),
                        max_time=from_minutes(state.bounds[name][1]),
                        value=(from_minutes(state.ranges[name][0]), from_minutes(state.ranges[name][1])),
                        label=label,
                        callback=partial(update_range, name)
                    )
            with ui.row().classes("w-full items-center no-wrap gap-3"):
                ui.label("Duration:").classes("w-28 flex-none text-right whitespace-nowrap")
                duration = ui.range(
                    min=state.bounds["duration"][0], max=state.bounds["duration"][1],
                    value={
                        "min": state.ranges["duration"][0],
                        "max": state.ranges["duration"][1],
                    },
                    on_change=lambda event: update_duration(event.value)
                ).props("label snap").classes("w-48 flex-none")
                duration.props(
                    f'left-label-value="{state.ranges["duration"][0]}" '
                    f'right-label-value="{state.ranges["duration"][1]}"'
                )
        else:
            assert False, menu_type

    def switch_menu(menu_name: str) -> None:
        """ Preserve the selected pane while rebuilding only its controls """
        state.active_menu = menu_name.lower()  # type: ignore[assignment]
        filter_inner.refresh()

    def reset_filters() -> None:
        """ Clear every composed filter while preserving the active pane """
        state.reset()
        filter_inner.refresh()
        apply_change()

    with ui.row().classes("items-center no-wrap gap-0"):
        with ui.button(icon="filter_alt").props("dense flat round size=md") as button:
            button.tooltip("Filter trains")
            with ui.menu() as menu:
                ui.toggle(
                    ["Route", "Start", "End", "Tag", "Time"],
                    value=state.active_menu.title(), on_change=lambda event: switch_menu(event.value)
                )
                with ui.column().classes("mt-4 mb-4"):
                    filter_inner()
        button.on("click.stop", lambda: menu.toggle())

        reset_button = ui.button(icon="filter_alt_off").props("dense flat round size=md")
        reset_button.tooltip("Reset filters")
        reset_button.set_enabled(state.is_dirty())
        reset_button.on("click.stop", reset_filters)


def show_format_legend(
    line: Line, trains: list[Train], presentation: TimetablePresentation,
    mode: StyleMode, edit: Callable[[str | RouteKey, str | None], None]
) -> None:
    """ Legend uses the exact same resolved tokens as the timetable and preview """
    def column(direction: str | None = None) -> None:
        """ Render one legend using only departures in its direction """
        visible = {
            route_key(route): route for train in trains for route in train.routes
            if direction is None or train.direction == direction
        }
        aligned = mode in {"prefix", "combined"}
        with ui.element("div").classes("tt-legend" + (" tt-legend-aligned" if aligned else "")).style(
            f"--tt-column-gap:{presentation.table.column_gap:g}px"
        ):
            if direction is not None:
                with ui.element("div").classes("tt-legend-heading"):
                    show_line_direction(line, direction)
            with ui.element("div").classes("tt-legend-entry"):
                example = HourRow().classes("tt-legend-hour-example") if aligned else \
                    ui.element("span").classes("tt-legend-sample tt-legend-example")
                with example.style(table_css(presentation.table)):
                    render_token(
                        format_time(mode, 5, is_hour=True, template=presentation.hours.text_format),
                        ResolvedStyle(presentation.hours.appearance, None, []),
                        is_hour=True, on_click=lambda: edit("hours", direction)
                    )
                    minute_parent = ui.element("div").classes("tt-departures") if aligned else example
                    with minute_parent:
                        resolved = presentation.resolve([], direction=direction)
                        render_token(
                            format_time(mode, 5, template=resolved.text_format), resolved,
                            on_click=lambda: edit("minutes", direction)
                        )
                ui.label("represents 05:00").classes("tt-legend-caption")
            for key in presentation.priority:
                if key not in visible:
                    continue
                with ui.element("div").classes("tt-legend-entry"):
                    resolved = presentation.resolve([key])
                    with ui.element("div").classes("tt-legend-route-entry"):
                        with ui.element("span").classes("tt-legend-sample tt-legend-route-sample").style(
                            table_css(presentation.table)
                        ):
                            render_token(
                                format_time(mode, 5, template=resolved.text_format), resolved,
                                on_click=partial(edit, key, direction)
                            )
                        with ui.element("div").classes("tt-legend-description"):
                            ui.label("=")
                            get_route_repr(line, visible[key])

    if mode == "combined":
        with ui.element("div").classes("tt-legend-columns"):
            for direction in sorted(line.directions, key=lambda d: d != line.base_direction()):
                column(direction)
    else:
        column()


def render_traditional_table(
    city: City, line: Line, station: str, start_date: date,
    hours: dict[tuple[int, bool], list[Train]], presentation: TimetablePresentation,
    train_ids: dict[str, Train], through_dict: dict[ThroughSpec, list[ThroughTrain]], *,
    mode: StyleMode, wrap: bool, edit: Callable[[str | RouteKey, str | None], None]
) -> None:
    """ Content-driven heights, logical-hour stripes and indivisible clickable tokens """
    def departure(train: Train) -> None:
        """ Render a departure token or a List mode train item """
        time, next_day = train.departure_time[station]
        resolved = presentation.resolve([route_key(r) for r in train.routes], direction=train.direction)
        text = format_time(mode, time.hour, time.minute, next_day, resolved.text_format)
        train_id = find_train_id(train_ids, train)

        def open_train() -> None:
            """ Open the train drawer for this departure """
            refresh_train_drawer(train, start_date, train_id, train_ids, city.station_lines)

        if mode != "list":
            render_token(text, resolved, on_click=open_train)
            return
        with ui.item(on_click=open_train).classes("w-full"):
            with ui.item_section().props("avatar"):
                # The item owns the single click handler, including annotation clicks.
                render_token(text, resolved)
            with ui.item_section():
                ui.item_label(train_id)
                with ui.item_label().props("caption").add_slot("default"):
                    *_, lines = get_train_repr(through_dict, train)
                with ui.row().classes("items-center gap-1"):
                    route_types = get_train_type(train)
                    if len(lines) > 1:
                        route_types.append("Through")
                    for route_type in route_types:
                        get_badge(route_type, *ROUTE_TYPES[route_type])
            with ui.item_section().props("side"):
                ui.icon("navigate_next")

    def hour_token(hour: int, next_day: bool) -> None:
        """ Render an editable hour label using the current presentation """
        render_token(
            format_time(mode, hour, next_day=next_day, template=presentation.hours.text_format, is_hour=True),
            ResolvedStyle(presentation.hours.appearance, presentation.hours.text_format, []),
            is_hour=True, title=mode in {"title", "list"}, on_click=lambda: edit("hours", None)
        )

    with ui.element("div").classes(
        "tt-table" + (" tt-wrap" if wrap and mode != "list" else "") +
        (" tt-list" if mode == "list" else "") + (" tt-combined-table" if mode == "combined" else "")
    ).style(table_css(presentation.table)):
        with ui.element("div").classes("tt-hours"):
            for index, ((hour, next_day), train_list) in enumerate(
                sorted(hours.items(), key=lambda item: (item[0][1], item[0][0]))
            ):
                color = (presentation.table.odd if index % 2 else presentation.table.even) \
                    if presentation.table.striped else "transparent"
                row = HourRow(combined=mode == "combined") if mode in {"prefix", "combined"} else \
                    ui.element("div").classes("tt-hour-block")
                with row.style(f"background:{css_color(color)}"):
                    if mode == "combined":
                        with ui.element("div").classes("tt-departures tt-before"):
                            for train in reversed([t for t in train_list if t.direction == line.base_direction()]):
                                departure(train)
                        hour_token(hour, next_day)
                        with ui.element("div").classes("tt-departures"):
                            for train in train_list:
                                if train.direction != line.base_direction():
                                    departure(train)
                    else:
                        hour_token(hour, next_day)
                        if mode == "list":
                            with ui.list().props("separator").classes("w-full"):
                                for train in train_list:
                                    departure(train)
                        else:
                            with ui.element("div").classes("tt-departures"):
                                for train in train_list:
                                    departure(train)
