#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Find the shortest paths on dist graph """

# Libraries
from collections.abc import Callable
from heapq import heappush, heappop
from itertools import count

from tqdm import tqdm

from src.city.city import City
from src.city.line import Line

Graph = dict[str, dict[tuple[str, Line | None], int]]  # (to, line), None = virtual transfer (length = 0)
Path = list[tuple[str, Line | None]]
Edge = tuple[str, str, Line | None]


def get_path(parents: dict[str, tuple[str, Line | None] | None], station: str) -> Path:
    """ Get the shortest path for this station """
    assert station in parents, (station, parents)
    path: Path = []
    while True:
        parent = parents[station]
        if parent is None:
            return list(reversed(path))
        path.append(parent)
        station, _ = parent


def get_path_index(
    parents: dict[str, tuple[str, Line | None] | None], station: str, new_entry: tuple[str, Line | None] | None = None
) -> tuple[int, int]:
    """ Get the sorting index for a path """
    if new_entry is not None:
        parent2 = dict(parents.items())
        parent2[station] = new_entry
    else:
        parent2 = parents
    return path_index(get_path(parent2, station))


def path_index(path: Path) -> tuple[int, int]:
    """ Get the sorting index for a path """
    # Calculate total transfer
    total_transfer = 1
    for i in range(1, len(path)):
        prev, cur = path[i - 1][1], path[i][1]
        if cur is None or (prev is not None and prev.name != cur.name):
            total_transfer += 1
    return total_transfer, len(path)


def path_edges(path: Path, end_station: str) -> list[Edge]:
    """ Expand the compact path representation into line-aware directed edges """
    return [
        (station, end_station if i == len(path) - 1 else path[i + 1][0], line)
        for i, (station, line) in enumerate(path)
    ]


def edges_path(edges: list[Edge]) -> Path:
    """ Convert line-aware directed edges back to the compact path representation """
    return [(from_station, line) for from_station, _, line in edges]


def _edge_sort_key(edge: Edge) -> tuple[str, str, str, int]:
    """ Return a deterministic key without requiring Line objects to be orderable """
    from_station, to_station, line = edge
    return from_station, to_station, "" if line is None else line.name, -1 if line is None else line.index


def _path_sort_key(cost: int, path: Path, end_station: str, graph: Graph) -> tuple:
    """ Rank paths by metric, existing tie-breaks, then a stable edge key """
    edges = path_edges(path, end_station)
    distance = sum(graph[start][(end, line)] for start, end, line in edges)
    return cost, *path_index(path), distance, tuple(_edge_sort_key(edge) for edge in edges)


def _transfer_increment(previous_line: Line | None, line: Line | None, *, have_previous: bool) -> int:
    """ Mirror path_index's transfer counting for one appended edge """
    if not have_previous:
        return 0
    if line is None or (previous_line is not None and previous_line.name != line.name):
        return 1
    return 0


def _static_shortest_paths(
    graph: Graph, from_station: str, target_station: str | None = None, *,
    ignore_dists: bool = False, include_express: bool = True,
    journey_start: str | None = None, journey_end: str | None = None,
    exclude_stations: set[str] | None = None, exclude_edges: set[Edge] | None = None,
    initial_line: Line | None = None, have_initial_edge: bool = False, fare_mode: bool = False
) -> dict[str, tuple[int, Path]]:
    """ Search with incoming line state and rank ties by transfers then distance """
    if from_station not in graph or (target_station is not None and target_station not in graph):
        return {}
    excluded_stations = exclude_stations or set()
    excluded_edges = exclude_edges or set()
    if from_station in excluded_stations or target_station in excluded_stations:
        return {}
    journey_start = from_station if journey_start is None else journey_start
    journey_end = target_station if journey_end is None else journey_end

    # metric, transfers, edges, distance, canonical edge sequence, sequence, station,
    # incoming line, compact path
    sequence = count()
    initial_key = (0, 0, 0, 0, ())
    heap: list[tuple] = [(
        *initial_key, next(sequence), from_station, initial_line, False, []
    )]
    best: dict[tuple[str, Line | None, bool], tuple[int, int, int, int, tuple]] = {
        (from_station, initial_line, False): initial_key
    }

    results: dict[str, tuple[int, Path]] = {}
    invalid_endpoints: set[str] = set()
    while heap:
        dist, transfers, edge_count, distance, canonical, _, station, previous_line, pending_required, path = heappop(heap)
        state = (station, previous_line, pending_required)
        if best.get(state) != (dist, transfers, edge_count, distance, canonical):
            continue
        valid_end = not fare_mode or (previous_line is not None and not pending_required)
        if valid_end:
            results.setdefault(station, (dist, path))
        else:
            invalid_endpoints.add(station)
        if station == target_station and valid_end:
            return results

        for (to_station, line), edge_dist in graph.get(station, {}).items():
            edge = (station, to_station, line)
            if to_station in excluded_stations or edge in excluded_edges:
                continue
            if not fare_mode and journey_end is not None and line is not None and len(line.must_include) > 0 and not include_express and not (
                journey_start in line.must_include or journey_end in line.must_include
            ):
                continue

            new_pending = False
            if fare_mode:
                if edge_count == 0 and line is None:
                    continue
                if pending_required and line is not previous_line:
                    continue
                if to_station == from_station or any(s == to_station for s, _ in path):
                    continue
                if to_station == target_station and line is None:
                    continue
                if line is not None and line.must_include:
                    new_pending = (pending_required if line is previous_line else station not in line.must_include) and \
                        to_station not in line.must_include
                if to_station == target_station and new_pending:
                    continue

            new_dist = dist + (1 if ignore_dists else edge_dist)
            new_transfers = transfers + _transfer_increment(
                previous_line, line, have_previous=(have_initial_edge or edge_count > 0)
            )
            new_canonical = canonical + (_edge_sort_key(edge),)
            new_key = (new_dist, new_transfers, edge_count + 1, distance + edge_dist, new_canonical)
            new_state = (to_station, line, new_pending)
            if new_state in best and best[new_state] <= new_key:
                continue
            best[new_state] = new_key
            heappush(heap, (
                *new_key, next(sequence), to_station, line, new_pending, path + [(station, line)]
            ))

    if fare_mode and target_station is None:
        # A cheaper prefix may pass through a station where it cannot legally finish
        for destination in invalid_endpoints - {from_station}:
            candidate = _static_shortest_paths(
                graph, from_station, destination, ignore_dists=ignore_dists,
                include_express=include_express, fare_mode=True
            ).get(destination)
            if candidate is None:
                results.pop(destination, None)
            else:
                results[destination] = candidate
    return results


def targeted_shortest_path(
    graph: Graph, from_station: str, target_station: str, *,
    ignore_dists: bool = False, include_express: bool = True,
    journey_start: str | None = None, journey_end: str | None = None,
    exclude_stations: set[str] | None = None, exclude_edges: set[Edge] | None = None,
    initial_line: Line | None = None, have_initial_edge: bool = False
) -> tuple[int, Path] | None:
    """ Find one targeted shortest path with exclusions used by Yen's algorithm """
    return _static_shortest_paths(
        graph, from_station, target_station, ignore_dists=ignore_dists, include_express=include_express,
        journey_start=journey_start, journey_end=journey_end, exclude_stations=exclude_stations,
        exclude_edges=exclude_edges, initial_line=initial_line, have_initial_edge=have_initial_edge
    ).get(target_station)


def k_shortest_static_path(
    graph: Graph, from_station: str, target_station: str, k: int = 1, *,
    ignore_dists: bool = False, include_express: bool = True,
    progress_callback: Callable[[int, int], None] | None = None
) -> list[tuple[int, Path]]:
    """ Find up to k shortest loopless paths using Yen's algorithm """
    if k < 1:
        raise ValueError("k must be at least 1")

    first = targeted_shortest_path(
        graph, from_station, target_station,
        ignore_dists=ignore_dists, include_express=include_express,
        journey_start=from_station, journey_end=target_station
    )
    if first is None:
        return []

    accepted = [first]
    first_key = tuple(path_edges(first[1], target_station))
    generated_keys: set[tuple[Edge, ...]] = {first_key}
    candidates: list[tuple[tuple, int, int, Path]] = []
    sequence = count()
    if progress_callback is not None:
        progress_callback(1, k)

    while len(accepted) < k:
        previous_path = accepted[-1][1]
        previous_edges = path_edges(previous_path, target_station)
        previous_stations = [edge[0] for edge in previous_edges] + [target_station]

        for spur_index, spur_station in enumerate(previous_stations[:-1]):
            root_edges = previous_edges[:spur_index]
            root_stations = previous_stations[:spur_index]
            excluded_edges: set[Edge] = set()
            for _, accepted_path in accepted:
                accepted_edges = path_edges(accepted_path, target_station)
                if len(accepted_edges) > spur_index and accepted_edges[:spur_index] == root_edges:
                    excluded_edges.add(accepted_edges[spur_index])

            spur = targeted_shortest_path(
                graph, spur_station, target_station,
                ignore_dists=ignore_dists, include_express=include_express,
                journey_start=from_station, journey_end=target_station,
                exclude_stations=set(root_stations), exclude_edges=excluded_edges,
                initial_line=(None if len(root_edges) == 0 else root_edges[-1][2]),
                have_initial_edge=(len(root_edges) > 0)
            )
            if spur is None:
                continue

            combined_edges = root_edges + path_edges(spur[1], target_station)
            stations = [edge[0] for edge in combined_edges] + [target_station]
            if len(stations) != len(set(stations)):
                continue
            candidate_key = tuple(combined_edges)
            if candidate_key in generated_keys:
                continue
            generated_keys.add(candidate_key)
            candidate_path = edges_path(combined_edges)
            candidate_cost = sum(
                1 if ignore_dists else graph[start][(end, line)]
                for start, end, line in combined_edges
            )
            heappush(candidates, (
                _path_sort_key(candidate_cost, candidate_path, target_station, graph),
                next(sequence), candidate_cost, candidate_path
            ))

        if len(candidates) == 0:
            break
        _, _, candidate_cost, candidate_path = heappop(candidates)
        accepted.append((candidate_cost, candidate_path))
        if progress_callback is not None:
            progress_callback(len(accepted), k)

    return accepted


def shortest_path(
    graph: Graph, from_station: str, *,
    ignore_dists: bool = False, fare_mode: bool = False, include_express: bool = True, target_station: str | None = None
) -> dict[str, tuple[int, Path]]:
    """ Dijkstra's algorithm for the single-source shortest paths """
    results = _static_shortest_paths(
        graph, from_station, target_station, ignore_dists=ignore_dists, include_express=include_express,
        fare_mode=fare_mode
    )
    results.pop(from_station, None)
    return results


def all_shortest(city: City, graph: Graph, *, data_source: str = "station") -> dict[str, dict[str, tuple[int, Path]]]:
    """ Get all station's shortest path dict """
    path_dict: dict[str, dict[str, tuple[int, Path]]] = {}
    for start_station in (bar := tqdm(list(graph.keys()))):
        bar.set_description(f"Calculating {city.station_full_name(start_station)}")
        path_dict[start_station] = shortest_path(graph, start_station, ignore_dists=(data_source == "station"))
    return path_dict
