#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" A class for a train """

# Libraries
from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from functools import lru_cache
from typing import TypeVar

from src.city.line import Line
from src.city.train_route import TrainRoute, stations_dist, route_dist
from src.common.common import diff_time, get_time_repr, get_time_str, format_duration, \
    distance_str, chin_len, segment_speed, speed_str, add_min_tuple, suffix_s, TimeSpec, diff_time_tuple, pad_to, \
    to_pinyin
from src.timetable.timetable import Timetable, route_stations, route_skip_stations, route_without_timetable

_PARSE_LOCK = threading.RLock()
V = TypeVar("V")


def format_physical_summary(start: str, end: str, distance: int,
                            times: tuple[TimeSpec | None, TimeSpec | None]) -> str:
    """ Format physical endpoints and available movement metrics """
    start_time, end_time = times
    distance_repr = f"{distance / 1000:.2f}km"
    if start_time is None or end_time is None:
        return f"Full: {start} -> {end} ({distance_repr})"
    duration = diff_time_tuple(end_time, start_time)
    return (
        f"Full: {start} {get_time_repr(*start_time)} -> {end} {get_time_repr(*end_time)} "
        f"({format_duration(duration)}, {distance_repr}, {speed_str(segment_speed(distance, duration))})"
    )


class Train:
    """ Represents a train """

    def __init__(self, line: Line, routes: list[TrainRoute], date_group: str,
                 departure_time: dict[str, TimeSpec]) -> None:
        """ Constructor """
        self.line = line
        carriage_num_candidates = [x.carriage_num for x in routes if x.carriage_num != line.carriage_num]
        if len(carriage_num_candidates) == 0:
            self.carriage_num = line.carriage_num
        elif len(carriage_num_candidates) == 1:
            self.carriage_num = carriage_num_candidates[0]
        else:
            raise ValueError(f"Conflicting carriage numbers: {carriage_num_candidates} ({routes})")
        self.routes = routes
        self.direction = self.routes[0].direction
        self.date_group = date_group
        self.stations, _ = route_stations(self.routes)
        self.skip_stations = route_skip_stations(self.routes)
        self.without_timetable = route_without_timetable(self.routes)
        stops = [s for s in self.stations if s not in self.skip_stations]
        if len(stops) < 2:
            raise ValueError(f"Train routes must have at least two passenger stops: {routes}")
        self.real_start, self.real_end = stops[0], stops[-1]
        self.stopping_times: dict[str, int] = {}
        for route in routes:
            for station, stopping_time in route.stopping_times.items():
                if station in self.stopping_times and 0 < stopping_time != self.stopping_times[station]:
                    raise ValueError(
                        f"Conflicting stopping times at {station}: "
                        f"{self.stopping_times[station]} and {stopping_time} ({routes})"
                    )
                self.stopping_times[station] = stopping_time
        self.departure_time: dict[str, TimeSpec] = {}
        self.arrival_time: dict[str, TimeSpec] = {}
        for station, time_spec in departure_time.items():
            self.set_departure_time(station, time_spec)
        self.loop_prev: Train | None = None
        self.loop_next: Train | None = None
        
    def service_stations(self) -> list[str]:
        """ Get the stations where passengers can board or alight """
        return self.stations[self.stations.index(self.real_start):self.stations.index(self.real_end) + 1]
    
    def internal_skips(self) -> set[str]:
        """ Get internal skipping stations, not counting stations outside real start-end """
        return self.skip_stations.intersection(self.service_stations())

    def stopping_time(self, station: str) -> int:
        """ Return whole minutes spent at station """
        assert station in self.stations, (self, station)
        if station in self.skip_stations:
            return 0
        return self.stopping_times.get(station, 0)

    def set_departure_time(self, station: str, departure: TimeSpec) -> None:
        """ Set a station departure and derive its arrival """
        self.departure_time[station] = departure
        stopping_time = self.stopping_time(station)
        arrival = add_min_tuple(departure, -stopping_time)
        if diff_time_tuple(departure, arrival) != stopping_time:
            raise ValueError(
                f"Stopping time at {station} crosses before the representable service day: "
                f"{departure}, {stopping_time} minutes"
            )
        self.arrival_time[station] = arrival

    def last_station(self) -> str:
        """ Get last station in the timetable """
        if self.loop_next is not None:
            return self.loop_next.stations[0]
        return self.real_end

    def last_time(self) -> TimeSpec:
        """ Train last time """
        if self.loop_next is not None:
            return self.loop_next.arrival_time[self.loop_next.stations[0]]
        return self.arrival_time[self.real_end]

    def last_time_str(self) -> str:
        """ Train last time string """
        return get_time_str(*self.last_time())

    def last_time_repr(self) -> str:
        """ Train last time representation """
        return get_time_repr(*self.last_time())

    def __repr__(self) -> str:
        """ Get string representation """
        if self.loop_next is not None:
            return (
                f"<{self.direction_repr()} " +
                f"{self.line.station_full_name(self.real_start)} {self.start_time_repr()} -> " +
                f"{self.line.station_full_name(self.loop_next.stations[0])} " +
                f"{self.loop_next.arrival_time_repr(self.loop_next.stations[0])} (loop)>"
            )
        return f"<{self.direction_repr()} {self.line.station_full_name(self.real_start)} {self.start_time_repr()}" + \
            f" -> {self.line.station_full_name(self.real_end)} {self.end_time_repr()}>"

    def equal_tuple(self) -> tuple:
        """ Return an equal tuple """
        return (
            self.line.name, self.carriage_num, self.direction, tuple(self.stations),
            self.real_end, tuple(sorted(self.skip_stations, key=lambda t: to_pinyin(t)[0])),
            tuple(
                (self.arrival_time[s], self.departure_time[s])
                for s in self.stations if s in self.arrival_time
            )
        )

    def __eq__(self, other: object) -> bool:
        """ Determine equality """
        if not isinstance(other, Train):
            return False
        return self.equal_tuple() == other.equal_tuple()

    def __ne__(self, other: object) -> bool:
        """ Determine inequality """
        return not self.__eq__(other)

    def __hash__(self) -> int:
        """ Hash function """
        return self.equal_tuple().__hash__()

    def train_capacity(self) -> int:
        """ Capacity for this line """
        return self.line.carriage_type.train_capacity(self.carriage_num)

    def train_code(self) -> str:
        """ Code name for this line """
        return self.line.carriage_type.train_code(self.carriage_num)

    def train_formal_name(self) -> str:
        """ Formal name for a train """
        return self.line.carriage_type.train_formal_name(self.carriage_num)

    def start_time(self) -> TimeSpec:
        """ Train passenger departure time at the origin """
        return self.departure_time[self.real_start]

    def start_time_str(self) -> str:
        """ Train start time string """
        return get_time_str(*self.start_time())

    def start_time_repr(self) -> str:
        """ Train start time representation """
        return get_time_repr(*self.start_time())

    def end_time(self) -> TimeSpec:
        """ Train passenger arrival time at the destination """
        return self.arrival_time[self.real_end]

    def end_time_str(self) -> str:
        """ Train end time string """
        return get_time_str(*self.end_time())

    def end_time_repr(self) -> str:
        """ Train end time representation """
        return get_time_repr(*self.end_time())

    def stop_time_repr(self, station: str) -> str:
        """ Train departure time representation, retained for departure-oriented callers """
        assert station in self.stations and station in self.departure_time, station
        return get_time_repr(*self.departure_time[station])

    def stop_time_str(self, station: str) -> str:
        """ Train stop time string """
        assert station in self.stations and station in self.departure_time, station
        return get_time_str(*self.departure_time[station])

    def arrival_time_repr(self, station: str) -> str:
        """ Train arrival time representation at station """
        assert station in self.arrival_time, station
        return get_time_repr(*self.arrival_time[station])

    def departure_time_repr(self, station: str) -> str:
        """ Train departure time representation at station """
        assert station in self.departure_time, station
        return get_time_repr(*self.departure_time[station])

    def show_with(self, station: str, reverse: bool = False) -> str:
        """ String representation with stop time on station """
        base = f"{self.line.station_full_name(station)} {self.stop_time_repr(station)}"
        if reverse:
            if self.real_start != station:
                base += f" <- {self.line.station_full_name(self.real_start)} {self.start_time_repr()}"
            if self.loop_next is not None:
                base = f"{self.line.station_full_name(self.loop_next.stations[0])} " + \
                    f"{self.loop_next.arrival_time_repr(self.loop_next.stations[0])} <- " + base
            elif self.real_end != station:
                base = f"{self.line.station_full_name(self.real_end)} {self.end_time_repr()} <- " + base
            return base

        if self.real_start != station:
            base = f"{self.line.station_full_name(self.real_start)} {self.start_time_repr()} -> " + base
        if self.loop_next is not None:
            base += f" -> {self.line.station_full_name(self.loop_next.stations[0])} " + \
                self.loop_next.arrival_time_repr(self.loop_next.stations[0])
        elif self.real_end != station:
            base += f" -> {self.line.station_full_name(self.real_end)} {self.end_time_repr()}"
        return base

    def routes_str(self) -> str:
        """ Get string representation of all routes """
        return "+".join(sorted([r.name for r in self.routes], key=lambda n: to_pinyin(n)[0]))

    def direction_repr(self, reverse: bool = False) -> str:
        """ Get string representation for direction and routing """
        if reverse:
            return (f"[{self.train_code()}] " + self.routes_str() +
                    f" {self.direction} {self.line.full_name()}")
        return (f"{self.line.full_name()} {self.direction} " + self.routes_str() +
                f" [{self.train_code()}]")

    def station_repr(self, station: str, reverse: bool = False) -> str:
        """ Get full string representation for station """
        if reverse:
            return "(" + self.show_with(station, reverse) + ") " + self.direction_repr(reverse)
        return self.direction_repr(reverse) + " (" + self.show_with(station, reverse) + ")"

    def arrival_times(self, *, with_passing: bool = False) -> list[tuple[str, str, TimeSpec | None]]:
        """ Return the arrival times for uniformity with ThroughTrain """
        return [
            (st, self.line.name, self.arrival_time.get(st))
            for st in self.stations if (with_passing or st not in self.skip_stations)
        ]

    def departure_times(self, *, with_passing: bool = False) -> list[tuple[str, str, TimeSpec | None]]:
        """ Return station departures for uniformity with ThroughTrain """
        return [
            (st, self.line.name, self.departure_time.get(st))
            for st in self.stations if (with_passing or st not in self.skip_stations)
        ]

    def generic_virtual(
        self, field: Callable[[Train], dict[str, V]], start_station: str | None = None
    ) -> dict[str, V]:
        """ Display the virtual time dict start from start_station """
        if start_station is None:
            return field(self)
        assert start_station in field(self), (self, start_station)
        arrival_keys = list(field(self).keys())
        arrival_index = arrival_keys.index(start_station)
        cur_list = list(field(self).items())[arrival_index:]
        if self.loop_next is not None:
            next_list = list(field(self.loop_next).items())
            if start_station in field(self.loop_next):
                next_index = list(field(self.loop_next).keys()).index(start_station)
                next_list = next_list[:next_index]
            cur_list += next_list
        return dict(cur_list)

    def arrival_time_virtual(self, start_station: str | None = None) -> dict[str, TimeSpec]:
        """ Display the arrival_time dict start from start_station, considering loop """
        return self.generic_virtual(lambda x: x.arrival_time, start_station)

    def departure_time_virtual(self, start_station: str | None = None) -> dict[str, TimeSpec]:
        """ Display departures from start_station, considering a linked loop segment """
        return self.generic_virtual(lambda x: x.departure_time, start_station)

    def can_reach(self, start_station: str, end_station: str) -> bool:
        """ Determine whether this service stops at end_station after start_station """
        if start_station not in self.arrival_time or start_station in self.skip_stations:
            return False

        arrival_stations = list(self.arrival_time)
        start_index = arrival_stations.index(start_station)
        if end_station != start_station and end_station in self.arrival_time:
            end_index = arrival_stations.index(end_station)
            if end_index > start_index:
                return end_station not in self.skip_stations

        return (
            self.loop_next is not None and end_station in self.loop_next.arrival_time and
            end_station not in self.loop_next.skip_stations
        )

    def arrival_time_after(self, start_station: str, end_station: str) -> TimeSpec:
        """ Get the arrival time at end_station after departing from start_station """
        assert self.can_reach(start_station, end_station), (self, start_station, end_station)
        if end_station != start_station and end_station in self.arrival_time:
            arrival_stations = list(self.arrival_time)
            if arrival_stations.index(end_station) > arrival_stations.index(start_station):
                return self.arrival_time[end_station]
        assert self.loop_next is not None
        return self.loop_next.arrival_time[end_station]

    def arrival_time_two_station(
        self, start_station: str, end_station: str, *, inclusive: bool = False
    ) -> dict[str, TimeSpec]:
        """ Display arrival_time dict between two stations """
        assert self.can_reach(start_station, end_station), (self, start_station, end_station)
        virtual = self.arrival_time_virtual(start_station)
        if start_station == end_station:
            return virtual
        return dict(list(virtual.items())[:list(virtual.keys()).index(end_station) + (1 if inclusive else 0)])

    def two_station_dist(self, start_station: str, end_station: str) -> int:
        """ Distance between two stations """
        if end_station not in self.arrival_time:
            assert self.loop_next is not None, (self, start_station, end_station)
            return self.line.two_station_dist(
                self.direction, start_station, self.loop_next.stations[0]
            ) + (
                0 if end_station == self.loop_next.stations[0] else
                self.loop_next.two_station_dist(self.loop_next.stations[0], end_station)
            )
        return self.line.two_station_dist(self.direction, start_station, end_station)

    def two_station_duration_repr(self, start_station: str, end_station: str) -> str:
        """ One-line short duration string for two stations """
        virtual = self.arrival_time_virtual(start_station)
        arrival_keys = list(virtual.keys())
        start_time, start_day = self.departure_time[start_station]
        start_index = arrival_keys.index(start_station)
        if end_station == start_station:
            end_time, end_day = self.arrival_time_after(start_station, end_station)
            end_index = len(arrival_keys)
        else:
            end_time, end_day = self.arrival_time_after(start_station, end_station)
            end_index = arrival_keys.index(end_station)
        duration = diff_time(end_time, start_time, end_day, start_day)
        return suffix_s("station", end_index - start_index) + \
            f", {format_duration(duration)}, {distance_str(self.two_station_dist(start_station, end_station))}"

    def two_station_str(self, start_station: str, end_station: str) -> str:
        """ Get string representation for two stations """
        arrival_keys = self.arrival_time_virtual(start_station)
        if start_station == end_station:
            arrival_keys[end_station] = self.arrival_time_after(start_station, end_station)
        assert end_station in arrival_keys, (end_station, arrival_keys)
        return (f"{self.direction_repr()} {self.line.station_full_name(start_station)} " +
                f"{self.stop_time_repr(start_station)} -> {self.line.station_full_name(end_station)} " +
                f"{get_time_repr(*arrival_keys[end_station])}" +
                f" ({self.two_station_duration_repr(start_station, end_station)})")

    def two_station_interval(self, start_station: str, end_station: str, *, expand_all: bool = False) -> list[str]:
        """ Get all intermediate stations between two stations (left-closed, right-open) """
        if expand_all:
            stations = self.line.direction_stations(self.direction)
            assert start_station in stations and end_station in stations, (start_station, end_station, stations)
            index1 = stations.index(start_station)
            if self.line.loop:
                stations = stations[index1:] + stations[:index1]
                index1 = 0
            index2 = stations.index(end_station)
            if start_station == end_station and self.loop_next is not None:
                return stations
            assert index2 >= index1, (self, start_station, end_station)
            return stations[index1:index2]
        return list(self.arrival_time_two_station(start_station, end_station).keys())

    def line_repr(self) -> str:
        """ One-line short representation """
        return repr(self)[1:-1]

    @lru_cache
    def duration(self) -> int:
        """ Total duration """
        start_time, start_day = self.start_time()
        if self.loop_next is None:
            end_time, end_day = self.end_time()
        else:
            end_time, end_day = self.loop_next.arrival_time[self.loop_next.stations[0]]
        return diff_time(end_time, start_time, end_day, start_day)

    @lru_cache
    def distance(self, start_station: str | None = None) -> int:
        """ Total distance covered """
        assert start_station is None or start_station in self.stations, (self, start_station)
        if start_station is None:
            index = self.stations.index(self.real_start)
        else:
            index = self.stations.index(start_station)
        return route_dist(self.line.direction_stations(self.direction), self.line.direction_dists(self.direction),
                          self.stations[index:self.stations.index(self.real_end) + 1], self.loop_next is not None)

    @lru_cache
    def is_full(self) -> bool:
        """ Determine if this train is a full-distance train """
        if self.line.loop and self.loop_next is None:
            return False
        return self.service_stations() == self.line.direction_base_route[self.direction].stations

    @lru_cache
    def is_express(self) -> bool:
        """ Determine if this train is an express train """
        return len(self.internal_skips()) > 0

    @lru_cache
    def speed(self) -> float:
        """ Speed of the entire train """
        return segment_speed(self.distance(), self.duration())

    def duration_repr(self, *, with_speed: bool = False) -> str:
        """ One-line short duration string """
        base = f"{format_duration(self.duration())}, {distance_str(self.distance())}"
        if with_speed:
            base += f", {speed_str(self.speed())}"
        return base

    def has_physical_extension(self) -> bool:
        """ Determine whether the physical route extends beyond passenger service """
        return self.stations[0] != self.real_start or self.stations[-1] != self.real_end

    def physical_distance(self) -> int:
        """ Return the distance of the physical route """
        return route_dist(
            self.line.direction_stations(self.direction), self.line.direction_dists(self.direction),
            self.stations, self.loop_next is not None
        )

    def physical_intervals(self) -> int:
        """ Return the number of intervals on the physical route """
        return len(self.stations) - 1 + (1 if self.loop_next is not None else 0)

    def physical_times(self) -> tuple[TimeSpec | None, TimeSpec | None]:
        """ Return the physical endpoint times when available """
        return self.departure_time.get(self.stations[0]), (
            self.loop_next.arrival_time.get(self.loop_next.stations[0]) if self.loop_next is not None
            else self.arrival_time.get(self.stations[-1])
        )

    def physical_duration(self) -> int | None:
        """ Return the physical duration when both endpoint times are available """
        start, end = self.physical_times()
        return None if start is None or end is None else diff_time_tuple(end, start)

    def physical_summary(self) -> str:
        """ Format the physical movement summary """
        end = self.loop_next.stations[0] if self.loop_next is not None else self.stations[-1]
        return format_physical_summary(
            self.line.station_full_name(self.stations[0]), self.line.station_full_name(end),
            self.physical_distance(), self.physical_times(),
        )

    def pretty_print(
        self, *, with_speed: bool = False, show_origin_arrival: bool = False, show_terminus_departure: bool = False,
        show_full_movement: bool = False
    ) -> None:
        """ Print the entire timetable for this train """
        duration_repr = self.duration_repr(with_speed=with_speed)
        print(f"{self.line_repr()} ({duration_repr})")
        if self.has_physical_extension():
            print(self.physical_summary())
        print()
        start_time, start_day = self.start_time()
        stations = self.line.direction_stations(self.direction)
        station_dists = self.line.direction_dists(self.direction)
        display_stations = self.stations if show_full_movement else self.service_stations()

        # Pre-run
        reprs: list[str] = []
        have_next = False
        for station in display_stations:
            if station not in self.arrival_time:
                assert station in self.without_timetable, station
                reprs.append(f"{self.line.station_full_name(station)} --:--")
                continue
            arrival_repr = get_time_repr(*self.arrival_time[station])
            departure_repr = get_time_repr(*self.departure_time[station])
            if station == self.real_start and self.loop_prev is None and not show_origin_arrival:
                time_repr = departure_repr
            elif station == self.real_end and self.loop_next is None and not show_terminus_departure:
                time_repr = arrival_repr
            else:
                time_repr = arrival_repr if arrival_repr == departure_repr else f"{arrival_repr}–{departure_repr}"
            reprs.append(f"{self.line.station_full_name(station)} {time_repr}")
            if self.arrival_time[station][1]:
                have_next = True
        if self.loop_next is not None:
            reprs.append(
                f"{stations[0]} {get_time_repr(*self.loop_next.arrival_time[stations[0]])}")
            if self.loop_next.arrival_time[stations[0]][1]:
                have_next = True
        if have_next:
            for i, station_repr in enumerate(reprs):
                if not station_repr.endswith(" (+1)"):
                    reprs[i] += "     "

        # Previous
        if self.loop_prev is not None:
            print(f"Previous: {repr(self.loop_prev)[1:-1]}")

        # Real loop
        last_station: str | None = None
        max_length = max(map(chin_len, reprs))
        current_dist = 0
        for i, station_repr in enumerate(reprs):
            if self.loop_next is None or i < len(reprs) - 1:
                station = display_stations[i]
                if station in self.arrival_time:
                    arrival_time, next_day = self.arrival_time[station]
                else:
                    # This shouldn't be necessary
                    assert station in self.without_timetable, station
                    arrival_time, next_day = self.start_time()
            else:
                station = stations[0]
                arrival_time, next_day = self.loop_next.arrival_time[station]

            if station not in self.skip_stations and last_station is not None:
                last_time, last_next_day = self.departure_time[last_station]
                duration = diff_time(arrival_time, last_time, next_day, last_next_day)
                dist = stations_dist(stations, station_dists, last_station, station)
                print(f"({format_duration(duration, consider_zero=True)}, {distance_str(dist)}", end="")
                if with_speed:
                    print(f", {speed_str(segment_speed(dist, duration))}", end="")
                print(")")
                current_dist += dist

            print(pad_to(station_repr, max_length), end=" ")
            if station in self.skip_stations:
                print("(passing)")
                continue

            if station != self.real_start:
                start_duration = diff_time(arrival_time, start_time, next_day, start_day)
                print(f"(+{format_duration(start_duration)}, " +
                      f"+{distance_str(current_dist)})")
            else:
                print()
            last_station = station

        # Next
        if self.loop_next is not None:
            print(f"Next: {repr(self.loop_next)[1:-1]}")


def assign_loop_next(
    trains: dict[int, list[Train]], routes_dict: list[list[TrainRoute]],
    stations: list[str], loop_last_segment: int,
    base_route: TrainRoute, loop_start_route: TrainRoute | None = None
) -> dict[int, list[Train]]:
    """ Assign loop_next field for a loop line """
    trains_all = [t for tl in trains.values() for t in tl
                  if t.real_start == stations[0] and stations[0] in t.departure_time]
    trains_sorted = sorted(trains_all, key=lambda x: get_time_str(*x.arrival_time[stations[0]]))
    candidate_list: list[Train] = []
    for route_id, train_list in trains.items():
        route_list = routes_dict[route_id]
        loop = all(route.loop for route in route_list)
        if not loop:
            continue
        candidate_list += [train for train in train_list if train.real_end == stations[-1]]
    for train in sorted(candidate_list, key=lambda x: get_time_str(*x.departure_time[stations[-1]])):
        last_time_day = train.departure_time[stations[-1]]
        first_time, first_day = add_min_tuple(last_time_day, loop_last_segment)

        # Assign to nearest existing trains
        found_train: Train | None = None
        for i, train2 in enumerate(trains_sorted):
            train2_arrive, train2_day = train2.arrival_time[stations[0]]
            if diff_time(train2_arrive, first_time, train2_day, first_day) >= 0:
                found_train = train2
                trains_sorted = trains_sorted[:i] + trains_sorted[i + 1:]
                break
        assert found_train is not None, (train, trains_sorted)
        train.loop_next = found_train
        found_train.loop_prev = train

    # Assign first trains to start route
    for train in trains_all:
        if train.loop_prev is None:
            assert loop_start_route is not None, train
            routes = [route for route in train.routes if route != base_route]
            if loop_start_route not in routes:
                routes.append(loop_start_route)
            train.routes = routes
    return trains


def filter_route(
    timetable: Timetable,
    routes_dict: list[list[TrainRoute]] | None = None
) -> tuple[list[list[TrainRoute]], dict[int, list[Timetable.Train]]]:
    """ Calculate route_id -> routes mapping from a timetable"""
    if routes_dict is None:
        routes_dict = []
    processed_dict: dict[int, list[Timetable.Train]] = {}
    for train in timetable.trains.values():
        routes = sorted(train.route_iter(), key=lambda r: r.name)
        if routes not in routes_dict:
            routes_dict.append(routes)
        route_id = routes_dict.index(routes)
        if route_id not in processed_dict:
            processed_dict[route_id] = []
        processed_dict[route_id].append(train)
    return routes_dict, processed_dict


def parse_trains_stations(
    line: Line, direction: str, date_group: str, train_dict: dict[str, Timetable], stations: list[str]
) -> list[Train]:
    """ Parse the trains from several stations' timetables """
    # organize into station -> route -> list of trains
    # also collects all the routes
    routes_dict: list[list[TrainRoute]] = []
    processed_dict: dict[str, dict[int, list[Timetable.Train]]] = {
        station: {} for station in train_dict.keys()
    }
    for station, timetable in train_dict.items():
        routes_dict, processed_dict[station] = filter_route(timetable, routes_dict)

    # Construct trains
    trains: dict[int, list[Train]] = {}
    for station in stations:
        assert station in processed_dict, (station, processed_dict)
        for route_id, timetable_trains_temp in processed_dict[station].items():
            timetable_trains = sorted(timetable_trains_temp, key=lambda x: x.sort_key_str())
            if route_id not in trains:
                # Calculate initial trains
                trains[route_id] = [Train(
                    line, routes_dict[route_id], date_group,
                    {station: (timetable_train.leaving_time, timetable_train.next_day)}
                ) for timetable_train in timetable_trains]
            else:
                # Add to existing trains
                assert len(trains[route_id]) == len(timetable_trains), \
                    (station, routes_dict[route_id], len(trains[route_id]), len(timetable_trains))
                for i in range(len(trains[route_id])):
                    trains[route_id][i].set_departure_time(station, (
                        timetable_trains[i].leaving_time,
                        timetable_trains[i].next_day
                    ))
    if line.loop:
        trains = assign_loop_next(trains, routes_dict, stations, line.loop_last_segment,
                                  line.direction_base_route[direction], line.loop_start_route.get(direction))

    for train_list in trains.values():
        for train in train_list:
            expected = set(train.stations) - train.without_timetable
            actual = set(train.departure_time)
            if actual != expected:
                raise ValueError(f"Timetable coverage mismatch for {train.routes}: missing {expected - actual}, unexpected {actual - expected}")
            timed_stations = [station for station in train.stations if station in train.departure_time]
            for previous, current in zip(timed_stations[:-1], timed_stations[1:]):
                if diff_time_tuple(train.arrival_time[current], train.departure_time[previous]) < 0:
                    raise ValueError(
                        f"Arrival at {current} precedes departure from {previous}: {train}"
                    )

    # Collect all route types
    return [train for train_list in trains.values() for train in train_list]


def parse_trains(
    line: Line,
    only_direction: set[str] | None = None
) -> dict[str, dict[str, list[Train]]]:
    """ Parse the trains from a timetable """
    with _PARSE_LOCK:
        # reverse such that station is the innermost layer
        temp_dict: dict[str, dict[str, dict[str, Timetable]]] = {}
        timetable_dict = line.timetables()
        for station, station_dict in timetable_dict.items():
            for direction, direction_dict in station_dict.items():
                if only_direction is not None and direction not in only_direction:
                    continue
                if direction not in temp_dict:
                    temp_dict[direction] = {}
                for date_group, timetable in direction_dict.items():
                    if date_group not in temp_dict[direction]:
                        temp_dict[direction][date_group] = {}
                    temp_dict[direction][date_group][station] = timetable

        # relay to inner function
        result_dict: dict[str, dict[str, list[Train]]] = {}
        for direction, direction_dict2 in temp_dict.items():
            if only_direction is not None and direction not in only_direction:
                continue
            if direction not in result_dict:
                result_dict[direction] = {}
            for date_group, station_dict2 in direction_dict2.items():
                result_dict[direction][date_group] = parse_trains_stations(
                    line, direction, date_group, station_dict2, line.direction_base_route[direction].stations
                )
        return result_dict


def parse_all_trains(
    lines: Iterable[Line], *,
    include_lines: set[str] | str | None = None, exclude_lines: set[str] | str | None = None
) -> dict[str, dict[str, dict[str, list[Train]]]]:
    """ Parse all trains from timetables """
    with _PARSE_LOCK:
        result: dict[str, dict[str, dict[str, list[Train]]]] = {}
        index_dict: dict[str, int] = {}
        if isinstance(include_lines, str):
            include_lines = {x.strip() for x in include_lines.split(",")}
        if isinstance(exclude_lines, str):
            exclude_lines = {x.strip() for x in exclude_lines.split(",")}
        for line in lines:
            if include_lines is not None and line.name not in include_lines:
                continue
            if exclude_lines is not None and line.name in exclude_lines:
                continue
            result[line.name] = parse_trains(line)
            index_dict[line.name] = line.index
        return dict(sorted(result.items(), key=lambda x: index_dict[x[0]]))


def get_train_id(train_list: list[Train]) -> dict[str, Train]:
    """ Get an ID for each train """
    train_dict: dict[str, Train] = {}
    route_dict: dict[str, int] = {}
    for train in sorted(
        train_list, key=lambda t: sorted(
            [r.name for r in t.routes], key=lambda n: to_pinyin(n)[0]
        ) + [t.start_time_str()]
    ):
        route_id = train.routes_str()
        if route_id not in route_dict:
            route_dict[route_id] = 0
        route_dict[route_id] += 1
        train_id = f"{route_id}#{route_dict[route_id]}"
        train_dict[train_id] = train
    return train_dict
