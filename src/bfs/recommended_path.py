#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Recommended paths: timetable duration plus a per-transfer penalty """

# Libraries
import heapq
import itertools
from collections.abc import Callable
from datetime import date, time
from math import ceil

from src.bfs.bfs import BFSResult, BFSOptions, Path, total_transfer
from src.bfs.k_shortest_path import k_shortest_path, KBFSOptions
from src.city.city import City
from src.common.common import to_minutes
from src.dist_graph.adaptor import to_trains
from src.dist_graph.shortest_path import Graph, Path as StaticPath
from src.routing.through_train import ThroughTrain
from src.city.through_spec import ThroughSpec
from src.routing.train import Train

# Each transfer costs this share of the fastest route's duration, but at least the minimum
TRANSFER_PENALTY_RATIO = 0.15
TRANSFER_PENALTY_MIN_MINUTES = 3
# Distinct static paths resolved to trains for every transfer budget
SUPPLEMENT_PATHS_PER_BUDGET = 3


def transfer_count(path: Path) -> int:
    """ Transfers as path_index() ranks them: a virtual transfer counts twice """
    return total_transfer(path) + len([1 for _, train in path if not isinstance(train, Train)])


def transfer_penalty(base_minutes: int) -> int:
    """ Per-transfer penalty in minutes, proportional to the fastest duration """
    return max(TRANSFER_PENALTY_MIN_MINUTES, ceil(TRANSFER_PENALTY_RATIO * base_minutes))


def ride_time_graph(graph: Graph, train_dict: dict[str, dict[str, dict[str, list[Train]]]]) -> Graph:
    """ Re-weight a static graph by the minimal ride minutes between consecutive stops """
    ride: dict[tuple[str, str], int] = {}
    for directions in train_dict.values():
        for date_groups in directions.values():
            for trains in date_groups.values():
                for train in trains:
                    arrivals = train.arrival_time_virtual()
                    departures = train.departure_time_virtual()
                    stations = list(arrivals.keys())
                    for from_station, to_station in zip(stations, stations[1:]):
                        minutes = max(0, to_minutes(*arrivals[to_station]) - to_minutes(*departures[from_station]))
                        if minutes < ride.get((from_station, to_station), minutes + 1):
                            ride[(from_station, to_station)] = minutes
    # Virtual transfers weigh nothing (the budget charges for them); stops without trains are dropped
    weighted: Graph = {}
    for station, edges in graph.items():
        for (next_station, line), _ in edges.items():
            weight = 0 if line is None else ride.get((station, next_station))
            if weight is not None:
                weighted.setdefault(station, {})[(next_station, line)] = weight
    return weighted


def line_pattern(path: StaticPath) -> tuple[tuple[str, str | None], ...]:
    """ Boarding stations and lines of a static path """
    pattern: list[tuple[str, str | None]] = []
    for station, line in path:
        name = None if line is None else line.name
        if name is None or len(pattern) == 0 or pattern[-1][1] != name:
            pattern.append((station, name))
    return tuple(pattern)


def bounded_transfer_paths(
    graph: Graph, from_station: str, to_station: str, budget: int, limit: int, *, include_express: bool = True,
    transfer_minutes: Callable[[str, str, str], float] | None = None
) -> list[StaticPath]:
    """ Up to limit shortest static paths with at most budget transfers (virtual transfer counts twice),
    distinct by boarding stations and lines; every state may be settled limit times.
    transfer_minutes(station, from_line, to_line) adds the walking time of each same-station line change """
    if from_station not in graph:
        return []
    order = itertools.count()
    heap: list[tuple[float, int, int, str, str | None, StaticPath]] = [(0, 0, next(order), from_station, None, [])]
    settled: dict[tuple[str, str | None, int], int] = {}
    found: list[StaticPath] = []
    patterns: set[tuple[tuple[str, str | None], ...]] = set()
    while heap and len(found) < limit:
        dist, transfers, _, station, line_name, path = heapq.heappop(heap)
        if station == to_station:
            pattern = line_pattern(path)
            if pattern not in patterns:
                patterns.add(pattern)
                found.append(path)
            continue
        state = (station, line_name, transfers)
        if settled.get(state, 0) >= limit:
            continue
        settled[state] = settled.get(state, 0) + 1
        visited = {from_station} | {step for step, _ in path}
        for (next_station, line), edge_dist in graph[station].items():
            if next_station in visited:
                continue
            # Same rule as shortest_path(): express lines only when an endpoint requires them
            if line is not None and not include_express and len(line.must_include) != 0 and \
                    from_station not in line.must_include and to_station not in line.must_include:
                continue
            if line is None:
                next_transfers = transfers + 2
            elif line_name is not None and line.name != line_name:
                next_transfers = transfers + 1
            else:
                next_transfers = transfers
            if next_transfers > budget:
                continue
            cost: float = dist + edge_dist
            if transfer_minutes is not None and line is not None and line_name is not None and line.name != line_name:
                cost += transfer_minutes(station, line_name, line.name)
            heapq.heappush(heap, (
                cost, next_transfers, next(order), next_station,
                None if line is None else line.name, path + [(station, line)]
            ))
    return found


def walking_minutes(city: City, start_date: date, start_time: time, start_day: bool) -> Callable[[str, str, str], float]:
    """ Shortest transfer walking minutes between two lines at a station (0 without data), cached """
    cache: dict[tuple[str, str, str], float] = {}

    def minutes(station: str, from_line: str, to_line: str) -> float:
        key = (station, from_line, to_line)
        if key not in cache:
            best: float | None = None
            if station in city.transfers:
                line1, line2 = city.lines[from_line], city.lines[to_line]
                for direction1 in line1.directions.keys():
                    for direction2 in line2.directions.keys():
                        try:
                            data, _ = city.transfers[station].get_transfer_time(
                                line1, direction1, line2, direction2, start_date, start_time, start_day
                            )
                        except (AssertionError, KeyError, ValueError):
                            continue
                        best = data[0] if best is None else min(best, data[0])
            cache[key] = best or 0.0
        return cache[key]
    return minutes


def latest_service_minute(train_dict: dict[str, dict[str, dict[str, list[Train]]]]) -> int:
    """ Largest minute (from service-day midnight) of any stop of any train """
    return max(
        to_minutes(*spec)
        for directions in train_dict.values() for date_groups in directions.values()
        for trains in date_groups.values() for train in trains
        for spec in (*train.departure_time.values(), *train.arrival_time.values())
    )


def path_signature(path: Path) -> tuple:
    """ Identity of a timetable path, for de-duplication """
    return tuple((station, id(train) if isinstance(train, Train) else (train[0], train[1])) for station, train in path)


def recommended_path(
    city: City, train_dict: dict[str, dict[str, dict[str, list[Train]]]],
    through_dict: dict[ThroughSpec, list[ThroughTrain]], graph: Graph,
    start_station: str, end_station: str, start_date: date, start_time: time, start_day: bool, k: int,
    *, virtual_transfers: bool = True, exclude_edge: bool = False, include_express: bool = False
) -> list[tuple[BFSResult, Path]]:
    """ Rank fastest paths plus fewer-transfer static paths by duration + penalty * transfers """
    lines = city.lines
    virtual_dict = city.virtual_transfers if virtual_transfers else {}
    fastest = k_shortest_path(lines, train_dict, through_dict, city.transfers, virtual_dict, options=KBFSOptions(
        end_station, k, BFSOptions(
            start_station, start_date, (start_time, start_day),
            exclude_edge=exclude_edge, include_express=include_express
        )
    ))
    if len(fastest) == 0:
        return []
    pool = list(fastest)

    # Fewer-transfer supplements: a few static paths for every transfer budget below the fastest path's count,
    # weighted by ride and transfer-walking minutes, resolved to trains
    latest_minute = latest_service_minute(train_dict)
    weighted = ride_time_graph(graph, train_dict)
    walking = walking_minutes(city, start_date, start_time, start_day)
    penalty = transfer_penalty(fastest[0][0].total_duration())
    seen_static: set[tuple[tuple[str, str | None], ...]] = set()
    probed: list[tuple[int, int, tuple[BFSResult, Path]]] = []
    for budget in range(transfer_count(fastest[0][1])):
        for static_path in bounded_transfer_paths(
            weighted, start_station, end_station, budget, SUPPLEMENT_PATHS_PER_BUDGET,
            include_express=include_express, transfer_minutes=walking
        ):
            static_key = line_pattern(static_path)
            if static_key in seen_static:
                continue
            seen_static.add(static_key)
            try:
                result, path = to_trains(
                    lines, train_dict, city.transfers, virtual_dict, static_path, end_station,
                    start_date, start_time, start_day, exclude_edge=exclude_edge
                )
            except (AssertionError, KeyError, ValueError):
                continue
            # to_trains() may wait for the next service day; the timetable BFS never does
            arrival = to_minutes(result.arrival_time, result.arrival_day or result.force_next_day)
            if arrival > latest_minute:
                continue
            probed.append((arrival, transfer_count(path), (result, path)))

    # Keep the earliest arrival per transfer count, plus any path scoring strictly better than the fastest one
    fastest_score = fastest[0][0].total_duration() + penalty * transfer_count(fastest[0][1])
    earliest: dict[int, int] = {}
    for index, (arrival, transfers, _) in enumerate(probed):
        if transfers not in earliest or arrival < probed[earliest[transfers]][0]:
            earliest[transfers] = index
    kept = [
        index for index, (_, transfers, (result, _)) in enumerate(probed)
        if index in earliest.values() or result.total_duration() + penalty * transfers < fastest_score
    ]
    kept.sort(key=lambda i: (probed[i][2][0].total_duration() + penalty * probed[i][1], probed[i][1], i))
    pool.extend(probed[i][2] for i in kept[:SUPPLEMENT_PATHS_PER_BUDGET])

    ranked: list[tuple[tuple[int, int, int], tuple[BFSResult, Path]]] = []
    seen: set[tuple] = set()
    for index, (result, path) in enumerate(pool):
        signature = path_signature(path)
        if signature in seen:
            continue
        seen.add(signature)
        transfers = transfer_count(path)
        # Ties prefer fewer transfers (hence the slower path), then pool order
        ranked.append(((result.total_duration() + penalty * transfers, transfers, index), (result, path)))
    ranked.sort(key=lambda x: x[0])
    return [entry[1] for entry in ranked[:k]]
