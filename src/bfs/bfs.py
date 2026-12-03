#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Implement BFS search on a station/train tuple to find the minimal-time way of reaching stations """

# Libraries
from __future__ import annotations

from bisect import bisect_left
from copy import copy
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from functools import partial
from typing import Any

from src.bfs.common import VTSpec, Path
from src.bfs.same_line import SameLineContext, find_unnecessary_change, transfer_options
from src.bfs.score import ScoreCalculator
from src.city.line import Line, station_full_name
from src.city.through_spec import ThroughSpec
from src.city.train_route import TrainRoute
from src.city.transfer import Transfer, TransferData, format_transfer_data, get_station_transfer_time, \
    transfer_boarding_minutes, terminal_transfer_data
from src.common.common import diff_time, format_duration, get_time_str, add_min, suffix_s, distance_str, \
    get_time_repr, from_minutes, to_minutes, TimeSpec
from src.fare.fare import Fare
from src.routing.through_train import ThroughTrain, find_through_train
from src.routing.train import Train

RoutePattern = tuple[frozenset[TrainRoute], frozenset[TrainRoute] | None]
NextTrainIndex = dict[
    tuple[str, str, str],
    dict[tuple[str, str, RoutePattern], tuple[list[str], list[Train]]]
]


@dataclass(frozen=True, slots=True)
class ScoreDetails:
    """ Score and transfer details recorded by a weighted timetable search. """

    transfer_overrides: dict[int, tuple[TransferData, bool]]
    generalized_score: float
    actual_changes: int
    waiting: float
    walking: float
    fastest_duration: int | None = None
    minimum_margin: float = float('inf')


@dataclass(slots=True)
class SearchNetwork:
    """ Additional connections used to simplify a reconstructed search path """

    virtual_transfers: dict[tuple[str, str], Transfer]
    through: dict[ThroughSpec, list[ThroughTrain]]
    calculator: ScoreCalculator | None = field(default=None, compare=False, repr=False)


class BFSResult:
    """ Contains the result of searching for each station """

    def __init__(
        self, station: str, start_date: date,
        initial: TimeSpec, arrival: TimeSpec,
        prev_station: str | None = None, prev_train: Train | VTSpec | None = None,
        *, force_next_day: bool = False, allow_transfer_shortcuts: bool = True,
        search_options: BFSOptions | None = None,
        transfer_dict: dict[str, Transfer] | None = None,
        search_network: SearchNetwork | None = None,
        score_details: ScoreDetails | None = None
    ) -> None:
        """ Constructor """
        self.station = station
        self.start_date = start_date
        self.initial_time, self.initial_day = initial
        self.arrival_time, self.arrival_day = arrival
        self.prev_station, self.prev_train = prev_station, prev_train
        self.force_next_day = force_next_day
        self.allow_transfer_shortcuts = allow_transfer_shortcuts
        self.search_options, self.transfer_dict = search_options, transfer_dict
        self.search_network = search_network
        self.resolved_path: Path | None = None
        self.transfer_overrides = None if score_details is None else score_details.transfer_overrides
        self.generalized_score = None if score_details is None else score_details.generalized_score
        self.actual_changes = None if score_details is None else score_details.actual_changes
        self.scored_waiting = None if score_details is None else score_details.waiting
        self.scored_walking = None if score_details is None else score_details.walking
        self.fastest_duration = None if score_details is None else score_details.fastest_duration
        self.minimum_margin = None if score_details is None else score_details.minimum_margin
        self.pending_walking = 0.0
        self.previous_key_override: tuple[str, str, str] | None = None
        self.through_only = False

    def initial_time_str(self) -> str:
        """ Get string representation of initial time """
        return get_time_str(self.initial_time, self.initial_day)

    def initial_time_repr(self) -> str:
        """ Get string representation of initial time """
        return get_time_repr(self.initial_time, self.initial_day)

    def arrival_time_str(self) -> str:
        """ Get string representation of arrival time """
        return get_time_str(self.arrival_time, self.arrival_day or self.force_next_day)

    def arrival_time_repr(self) -> str:
        """ Get string representation of arrival time """
        return get_time_repr(self.arrival_time, self.arrival_day or self.force_next_day)

    def prev_key(self) -> tuple[str, str, str]:
        """ Generate key for result_dict """
        if self.previous_key_override is not None:
            return self.previous_key_override
        assert self.prev_station is not None and self.prev_train is not None, (self.station, self.prev_station)
        if isinstance(self.prev_train, Train):
            return self.prev_station, self.prev_train.line.name, self.prev_train.direction
        return self.prev_station, self.prev_train[2][0], self.prev_train[2][1]

    def shortest_path(self, results: dict[tuple[str, str, str], BFSResult], *, normalize: bool = True) -> Path:
        """ Reconstruct the path, optionally removing avoidable train changes. """
        if self.resolved_path is not None:
            return list(self.resolved_path)
        prev_station = self.prev_station
        prev_train = self.prev_train
        path: Path = []
        key = self.prev_key()
        while key in results:
            assert prev_station is not None and prev_train is not None, self
            if not isinstance(prev_train, Train) and len(path) > 0 and isinstance(path[0][1], Train):
                # Try to fix virtual transfer
                if prev_train[2][2] != path[0][1].line.name:
                    # FIXME: this may make the path invalid if fixing to a longer wait
                    prev_train = (prev_train[0], prev_train[1], (
                        prev_train[2][0], prev_train[2][1], path[0][1].line.name, path[0][1].direction
                    ), prev_train[3], prev_train[4])
            if len(path) == 0:
                path = [(prev_station, prev_train)]
            else:
                next_station = self.station if len(path) == 1 else path[1][0]
                path = combine_trains([(prev_station, prev_train)], [path[0]], next_station) + path[1:]
            prev_train = results[key].prev_train
            prev_station = results[key].prev_station
            if prev_station is None:
                break
            key = results[key].prev_key()
        assert prev_station is not None and prev_train is not None, self
        if len(path) == 0:
            path = [(prev_station, prev_train)]
        else:
            next_station = self.station if len(path) == 1 else path[1][0]
            path = combine_trains([(prev_station, prev_train)], [path[0]], next_station) + path[1:]
        if normalize and self.search_options is not None and self.transfer_dict is not None:
            path = remove_unnecessary_train_changes(
                path, self.station, self.transfer_dict, self.search_options,
                network=self.search_network
            )
            return self.set_resolved_path(path)
        return path

    def set_resolved_path(self, path: Path) -> Path:
        """ Store a final path and synchronize its arrival with its last segment """
        self.pending_walking = 0
        path = list(path)
        if self.search_options is not None and self.search_network is not None:
            index = 0
            while index < len(path):
                if isinstance(path[index][1], Train):
                    index += 1
                    continue
                if index == 0:
                    ready = to_minutes(*self.search_options.start_time)
                else:
                    start_station, train = path[index - 1]
                    assert isinstance(train, Train)
                    ready = to_minutes(*train.arrival_time_after(start_station, path[index][0]))
                while index < len(path) and not isinstance(path[index][1], Train):
                    station, walk = path[index]
                    assert not isinstance(walk, Train)
                    transfer = self.search_network.virtual_transfers.get((walk[0], walk[1]))
                    if transfer is None:
                        break
                    choices = transfer_options(
                        transfer, walk[2], ready, day=self.search_options.start_date,
                        deadline=47 * 60 + 59,
                        allow_transfer_shortcuts=self.search_options.allow_transfer_shortcuts,
                        exclude_edge=self.search_options.exclude_edge
                    )
                    if not choices:
                        break
                    walk_start, duration, data, special = min(choices, key=lambda choice: choice[0] + choice[1])
                    boarding_follows = index + 1 < len(path) and isinstance(path[index + 1][1], Train)
                    ready = walk_start + duration - int(self.search_options.exclude_edge and not boarding_follows)
                    if index == len(path) - 1:
                        data = terminal_transfer_data(data)
                    path[index] = (station, (walk[0], walk[1], walk[2], data, special))
                    index += 1
                else:
                    if index == len(path):
                        self.arrival_time, self.arrival_day = from_minutes(ready)
                    continue
                # Keep the existing metadata if a virtual connection cannot be resolved.
                break
        last_station, last = path[-1]
        if isinstance(last, Train):
            self.arrival_time, self.arrival_day = last.arrival_time_after(last_station, self.station)
        self.resolved_path = path
        return list(path)

    def total_duration(self) -> int:
        """ Get total duration """
        result = diff_time(
            self.arrival_time, self.initial_time,
            self.arrival_day or self.force_next_day, self.initial_day
        )
        assert result >= 0, (self.initial_time, self.initial_day,
                             self.arrival_time, self.arrival_day, self.force_next_day)
        return result

    def total_distance(self, path: Path) -> int:
        """ Get total distance """
        return path_distance(path, self.station)

    def time_str(self) -> str:
        """ Return string representation of start/end time """
        return f"{self.initial_time_repr()} -> {self.arrival_time_repr()}"

    def total_duration_str(
        self, path: Path, transfer_dict: dict[str, Transfer], indent: int = 0,
        *, through_dict: dict[ThroughSpec, list[ThroughTrain]] | None = None, fare_str: str | None = None
    ) -> str:
        """ Return string representation of the total transfer, etc. """
        have_dist, _, sum_dist, sum_stairs = total_transfer_duration(
            self.start_date, path, transfer_dict, through_dict,
            allow_transfer_shortcuts=self.allow_transfer_shortcuts, transfer_overrides=self.transfer_overrides
        )
        indent_str = "    " * indent
        return (
            f"{indent_str}{self.time_str()}\n" +
            f"{indent_str}Total time: {format_duration(self.total_duration())}, " +
            f"total distance: {distance_str(self.total_distance(path))}, " +
            suffix_s("station", len(expand_path(path, self.station))) + ", " +
            suffix_s(
                "transfer", self.actual_changes if self.actual_changes is not None
                else total_transfer(path, through_dict=through_dict)
            ) + (
                "" if not have_dist or (sum_dist == 0 and sum_stairs == 0)
                else f" (total {sum_dist}m + {sum_stairs} stairs)"
            ) + ("" if fare_str is None or fare_str == "" else ", fare = " + fare_str) + "."
        )

    def pretty_print(
        self, results: dict[tuple[str, str, str], BFSResult], lines: dict[str, Line],
        transfer_dict: dict[str, Transfer], indent: int = 0,
        *, through_dict: dict[ThroughSpec, list[ThroughTrain]] | None = None, fare_rules: Fare | None = None
    ) -> None:
        """ Print the shortest path to this station """
        path = self.shortest_path(results)
        self.pretty_print_path(path, lines, transfer_dict, indent, through_dict=through_dict, fare_rules=fare_rules)

    def pretty_print_path(
        self, path: Path, lines: dict[str, Line], transfer_dict: dict[str, Transfer], indent: int = 0,
        *, through_dict: dict[ThroughSpec, list[ThroughTrain]] | None = None, fare_rules: Fare | None = None
    ) -> None:
        """ Print the shortest path """
        indent_str = "    " * indent
        fare_splits = [] if fare_rules is None else fare_rules.get_fare(lines, path, self.station, self.start_date)
        if not fare_splits:
            fare_rules = None
            splits = [(path[0][0], "", "")]
            total_fare = ""
            splitter = ""
            separator = ""
            continuer = ""
        else:
            assert fare_rules is not None
            splits = [(x[0], x[1], x[2]) for x in fare_splits]
            total_fare = fare_rules.currency_str(sum(x[-1] for x in fare_splits))
            splitter = "-" * len(total_fare) + " "
            half = (len(total_fare) - 1) // 2
            separator = "-" * half + "+" + "-" * (len(total_fare) - 1 - half) + " "
            continuer = " " * half + "|" + " " * (len(total_fare) - 1 - half) + " "

        # Print total time, station, etc.
        print(self.total_duration_str(path, transfer_dict, indent, through_dict=through_dict, fare_str=total_fare) + "\n")

        line_list: list[str] = []
        if isinstance(path[0][1], Train):
            first_time, first_day = path[0][1].departure_time[path[0][0]]
            first_waiting = diff_time(first_time, self.initial_time, first_day, self.initial_day)
            if first_waiting < 0:
                assert self.force_next_day, (self.initial_time, self.initial_day, first_time, first_day)
                first_waiting += 24 * 60
            assert first_waiting >= 0, (path[0], self.initial_time, self.initial_day)
            if first_waiting > 0:
                line_list.append("Waiting time: " + suffix_s("minute", first_waiting))

        last_station: str | None = None
        last_train: Train | None = None
        last_virtual: VTSpec | None = None
        first_virtual_station: str | None = None
        virtual_minutes = 0.0
        cur_date = self.start_date
        split_indexes: list[int] = [0]
        for i, (station, train) in enumerate(path):
            if not isinstance(train, Train):
                # Print virtual transfer information only
                transfer_data = terminal_transfer_data(train[3]) if i == len(path) - 1 else train[3]
                if last_virtual is None:
                    first_virtual_station = train[0]
                    virtual_minutes = 0.0
                virtual_minutes += transfer_data[0]
                start_station = lines[train[2][0]].station_full_name(train[0])
                start_line = lines[train[2][0]].full_name()
                end_station = lines[train[2][2]].station_full_name(train[1])
                end_line = lines[train[2][2]].full_name()
                if (train[1], train[2][2], train[2][3]) in splits and len(line_list) > 0:
                    split_indexes.append(len(line_list))
                line_list.append(f"Virtual transfer: {start_station}[{start_line}] -> {end_station}[{end_line}], " +
                                 format_transfer_data(transfer_data) + (" (special time)" if train[4] else ""))
                last_virtual = train
                continue

            start_time, start_day = train.departure_time[station]
            if last_train is not None:
                # Display transfer information
                assert last_station is not None
                transfer_time: TransferData
                if last_virtual is not None:
                    assert last_virtual[1] == station and first_virtual_station is not None, (station, train)
                    last_time, last_day = last_train.arrival_time_after(last_station, first_virtual_station)
                    transfer_time = (virtual_minutes, None, None)
                    special = False
                else:
                    last_time, last_day = last_train.arrival_time_after(last_station, station)
                    if self.transfer_overrides is not None and i - 1 in self.transfer_overrides:
                        transfer_time, special = self.transfer_overrides[i - 1]
                    else:
                        transfer_time, special = get_station_transfer_time(
                            transfer_dict, station,
                            last_train.line, last_train.direction,
                            train.line, train.direction,
                            cur_date, last_time, last_day,
                            allow_transfer_shortcuts=self.allow_transfer_shortcuts
                        )

                total_waiting = diff_time(start_time, last_time, start_day, last_day)
                if total_waiting < 0:
                    assert self.force_next_day, self
                    total_waiting += 24 * 60
                    cur_date += timedelta(days=1)
                if last_virtual is None:
                    if through_dict is None:
                        last_through = None
                    else:
                        last_through = find_through_train(through_dict, last_train)
                    full_name = station_full_name(station, {last_train.line, train.line})
                    if last_through is not None and train in last_through[1].trains.values():
                        # We have a through-train transfer
                        line_list.append(f"(Pass-through at {full_name})")
                    else:
                        assert transfer_time[0] <= total_waiting, (last_train, station, train)
                        if (station, train.line.name, train.direction) in splits:
                            split_indexes.append(len(line_list))
                        if last_train.line == train.line:
                            line_list.append(
                                f"Change trains at {full_name}: {last_train.line.full_name()} {train.direction}" +
                                f", {last_train.routes_str()} -> {train.routes_str()}"
                            )
                        else:
                            line_list.append(f"Transfer at {full_name}: " +
                                             f"{last_train.line.full_name()} -> {train.line.full_name()}, " +
                                             format_transfer_data(transfer_time) +
                                             (" (special time)" if special else ""))
                if total_waiting > transfer_time[0]:
                    line_list.append("Waiting time: " + suffix_s("minute", total_waiting - transfer_time[0]))
            elif last_virtual is not None:
                total_waiting = diff_time(start_time, self.initial_time, start_day, self.initial_day)
                if total_waiting > virtual_minutes:
                    line_list.append("Waiting time: " + suffix_s("minute", total_waiting - virtual_minutes))

            # Display train information
            next_station = self.station if i == len(path) - 1 else path[i + 1][0]
            line_list.append(train.two_station_str(station, next_station))
            last_station = station
            last_train = train
            last_virtual, first_virtual_station, virtual_minutes = None, None, 0.0

        assert len(split_indexes) == len(splits), (splits, split_indexes)
        splits.append((self.station, "", ""))
        split_indexes.append(len(line_list) - 1)
        for i in range(1, len(splits)):
            last_index, cur_index = split_indexes[i - 1], split_indexes[i]
            for j in range(last_index, cur_index):
                if j == last_index + (cur_index - last_index) // 2 and (j != last_index or j == 0):
                    if fare_rules is None:
                        preamble = continuer
                    else:
                        preamble = f"{fare_rules.currency_str(fare_splits[i - 1][-1]):>{len(total_fare)}}" + " "
                elif j == last_index:
                    preamble = splitter if j == 0 else separator
                else:
                    preamble = continuer
                print(indent_str + preamble + line_list[j])
        if len(line_list) == 2:
            preamble = continuer
        elif len(line_list) - split_indexes[-2] <= 2:
            preamble = continuer if fare_rules is None else\
                f"{fare_rules.currency_str(fare_splits[-1][-1]):>{len(total_fare)}}" + " "
        else:
            preamble = splitter
        print(indent_str + preamble + line_list[-1])


def combine_trains(path1: Path, path2: Path, end_station: str) -> Path:
    """ Collapse duplicate train segments without erasing a real same-line train change """
    assert len(path1) == len(path2) == 1, (path1, path2, end_station)
    prev_station, prev_train = path1[0]
    _, next_train = path2[0]
    if not isinstance(prev_train, Train) or not isinstance(next_train, Train):
        return path1 + path2
    if prev_train.line.name != next_train.line.name:
        return path1 + path2
    assert prev_train.direction == next_train.direction, (path1, path2, end_station)

    if prev_train is next_train and end_station in prev_train.arrival_time_virtual(prev_station):
        return path1
    if prev_train.loop_next is next_train and end_station in prev_train.arrival_time_virtual(prev_station):
        return path1
    return path1 + path2


def get_all_trains_single(
    lines: dict[str, Line],
    train_dict: dict[str, dict[str, dict[str, list[Train]]]], station: str,
    cur_date: date
) -> list[Train]:
    """ Get all trains passing through a station, ordered by passing through time """
    all_passing: list[Train] = []
    for line, line_dict in train_dict.items():
        for direction_dict in line_dict.values():
            for date_group, date_dict in direction_dict.items():
                if not lines[line].date_groups[date_group].covers(cur_date):
                    continue
                for train in date_dict:
                    if station in train.arrival_time and station not in train.skip_stations:
                        all_passing.append(train)
    return sorted(all_passing, key=lambda t: get_time_str(*t.departure_time[station]))


def train_route_pattern(train: Train) -> RoutePattern:
    """Distinguish services that continue differently across a loop boundary."""
    continuation = None if train.loop_next is None else frozenset(train.loop_next.routes)
    return frozenset(train.routes), continuation


def find_next_train(
    train_dict: dict[str, dict[str, dict[str, list[Train]]]],
    cur_date: date, cur_time: time, cur_day: bool,
    station: str, line: Line, direction: str,
    index: NextTrainIndex | None = None,
) -> list[Train]:
    """ Find all possible next trains """
    if index is not None:
        cache_key = (station, line.name, direction)
        if cache_key not in index:
            route_trains: dict[tuple[str, str, RoutePattern], list[Train]] = {}
            for date_group, date_dict in train_dict[line.name][direction].items():
                if not line.date_groups[date_group].covers(cur_date):
                    continue
                for train in date_dict:
                    if station not in train.arrival_time or station in train.skip_stations:
                        continue
                    route_key = (train.line.name, train.direction, train_route_pattern(train))
                    route_trains.setdefault(route_key, []).append(train)
            index[cache_key] = {}
            for route_key, trains in route_trains.items():
                sorted_trains = sorted(trains, key=lambda t: get_time_str(*t.departure_time[station]))
                index[cache_key][route_key] = (
                    [get_time_str(*train.departure_time[station]) for train in sorted_trains],
                    sorted_trains
                )

        current = get_time_str(cur_time, cur_day)
        indexed_result: list[Train] = []
        for departure_times, trains in index[cache_key].values():
            train_index = bisect_left(departure_times, current)
            if train_index < len(trains):
                indexed_result.append(trains[train_index])
        return sorted(indexed_result, key=lambda t: get_time_str(*t.departure_time[station]))

    # Find one for each line/direction/routes pair
    next_by_route: dict[tuple[str, str, RoutePattern], Train] = {}
    all_passing: list[Train] = []
    for date_group, date_dict in train_dict[line.name][direction].items():
        if not line.date_groups[date_group].covers(cur_date):
            continue
        for train in date_dict:
            if station in train.arrival_time and station not in train.skip_stations:
                depart_time, depart_day = train.departure_time[station]
                if diff_time(depart_time, cur_time, depart_day, cur_day) < 0:
                    continue
                all_passing.append(train)
    for train in sorted(all_passing, key=lambda st: get_time_str(*st.departure_time[station])):
        key = (train.line.name, train.direction, train_route_pattern(train))
        if key not in next_by_route:
            next_by_route[key] = train
    return list(next_by_route.values())


def useful_same_line_transfer(prev_train: Train, next_train: Train, station: str) -> bool:
    """ Determine whether changing trains can improve or extend the downstream journey """
    for next_station, next_arrival in list(next_train.arrival_time_virtual(station).items())[1:]:
        if next_station in next_train.skip_stations:
            continue
        if next_train.loop_next is not None and next_station not in next_train.arrival_time and \
                next_station in next_train.loop_next.skip_stations:
            continue
        if not prev_train.can_reach(station, next_station):
            return True
        if get_time_str(*next_arrival) < get_time_str(*prev_train.arrival_time_after(station, next_station)):
            return True
    return False


def total_transfer(path: Path, *, through_dict: dict[ThroughSpec, list[ThroughTrain]] | None = None) -> int:
    """ Get total number of transfers in a path """
    total_len = len(list(filter(lambda x: isinstance(x[1], Train), path))) - 1
    if not isinstance(path[0][1], Train):
        total_len += 1
    if len(path) > 1 and not isinstance(path[-1][1], Train):
        total_len += 1
    if through_dict is None:
        return total_len
    for i in range(len(path) - 1):
        train, next_train = path[i][1], path[i + 1][1]
        if not isinstance(train, Train) or not isinstance(next_train, Train):
            continue
        through = find_through_train(through_dict, train)
        if through is None:
            continue
        if next_train in through[1].trains.values() and total_len > 0:
            total_len -= 1
    return total_len


def total_transfer_duration(
    start_date: date, path: Path, transfer_dict: dict[str, Transfer],
    through_dict: dict[ThroughSpec, list[ThroughTrain]] | None = None,
    *, allow_transfer_shortcuts: bool = True,
    transfer_overrides: dict[int, tuple[TransferData, bool]] | None = None
) -> tuple[bool, float, int, int]:
    """ Get the sum of all transfer times """
    assert len(path) > 0, path
    have_dist = True
    sum_duration = 0.0
    sum_distance = 0
    sum_stairs = 0
    for i, (station, train) in enumerate(path):
        if not isinstance(train, Train):
            have_dist = have_dist and (train[3][1] is not None and train[3][2] is not None)
            sum_duration += terminal_transfer_data(train[3])[0] if i == len(path) - 1 else train[3][0]
            sum_distance += train[3][1] or 0
            sum_stairs += train[3][2] or 0
            continue
        if i == len(path) - 1:
            continue

        next_station = path[i + 1][0]
        next_train = path[i + 1][1]
        if not isinstance(next_train, Train):
            continue

        # Exclude through trains
        if through_dict is not None:
            through = find_through_train(through_dict, train)
            if through is not None and next_train in through[1].trains.values():
                continue

        # Process normal transfer
        next_time, next_day = train.arrival_time_after(station, next_station)
        if transfer_overrides is not None and i in transfer_overrides:
            transfer_time, _ = transfer_overrides[i]
        else:
            transfer_time, _ = get_station_transfer_time(
                transfer_dict, next_station,
                train.line, train.direction,
                next_train.line, next_train.direction,
                start_date, next_time, next_day,
                allow_transfer_shortcuts=allow_transfer_shortcuts
            )
        have_dist = have_dist and (transfer_time[1] is not None and transfer_time[2] is not None)
        sum_duration += transfer_time[0]
        sum_distance += transfer_time[1] or 0
        sum_stairs += transfer_time[2] or 0
    return have_dist, sum_duration, sum_distance, sum_stairs


def path_distance(path: Path, end_station: str) -> int:
    """ Get total distance """
    res = 0
    for i, (station, train) in enumerate(path):
        if not isinstance(train, Train):
            continue
        next_station = end_station if i == len(path) - 1 else path[i + 1][0]
        res += train.two_station_dist(station, next_station)
    return res


def path_index(
    result: BFSResult, path: Path, transfer_dict: dict[str, Transfer],
    through_dict: dict[ThroughSpec, list[ThroughTrain]] | None = None
) -> tuple[int, int, float, float, int, int]:
    """ Index to compare paths """
    network = result.search_network
    selected_through = through_dict if through_dict is not None else (network.through if network is not None else {})
    if network is not None and selected_through is network.through:
        if network.calculator is None or network.calculator.transfers is not transfer_dict:
            network.calculator = ScoreCalculator(transfer_dict, selected_through)
        calculator = network.calculator
    else:
        calculator = ScoreCalculator(transfer_dict, selected_through)
    details = calculator.breakdown((result.total_duration(), path, result), cache=False)

    # Twice the weighted transfer count keeps half-transfers exact.
    result2 = (
        result.total_duration(),
        2 * details.changes + details.virtual,
        details.walking,
        -calculator.minimum_transfer_margin(result, path),
        len(expand_path(path, result.station)),
        result.total_distance(path),
    )
    return result2


def superior_path(
    results: dict[tuple[str, str, str], BFSResult] | None,
    result1: BFSResult, result2: BFSResult, transfer_dict: dict[str, Transfer],
    through_dict: dict[ThroughSpec, list[ThroughTrain]] | None = None,
    *, path1: Path | None = None, path2: Path | None = None
) -> bool:
    """ Determine if path1 is better than path2 """
    # Sort criteria: time -> transfer # -> stops
    duration1 = result1.total_duration()
    duration2 = result2.total_duration()
    if duration1 != duration2:
        return duration1 < duration2
    if path1 is None:
        assert results is not None
        path1 = result1.shortest_path(results, normalize=False)
    if path2 is None:
        assert results is not None
        path2 = result2.shortest_path(results, normalize=False)
    return path_index(
        result1, path1, transfer_dict, through_dict
    ) < path_index(
        result2, path2, transfer_dict, through_dict
    )


def expand_path(path: Path, end_station: str, *, expand_all: bool = False) -> Path:
    """ Expand a path to each station """
    trace: Path = []
    for i, (start_station, train) in enumerate(path):
        if not isinstance(train, Train):
            trace.append((train[0], train))
            continue
        next_station = end_station if i == len(path) - 1 else path[i + 1][0]
        for station in train.two_station_interval(start_station, next_station, expand_all=expand_all):
            trace.append((station, train))
    return trace


@dataclass
class BFSOptions:
    """ Options for performing BFS """

    start_station: str
    start_date: date
    start_time: TimeSpec
    initial_line_direction: tuple[Line, str] | None = None
    initial_train: Train | None = None
    initial_virtual_transfer: bool = False
    exclude_stations: set[str] | None = None
    exclude_edges: dict[str, set[tuple[Line, str]]] | None = None  # station -> line, direction
    exclude_edge: bool = False
    include_express: bool = False
    allow_transfer_shortcuts: bool = True

    @staticmethod
    def process_edge(value: float, *, exclude_edge: bool) -> int:
        """ Round walking time and add the optional boarding margin. """
        return transfer_boarding_minutes(value, exclude_edge=exclude_edge)

    def process(self, value: float) -> int:
        """ Process a float value to an integer based on exclude_edge option """
        return self.process_edge(value, exclude_edge=self.exclude_edge)


def remove_unnecessary_train_changes(
    path: Path, end_station: str, transfer_dict: dict[str, Transfer], options: BFSOptions, *,
    network: SearchNetwork | None = None, protected_stations: set[str] | None = None
) -> Path:
    """ Replace avoidable same-line changes while preserving the surrounding journey. """
    if not any(
        isinstance(first[1], Train) and isinstance(second[1], Train) and
        first[1].line.name == second[1].line.name for first, second in zip(path, path[1:])
    ):
        return list(path)
    virtual = {} if network is None else network.virtual_transfers
    through = {} if network is None else network.through
    continuations = set()
    for spec, services in through.items():
        if spec.covers(options.start_date):
            for service in services:
                for first, second in zip(spec.spec, spec.spec[1:]):
                    continuations.add((id(service.trains[first[0].name]), id(service.trains[second[0].name])))
    deadline = 47 * 60 + 59
    get_options = partial(
        transfer_options, day=options.start_date, deadline=deadline,
        allow_transfer_shortcuts=options.allow_transfer_shortcuts, exclude_edge=options.exclude_edge
    )
    initial_direction = options.initial_line_direction
    context = SameLineContext(
        to_minutes(*options.start_time), deadline, transfer_dict, virtual, get_options, continuations,
        None if initial_direction is None else (initial_direction[0].name, initial_direction[1]),
        protected_stations, boarding_margin=int(options.exclude_edge)
    )
    path = list(path)
    while (change := find_unnecessary_change(context, path, end_station, complete=True)) is not None:
        index, train = change
        path[index:index + 2] = [(path[index][0], train)]
    return path


def bfs(
    lines: dict[str, Line],
    train_dict: dict[str, dict[str, dict[str, list[Train]]]], through_dict: dict[ThroughSpec, list[ThroughTrain]],
    transfer_dict: dict[str, Transfer], virtual_dict: dict[tuple[str, str], Transfer],
    *, options: BFSOptions
) -> dict[tuple[str, str, str], BFSResult]:
    """ Search for the shortest path (by time) to every station """
    network = SearchNetwork(virtual_dict, through_dict)
    continuations: dict[tuple[int, str, str, str], list[Train]] = {}
    for spec, services in through_dict.items():
        if not spec.covers(options.start_date):
            continue
        for service in services:
            for first, second in zip(spec.spec, spec.spec[1:]):
                previous = service.trains[first[0].name]
                following = service.trains[second[0].name]
                station = previous.stations[-1]
                if following.stations[0] == station:
                    continuations.setdefault((id(previous), station, following.line.name, following.direction), []).append(following)
    # Construct a station -> (line, direction) dict
    station_dict: dict[str, list[tuple[Line, str]]] = {}
    for line in lines.values():
        for station in line.stations:
            if station not in station_dict:
                station_dict[station] = []
            for direction in line.directions.keys():
                station_dict[station].append((line, direction))
    virtual_station_dict: dict[str, set[str]] = {}
    for station1, station2 in virtual_dict.keys():
        if station1 not in virtual_station_dict:
            virtual_station_dict[station1] = set()
        virtual_station_dict[station1].add(station2)

    start_time, start_day = options.start_time
    starting_time_dict: dict[tuple[str, str], TimeSpec] | None = None
    if options.initial_line_direction is not None:
        # Calculate appropriate starting time
        initial_line, initial_direction = options.initial_line_direction
        starting_time_dict = {}
        for line, direction in station_dict[options.start_station]:
            if line.name == initial_line.name and direction == initial_direction:
                starting_time_dict[(line.name, direction)] = add_min(
                    start_time, int(options.exclude_edge and (options.initial_train is not None or
                                                               options.initial_virtual_transfer)), start_day
                )
            elif line.name != initial_line.name:
                transfer_time, _ = transfer_dict[options.start_station].get_transfer_time(
                    initial_line, initial_direction, line, direction,
                    options.start_date, start_time, start_day,
                    allow_transfer_shortcuts=options.allow_transfer_shortcuts
                )
                starting_time_dict[(line.name, direction)] = add_min(
                    start_time, options.process(transfer_time[0]), start_day
                )

    # Set starting point at all possible lines and directions
    queue = [
        (options.start_station, line.name, direction) for line, direction in station_dict[options.start_station]
        if line.name in train_dict and direction in train_dict[line.name] and (
            options.exclude_edges is None or options.start_station not in options.exclude_edges or
            (line, direction) not in options.exclude_edges[options.start_station]
        )
    ]
    results: dict[tuple[str, str, str], BFSResult] = {}
    if options.start_station in virtual_station_dict:
        for new_station in virtual_station_dict[options.start_station]:
            for line, direction in station_dict[new_station]:
                if options.exclude_edges is not None and options.start_station in options.exclude_edges and\
                        (line, direction) in options.exclude_edges[options.start_station]:
                    continue
                if line.name not in train_dict or direction not in train_dict[line.name]:
                    continue
                fr_line, fr_dir, to_line, to_dir, transfer_time, special = virtual_dict[
                    (options.start_station, new_station)
                ].get_smallest_time(
                    to_line=line, to_direction=direction, cur_date=options.start_date, cur_time=start_time, cur_day=start_day,
                    allow_transfer_shortcuts=options.allow_transfer_shortcuts
                )
                next_time, next_day = add_min(start_time, options.process(transfer_time[0]), start_day)
                queue.append((new_station, line.name, direction))
                results[(new_station, line.name, direction)] = BFSResult(
                    new_station, options.start_date,
                    (start_time, start_day),
                    (next_time, next_day),
                    options.start_station, (
                        options.start_station, new_station, (fr_line, fr_dir, to_line, to_dir), transfer_time, special
                    ), allow_transfer_shortcuts=options.allow_transfer_shortcuts,
                    search_options=options, transfer_dict=transfer_dict, search_network=network
                )
    in_queue = set(queue)
    through_directions: dict[tuple[str, str, str], str] = {}
    next_train_index: NextTrainIndex = {}
    multiple_route_patterns: dict[tuple[str, str], bool] = {}
    while len(queue) > 0:
        key, queue = queue[0], queue[1:]
        station, line_name, direction = key
        direction = through_directions.get(key, direction)
        line = lines[line_name]
        in_queue.remove(key)
        if station == options.start_station:
            if starting_time_dict is None:
                cur_time, cur_day = start_time, start_day
            elif (line_name, direction) not in starting_time_dict:
                continue
            else:
                cur_time, cur_day = starting_time_dict[(line_name, direction)]
            prev_train = None
            prev_station: str | None = None
        else:
            cur_time, cur_day = results[key].arrival_time, results[key].arrival_day or results[key].force_next_day
            prev_train = results[key].prev_train
            prev_station = results[key].prev_station

        # Iterate through all possible next steps
        exclude_tuple: set[tuple[Line, str]] = set()
        for direction2 in line.directions.keys():
            if direction != direction2:
                exclude_tuple.add((line, direction2))
        if options.exclude_edges is not None and station in options.exclude_edges:
            exclude_tuple |= options.exclude_edges[station]

        same_line_arrival = isinstance(prev_train, Train) and prev_train.line.name == line_name
        if same_line_arrival and (line_name, direction) not in multiple_route_patterns:
            route_patterns: set[RoutePattern] = set()
            for date_group, trains in train_dict[line_name][direction].items():
                if not line.date_groups[date_group].covers(options.start_date):
                    continue
                for train in trains:
                    route_patterns.add(train_route_pattern(train))
                    if len(route_patterns) > 1:
                        break
                if len(route_patterns) > 1:
                    break
            multiple_route_patterns[(line_name, direction)] = len(route_patterns) > 1

        if same_line_arrival and not multiple_route_patterns[(line_name, direction)]:
            next_trains = []
        else:
            board_time, board_day = cur_time, cur_day
            if same_line_arrival and options.exclude_edge:
                board_time, board_day = add_min(cur_time, 1, cur_day)
            through_only = key in results and results[key].through_only
            next_trains = [] if through_only else find_next_train(
                train_dict, options.start_date, board_time, board_day, station, line, direction, next_train_index
            )
            if through_only and isinstance(prev_train, Train):
                for continuation in continuations.get((id(prev_train), station, line_name, direction), []):
                    depart_time, depart_day = continuation.departure_time[station]
                    if diff_time(depart_time, cur_time, depart_day, cur_day) >= 0 and continuation not in next_trains:
                        next_trains.append(continuation)
            if station == options.start_station and options.initial_train is not None:
                initial_train = options.initial_train
                candidates = continuations.get((id(initial_train), station, line_name, direction), [])
                if initial_train.line.name == line_name and initial_train.direction == direction:
                    candidates = [initial_train, *candidates]
                for continuation in candidates:
                    if station not in continuation.departure_time:
                        continue
                    depart_time, depart_day = continuation.departure_time[station]
                    if diff_time(depart_time, start_time, depart_day, start_day) >= 0 and continuation not in next_trains:
                        next_trains.append(continuation)
        if same_line_arrival:
            assert isinstance(prev_train, Train)
            # Continuing on prev_train was already relaxed to every downstream stop. Re-scan the
            # other route patterns so a passenger may change to another train on this line.
            next_trains = [
                train for train in next_trains
                if train is not prev_train and useful_same_line_transfer(prev_train, train, station)
            ]
        for next_train in next_trains:
            next_train_virtual = next_train.arrival_time_virtual(station)
            if len(next_train.line.must_include) != 0 and station not in next_train.line.must_include and not (
                station == options.start_station and options.initial_line_direction is not None and
                options.initial_line_direction[0] == next_train.line
            ) and not options.include_express:
                next_stations = [
                    (st, next_train_virtual[st]) for st in next_train.line.must_include
                    if st in next_train_virtual and st != station
                ]
            else:
                next_stations = list(next_train_virtual.items())[1:]
            for next_station, (next_time, next_day) in next_stations:
                if next_station in next_train.skip_stations:
                    continue
                if next_train.loop_next is not None and next_station not in next_train.arrival_time and \
                        next_station in next_train.loop_next.skip_stations:
                    continue
                if options.exclude_stations is not None and next_station in options.exclude_stations:
                    break
                if next_station == options.start_station:
                    break

                next_result = BFSResult(
                    next_station, options.start_date,
                    (start_time, start_day),
                    (next_time, next_day),
                    station, next_train,
                    allow_transfer_shortcuts=options.allow_transfer_shortcuts,
                    search_options=options, transfer_dict=transfer_dict, search_network=network
                )
                if key in through_directions:
                    next_result.previous_key_override = key
                new_key = (next_station, next_train.line.name, next_train.direction)
                if (
                    key not in results or
                    next_station not in [x[0] for x in results[key].shortest_path(results, normalize=False)]
                ) and (new_key not in results or superior_path(
                    results, next_result, results[new_key], transfer_dict, through_dict
                )):
                    results[new_key] = next_result
                    if new_key not in in_queue:
                        in_queue.add(new_key)
                        queue.append(new_key)

        # We do not want to do two transfers in a row
        if isinstance(prev_train, Train) and prev_train.line.name != line_name:
            continue
        if prev_train is None:
            continue

        # Update all the transfer-able points
        update_list: list[tuple[str, Line, str]] = []
        for new_line, new_direction in station_dict[station]:
            if new_line.name == line_name:
                # Same-line changes are handled by reboarding above. A transfer state here would
                # collide with the existing (station, line, direction) arrival state.
                continue
            if (new_line, new_direction) in exclude_tuple:
                continue
            if new_line.name not in train_dict or new_direction not in train_dict[new_line.name]:
                continue
            update_list.append((station, new_line, new_direction))

        # Update all the virtual transfer-able points
        if station in virtual_station_dict:
            for new_station in virtual_station_dict[station]:
                for new_line, new_direction in station_dict[new_station]:
                    if (new_line, new_direction) in exclude_tuple:
                        continue
                    if new_line.name not in train_dict or new_direction not in train_dict[new_line.name]:
                        continue
                    update_list.append((new_station, new_line, new_direction))

        for new_station, new_line, new_direction in update_list:
            transfer_spec = (line_name, direction, new_line.name, new_direction)
            transfer_obj = transfer_dict[station] if new_station == station else virtual_dict[(station, new_station)]
            transfer_time, special = transfer_obj.get_transfer_time(
                line, direction, new_line, new_direction,
                options.start_date, cur_time, cur_day,
                allow_transfer_shortcuts=options.allow_transfer_shortcuts
            )
            next_time, next_day = add_min(cur_time, options.process(transfer_time[0]), cur_day)
            new_result = BFSResult(
                station, options.start_date,
                (start_time, start_day),
                (next_time, next_day),
                prev_station if new_station == station else station,
                prev_train if new_station == station else (station, new_station, transfer_spec, transfer_time, special),
                allow_transfer_shortcuts=options.allow_transfer_shortcuts,
                search_options=options, transfer_dict=transfer_dict, search_network=network
            )
            if new_station == station:
                new_result.pending_walking = transfer_time[0]
                if key in results:
                    new_result.previous_key_override = results[key].previous_key_override
            new_key = (new_station, new_line.name, new_direction)
            if (
                key not in results or
                new_station not in [x[0] for x in results[key].shortest_path(results, normalize=False)]
            ) and (new_key not in results or superior_path(
                results, new_result, results[new_key], transfer_dict, through_dict
            )):
                results[new_key] = new_result
                if new_key not in in_queue:
                    in_queue.add(new_key)
                    queue.append(new_key)

            if new_station == station and isinstance(prev_train, Train) and continuations.get(
                (id(prev_train), station, new_line.name, new_direction)
            ):
                through_key = (station, new_line.name, f"{new_direction}\0through-{id(prev_train)}")
                through_result = copy(new_result)
                through_result.arrival_time, through_result.arrival_day = cur_time, cur_day
                through_result.pending_walking = 0
                through_result.through_only = True
                through_directions[through_key] = new_direction
                if through_key not in results or superior_path(
                    results, through_result, results[through_key], transfer_dict, through_dict
                ):
                    results[through_key] = through_result
                    if through_key not in in_queue:
                        in_queue.add(through_key)
                        queue.append(through_key)

    return results


def get_result(
    results: dict[tuple[str, str, str], BFSResult], end_station: str, transfer_dict: dict[str, Transfer],
    through_dict: dict[ThroughSpec, list[ThroughTrain]] | None = None
) -> tuple[tuple[str, str, str], BFSResult] | None:
    """ Get the result for a specific station """
    candidate: tuple[tuple[str, str, str], BFSResult] | None = None
    for key, original in results.items():
        if key[0] != end_station:
            continue
        result = copy(original)
        path = result.shortest_path(results)
        if result.resolved_path is None:
            result.set_resolved_path(path)
        if candidate is None:
            candidate = (key, result)
            continue

        # Determine which is better
        if superior_path(results, result, candidate[1], transfer_dict, through_dict):
            candidate = (key, result)
    return candidate


def bfs_wrap(lines: dict[str, Line],
             train_dict: dict[str, dict[str, dict[str, list[Train]]]],
             through_dict: dict[ThroughSpec, list[ThroughTrain]],
             transfer_dict: dict[str, Transfer], virtual_dict: dict[tuple[str, str], Transfer],
             start_date: date, start_station: str, minute: int,
             *_: Any, **kwargs: Any) -> tuple[time, bool, dict[tuple[str, str, str], BFSResult]]:
    """ Wrap around the bfs() method """
    cur_time, cur_day = from_minutes(minute)
    return cur_time, cur_day, bfs(lines, train_dict, through_dict, transfer_dict, virtual_dict, options=BFSOptions(
        start_station, start_date, (cur_time, cur_day), **kwargs
    ))


def single_bfs(lines: dict[str, Line],
               train_dict: dict[str, dict[str, dict[str, list[Train]]]],
               through_dict: dict[ThroughSpec, list[ThroughTrain]],
               transfer_dict: dict[str, Transfer], virtual_dict: dict[tuple[str, str], Transfer],
               start_date: date, data: tuple[str, time, bool],
               *_: Any, **kwargs: Any) -> tuple[tuple[str, time, bool], dict[tuple[str, str, str], BFSResult]]:
    """ Wrap around the bfs() method but with station at the end """
    return data, bfs(lines, train_dict, through_dict, transfer_dict, virtual_dict, options=BFSOptions(
        data[0], start_date, (data[1], data[2]), **kwargs
    ))
