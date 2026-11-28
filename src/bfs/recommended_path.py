#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Recommended paths: timetable duration plus a per-transfer penalty """

# Libraries
import heapq
import itertools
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

# Each transfer costs this share of the fastest route's duration, clamped to [min, max] minutes
TRANSFER_PENALTY_RATIO = 0.15
TRANSFER_PENALTY_MIN_MINUTES = 3
TRANSFER_PENALTY_MAX_MINUTES = 10


def transfer_count(path: Path) -> int:
    """ Transfers as path_index() ranks them: a virtual transfer counts twice """
    return total_transfer(path) + len([1 for _, train in path if not isinstance(train, Train)])


def transfer_penalty(base_minutes: int) -> int:
    """ Per-transfer penalty in minutes, proportional to the fastest duration """
    penalty = ceil(TRANSFER_PENALTY_RATIO * base_minutes)
    return max(TRANSFER_PENALTY_MIN_MINUTES, min(TRANSFER_PENALTY_MAX_MINUTES, penalty))


def bounded_transfer_path(
    graph: Graph, from_station: str, to_station: str, budget: int, *, include_express: bool = True
) -> StaticPath | None:
    """ Shortest-distance static path using at most budget transfers (virtual transfer counts twice) """
    if from_station not in graph:
        return None
    order = itertools.count()
    heap: list[tuple[int, int, int, str, str | None, StaticPath]] = [(0, 0, next(order), from_station, None, [])]
    settled: set[tuple[str, str | None, int]] = set()
    while heap:
        dist, transfers, _, station, line_name, path = heapq.heappop(heap)
        if station == to_station:
            return path
        if (station, line_name, transfers) in settled:
            continue
        settled.add((station, line_name, transfers))
        for (next_station, line), edge_dist in graph[station].items():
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
            heapq.heappush(heap, (
                dist + edge_dist, next_transfers, next(order), next_station,
                None if line is None else line.name, path + [(station, line)]
            ))
    return None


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

    # Fewer-transfer supplements: every transfer budget below the fastest path's count
    latest_minute = latest_service_minute(train_dict)
    seen_static: set[tuple] = set()
    for budget in range(transfer_count(fastest[0][1])):
        static_path = bounded_transfer_path(graph, start_station, end_station, budget, include_express=include_express)
        if static_path is None:
            continue
        static_key = tuple((station, None if line is None else line.name) for station, line in static_path)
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
        if to_minutes(result.arrival_time, result.arrival_day or result.force_next_day) > latest_minute:
            continue
        pool.append((result, path))

    penalty = transfer_penalty(fastest[0][0].total_duration())
    ranked: list[tuple[int, int, tuple[BFSResult, Path]]] = []
    seen: set[tuple] = set()
    for index, (result, path) in enumerate(pool):
        signature = path_signature(path)
        if signature in seen:
            continue
        seen.add(signature)
        # Ties keep pool order, so the fastest path wins an equal score
        ranked.append((result.total_duration() + penalty * transfer_count(path), index, (result, path)))
    ranked.sort(key=lambda x: x[:2])
    return [entry[2] for entry in ranked[:k]]
