#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" A class for a through train """

# Libraries
from collections.abc import Callable, Iterable
from functools import lru_cache
from typing import TypeVar

from src.city.line import Line
from src.city.through_spec import ThroughSpec
from src.common.common import format_duration, distance_str, speed_str, segment_speed, diff_time_tuple, TimeSpec, \
    get_time_str
from src.routing.train import Train, get_train_id, format_physical_summary

V = TypeVar("V")


class ThroughTrain:
    """ Represents a through train """

    def __init__(self, spec: ThroughSpec, trains: dict[str, Train]) -> None:
        """ Constructor """
        self.spec = spec
        self.stations = self.spec.stations()
        self.skip_stations = self.spec.skip_stations()
        self.without_timetable = {s for t in trains.values() for s in t.without_timetable}
        self.trains = trains  # line -> train
        self.carriage_type = self.first_train().line.carriage_type
        self.carriage_num = self.first_train().carriage_num
        assert all(self.carriage_num == train.carriage_num and
                   self.carriage_type == train.line.carriage_type for train in self.trains.values()), trains

    def __repr__(self) -> str:
        """ String representation """
        return "<" + " => ".join(self.trains[line.name].line_repr() for line, *_ in self.spec.spec) + ">"

    def train_capacity(self) -> int:
        """ Capacity for this line """
        return self.carriage_type.train_capacity(self.carriage_num)

    def train_code(self) -> str:
        """ Code name for this line """
        return self.carriage_type.train_code(self.carriage_num)

    def train_formal_name(self) -> str:
        """ Formal name for a train """
        return self.carriage_type.train_formal_name(self.carriage_num)

    def first_train(self) -> Train:
        """ Return first train """
        return self.trains[self.spec.spec[0][0].name]

    def last_train(self) -> Train:
        """ Return last train """
        return self.trains[self.spec.spec[-1][0].name]

    def prev_train(self, train: Train) -> Train | None:
        """ Find previous train """
        if train.line.name not in self.trains or train != self.trains[train.line.name]:
            return None
        line_names = [x[0].name for x in self.spec.spec]
        line_index = line_names.index(train.line.name)
        if line_index == 0:
            return None
        return self.trains[line_names[line_index - 1]]

    def get_cumulative_field(
        self, field: Callable[[Train], dict[str, V]], *, with_passing: bool = False
    ) -> list[tuple[str, str, V | None]]:
        """ Return the cumulative field values """
        field_values: list[tuple[str, str, V | None]] = []
        for i, (line, *_) in enumerate(self.spec.spec):
            train = self.trains[line.name]
            end_index = len(train.stations) - (0 if i == len(self.spec.spec) - 1 else 1)
            field_values.extend([
                (st, train.line.name, field(train).get(st))
                for st in train.stations[:end_index]
                if (with_passing or st not in train.skip_stations)
            ])
        return field_values

    def arrival_times(self, *, with_passing: bool = False) -> list[tuple[str, str, TimeSpec | None]]:
        """ Return the cumulative arrival times """
        return self.get_cumulative_field(lambda t: t.arrival_time, with_passing=with_passing)

    def departure_times(self, *, with_passing: bool = False) -> list[tuple[str, str, TimeSpec | None]]:
        """ Return the cumulative departure times """
        return self.get_cumulative_field(lambda t: t.departure_time, with_passing=with_passing)

    def all_stations(self) -> list[str]:
        """ Return all the stations in each trains """
        arrival_stations: list[str] = []
        first = True
        for line, *_ in self.spec.spec:
            train = self.trains[line.name]
            if first:
                first = False
                arrival_stations.extend(train.service_stations())
            else:
                assert arrival_stations[-1] == train.real_start, (arrival_stations, train)
                arrival_stations.extend(train.service_stations()[1:])
        return arrival_stations

    def two_station_dist(self, start_station: str, end_station: str) -> int:
        """ Distance between two stations """
        tally = 0
        start = False
        for i, (line, train) in enumerate(self.trains.items()):
            if start:
                if end_station in train.stations or i == len(self.trains) - 1:
                    return tally + train.two_station_dist(train.real_start, end_station)
                tally += train.distance()
            if start_station in train.stations and end_station in train.stations:
                return train.two_station_dist(start_station, end_station)
            elif start_station in train.stations:
                tally += train.two_station_dist(start_station, train.real_end)
                start = True
        assert False, (self, start_station, end_station)

    def two_station_interval(self, start_station: str, end_station: str, *, expand_all: bool = False) -> list[str]:
        """ Get all intermediate stations between two stations (left-closed, right-open) """
        tally: list[str] = []
        start = False
        for i, (line, train) in enumerate(self.trains.items()):
            if start:
                if end_station in train.stations or i == len(self.trains) - 1:
                    return tally + train.two_station_interval(train.real_start, end_station, expand_all=expand_all)
                tally += train.service_stations()
            if start_station in train.stations and end_station in train.stations:
                return train.two_station_interval(start_station, end_station, expand_all=expand_all)
            elif start_station in train.stations:
                tally += train.two_station_interval(start_station, train.real_end, expand_all=expand_all)
                start = True
        assert False, (self, start_station, end_station)


    def station_lines(self, *, prev_on_transfer: bool = True) -> dict[str, tuple[Line, str, Train]]:
        """ Return the station -> (line, direction, train) mapping """
        station_lines: dict[str, tuple[Line, str, Train]] = {}
        for line, direction, _, _ in self.spec.spec:
            train = self.trains[line.name]
            for station in train.stations:
                if station in station_lines and prev_on_transfer:
                    continue
                station_lines[station] = (line, direction, train)
        return station_lines

    def line_repr(self) -> str:
        """ One-line short representation """
        first_train = self.first_train()
        last_train = self.last_train()
        base = f"{first_train.real_start} {first_train.start_time_repr()} -> "
        if last_train.loop_next is not None:
            base += f"{last_train.loop_next.stations[0]} " + \
                f"{last_train.loop_next.arrival_time_repr(last_train.loop_next.stations[0])} (loop)"
        else:
            base += f"{last_train.real_end} {last_train.end_time_repr()}"
        return repr(self.spec)[1:-1] + " " + base

    def pretty_print(self, *, with_speed: bool = False, show_full_movement: bool = False) -> None:
        """ Print the entire timetable for this train """
        duration_repr = self.duration_repr(with_speed=with_speed)
        print(f"Total: {self.line_repr()} ({duration_repr})")
        if self.has_physical_extension():
            print(self.physical_summary())
        print()

        for index, (line, *_) in enumerate(self.spec.spec):
            if index > 0:
                print("\n(through to)\n")
            self.trains[line.name].pretty_print(
                with_speed=with_speed,
                show_origin_arrival=index > 0,
                show_terminus_departure=index < len(self.spec.spec) - 1,
                show_full_movement=show_full_movement
            )

    @lru_cache
    def duration(self) -> int:
        """ Total duration """
        return diff_time_tuple(self.last_train().end_time(), self.first_train().start_time())

    @lru_cache
    def distance(self) -> int:
        """ Total distance covered """
        return sum(train.distance() for train in self.trains.values())

    def has_physical_extension(self) -> bool:
        """ Determine whether any component extends beyond passenger service """
        return any(train.has_physical_extension() for train in self.trains.values())

    def physical_distance(self) -> int:
        """ Return the combined physical distance """
        return sum(train.physical_distance() for train in self.trains.values())

    def physical_intervals(self) -> int:
        """ Return the combined number of physical intervals """
        return sum(train.physical_intervals() for train in self.trains.values())

    def physical_times(self) -> tuple[TimeSpec | None, TimeSpec | None]:
        """ Return the outer physical endpoint times when available """
        return self.first_train().physical_times()[0], self.last_train().physical_times()[1]

    def physical_duration(self) -> int | None:
        """ Return the physical duration when both endpoint times are available """
        start, end = self.physical_times()
        return None if start is None or end is None else diff_time_tuple(end, start)

    def physical_summary(self) -> str:
        """ Format the combined physical movement summary """
        first, last = self.first_train(), self.last_train()
        end = last.loop_next.stations[0] if last.loop_next is not None else last.stations[-1]
        return format_physical_summary(
            first.line.station_full_name(first.stations[0]), last.line.station_full_name(end),
            self.physical_distance(), self.physical_times(),
        )

    @lru_cache
    def speed(self) -> float:
        """ Speed of the entire train """
        return segment_speed(self.distance(), self.duration())

    @lru_cache
    def is_full(self) -> bool:
        """ Determine if this train is a full-distance train """
        # The criteria here is that the first and last train runs to both ends; we don't care about the middle trains
        return self.first_train().real_start == self.first_train().line.direction_base_route[
            self.first_train().direction
        ].stations[0] and self.last_train().real_end == self.last_train().line.direction_base_route[
            self.last_train().direction
        ].stations[-1]

    @lru_cache
    def is_express(self) -> bool:
        """ Determine if this train is an express train """
        return any(t.is_express() for t in self.trains.values())

    def duration_repr(self, *, with_speed: bool = False) -> str:
        """ One-line short duration string """
        base = f"{format_duration(self.duration())}, {distance_str(self.distance())}"
        if with_speed:
            base += f", {speed_str(self.speed())}"
        return base

    def start_time(self) -> TimeSpec:
        """ Train start time """
        return self.first_train().start_time()

    def start_time_str(self) -> str:
        """ Train start time string """
        return self.first_train().start_time_str()

    def start_time_repr(self) -> str:
        """ Train start time representation """
        return self.first_train().start_time_repr()

    def end_time(self) -> TimeSpec:
        """ Train end time """
        return self.last_train().end_time()

    def end_time_str(self) -> str:
        """ Train end time string """
        return self.last_train().end_time_str()

    def end_time_repr(self) -> str:
        """ Train end time representation """
        return self.last_train().end_time_repr()


def parse_through_train(
    train_dict: dict[str, dict[str, dict[str, list[Train]]]], through_dict: Iterable[ThroughSpec]
) -> tuple[dict[str, dict[str, dict[str, list[Train]]]], dict[ThroughSpec, list[ThroughTrain]]]:
    """ Parse through train from parsed train_dict """
    train_dict = {
        line_name: {
            direction: {
                date_group_name: train_list[:] for date_group_name, train_list in inner2.items()
            } for direction, inner2 in inner1.items()
        } for line_name, inner1 in train_dict.items()
    }
    result: dict[ThroughSpec, list[ThroughTrain]] = {}
    for through_spec in through_dict:
        if any(
            line.name not in train_dict or direction not in train_dict[line.name] or
            date_group.name not in train_dict[line.name][direction]
            for line, direction, date_group, _ in through_spec.spec
        ):
            continue
        result[through_spec] = []
        last_line: Line | None = None
        for line, direction, date_group, route in through_spec.spec:
            candidate_list, other_list = [], []
            for train in train_dict[line.name][direction][date_group.name]:
                if route in train.routes:
                    candidate_list.append(train)
                else:
                    other_list.append(train)
            train_dict[line.name][direction][date_group.name] = other_list
            if len(result[through_spec]) == 0:
                result[through_spec] = [
                    ThroughTrain(through_spec, {line.name: candidate}) for candidate in candidate_list
                ]
                last_line = line
                continue

            time_dict: dict[str, Train] = {}
            for train in candidate_list:
                key = get_time_str(*train.arrival_time[train.real_start])
                assert key not in time_dict, (time_dict, train, candidate_list)
                time_dict[key] = train
            assert last_line is not None, last_line
            for through_train in result[through_spec]:
                through_train.trains[line.name] = time_dict[through_train.trains[last_line.name].end_time_str()]
                through_train.stations = through_train.all_stations()

            last_line = line
    return train_dict, result


def find_through_train(
    through_dict: dict[ThroughSpec, list[ThroughTrain]], train: Train
) -> tuple[ThroughSpec, ThroughTrain] | None:
    """ Find through train for a single train """
    for through_spec, through_trains in through_dict.items():
        if train.line.name not in [x[0].name for x in through_spec.spec]:
            continue
        for through_train in through_trains:
            if train in through_train.trains.values():
                return through_spec, through_train
    return None


def is_through_connection(first: Train, second: Train, station: str, specs: Iterable[ThroughSpec]) -> bool:
    """ Match adjacent records of the same through vehicle, including independently parsed trains. """
    if first.real_end != station or second.real_start != station or \
            first.end_time() != second.arrival_time.get(station):
        return False
    for spec in specs:
        for before, after in zip(spec.spec, spec.spec[1:]):
            if (first.line.name == before[0].name and first.direction == before[1] and
                    first.date_group == before[2].name and before[3] in first.routes and
                    second.line.name == after[0].name and second.direction == after[1] and
                    second.date_group == after[2].name and after[3] in second.routes):
                return True
    return False


def reorganize_and_parse_train(
    train_dict: dict[str, list[Train]], through_specs: Iterable[ThroughSpec]
) -> tuple[dict[str, list[Train]], dict[ThroughSpec, list[ThroughTrain]]]:
    """ Reorganize and parse into through trains """
    # Reorganize (date_group -> trains) into (line -> direction -> date_group -> trains)
    result: dict[str, dict[str, dict[str, set[Train]]]] = {}
    for date_group, train_list in train_dict.items():
        for train in train_list:
            if train.line.name not in result:
                result[train.line.name] = {}
            if train.direction not in result[train.line.name]:
                result[train.line.name][train.direction] = {}
            if date_group not in result[train.line.name][train.direction]:
                result[train.line.name][train.direction][date_group] = set()
            result[train.line.name][train.direction][date_group].add(train)
    train_dict_processed, through_dict = parse_through_train({
        line: {direction: {date_group: list(train_set) for date_group, train_set in date_dict.items()}
               for direction, date_dict in direction_dict.items()}
        for line, direction_dict in result.items()
    }, through_specs)

    # Reorganize back
    new_train_dict: dict[str, list[Train]] = {}
    for line_dict in train_dict_processed.values():
        for direction_dict in line_dict.values():
            for date_group, train_list in direction_dict.items():
                if date_group not in new_train_dict:
                    new_train_dict[date_group] = []
                new_train_dict[date_group] += train_list
    return new_train_dict, through_dict


def get_train_set(
    date_group_dict: dict[str, list[Train]], through_dict: dict[ThroughSpec, list[ThroughTrain]]
) -> list[tuple[str, Train | ThroughTrain]]:
    """ Get a single combined train set """
    all_trains: list[tuple[str, Train | ThroughTrain]] = []
    for date_group, train_list in date_group_dict.items():
        for single_train in train_list:
            all_trains.append((date_group, single_train))
    for through_trains in through_dict.values():
        for through_train in through_trains:
            all_trains.append((through_train.spec.spec[0][2].name, through_train))
    return all_trains


def get_train_id_through(
    train_list: list[Train | ThroughTrain], line: Line, direction: str | None = None
) -> dict[str, Train]:
    """ Get an ID for each train (possibly through), filtered by line and direction """
    filtered: list[Train] = []
    for train in train_list:
        if isinstance(train, ThroughTrain):
            if line.name not in train.trains:
                continue
            inner = train.trains[line.name]
        else:
            inner = train
        if inner.line.name != line.name:
            continue
        if direction is not None and inner.direction != direction:
            continue
        filtered.append(inner)
    return get_train_id(filtered)
