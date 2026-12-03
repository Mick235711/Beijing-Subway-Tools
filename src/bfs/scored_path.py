#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Timetable-event search for weighted, station-simple journeys. """

# Libraries
from __future__ import annotations

import heapq
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from functools import partial
from itertools import count
from math import ceil
from typing import Callable

from src.bfs.bfs import BFSOptions, BFSResult, Path, ScoreDetails, bfs, expand_path, get_result
from src.bfs.common import VTSpec
from src.bfs.same_line import SameLineContext, find_unnecessary_change, transfer_options
from src.bfs.score import ScoreMode, Weights, score_weights
from src.city.city import City
from src.city.through_spec import ThroughSpec
from src.city.transfer import Transfer, TransferData, TransferSpec, terminal_transfer_data
from src.common.common import from_minutes, to_minutes, TimeSpec
from src.routing.through_train import ThroughTrain
from src.routing.train import Train

WalkContext = tuple[tuple[str, ...], ...]
SegmentEntry = tuple[str, int, int, int, WalkContext]
ChangeToken = tuple[str, int, str, int, int, int, WalkContext]
PlatformKey = tuple[str, str, str]
Platforms = dict[PlatformKey, list[tuple[int, int]]]
PlatformTimes = dict[PlatformKey, list[int]]


@dataclass(frozen=True, slots=True)
class ScoredPathOptions:
    """ Ranking and routing options for a weighted timetable search. """

    k: int
    mode: ScoreMode
    virtual_transfers: bool = True
    exclude_edge: bool = False
    include_express: bool = False
    allow_transfer_shortcuts: bool = True


@dataclass(slots=True)
class Event:
    """ An arrival, departure, platform departure, or journey endpoint. """
    station: str
    minute: int
    kind: str
    train: Train | None = None


@dataclass(slots=True)
class Edge:
    """ A timed graph transition and its score, transfer, and path metadata """

    target: int
    ride: int = 0
    wait: float = 0.0
    walk: float = 0.0
    change: int = 0
    action: str = ""
    virtual: VTSpec | None = None
    via: tuple[str, ...] = ()
    transfer: tuple[TransferData, bool] | None = None
    ready: int | None = None
    margin_ready: float | None = None
    stations: int = 0
    distance: int = 0

    def score(self, weights: Weights) -> float:
        """ Return this transition's weighted cost in tenths of a minute """
        return weights.score(self.ride, self.wait, self.walk, self.change, int(self.action == "virtual"))


def guardrail_minutes(fastest: int) -> int:
    """ Maximum allowed delay relative to the fastest journey. """
    return min(20, max(5, ceil(fastest * 0.2)))


def _first_platform(
    platforms: Platforms, platform_times: PlatformTimes, key: PlatformKey, minute: int
) -> tuple[int, int] | None:
    """ Find the first departure on a line and direction at or after a given minute. """
    pos = bisect_left(platform_times[key], minute)
    return platforms[key][pos] if pos < len(platforms[key]) else None


class TimetableGraph:
    """ A finite, directed event graph for one query's service day and time window. """

    def __init__(
        self, city: City, trains: dict[str, dict[str, dict[str, list[Train]]]],
        through: dict[ThroughSpec, list[ThroughTrain]], start: str, end: str, day: date,
        initial: int, deadline: int, *, virtual_transfers: bool, exclude_edge: bool,
        include_express: bool, allow_transfer_shortcuts: bool
    ) -> None:
        """ Build the query's train events, connections, and permitted walking transitions. """
        self.city, self.start, self.end = city, start, end
        self.day, self.initial, self.deadline = day, initial, deadline
        self.exclude_edge, self.include_express = exclude_edge, include_express
        self.allow_transfer_shortcuts = allow_transfer_shortcuts
        self.events: list[Event] = []
        self.edges: list[list[Edge]] = []
        self.continuations: set[tuple[int, int]] = set()
        self.stations = {name: 1 << i for i, name in enumerate(city.station_lines)}
        self.source = self._node(start, initial, "source")
        self.sink = self._node(end, deadline, "sink")
        platforms: Platforms = defaultdict(list)
        train_nodes: dict[int, list[tuple[str, int, int]]] = {}
        train_objects: dict[int, Train] = {}
        arrivals: list[int] = []

        for line_name, directions in trains.items():
            line = city.lines[line_name]
            for direction, groups in directions.items():
                for group, group_trains in groups.items():
                    if not line.date_groups[group].covers(day):
                        continue
                    for train in group_trains:
                        train_id = id(train)
                        train_objects[train_id] = train
                        nodes: list[tuple[str, int, int]] = []
                        previous: tuple[int, int, int] | None = None
                        station_positions = {station: i for i, station in enumerate(train.stations)}
                        for station, arrival_spec in train.arrival_time.items():
                            arrival = to_minutes(*arrival_spec)
                            departure = to_minutes(*train.departure_time[station])
                            if arrival > deadline:
                                break
                            if departure < initial:
                                previous = None
                                continue
                            arrival_node = self._node(station, arrival, "arrival", train)
                            departure_node = self._node(station, departure, "departure", train)
                            nodes.append((station, arrival_node, departure_node))
                            self._edge(arrival_node, departure_node, ride=departure - arrival)
                            if previous is not None:
                                position = station_positions[station]
                                via = tuple(train.stations[previous[2] + 1:position])
                                self._edge(previous[0], arrival_node, ride=arrival - previous[1], via=via)
                            previous = departure_node, departure, station_positions[station]
                            if station in train.skip_stations:
                                continue
                            arrivals.append(arrival_node)
                            if initial <= departure <= deadline:
                                platform = self._node(station, departure, "platform", train)
                                platforms[(station, line_name, direction)].append((departure, platform))
                                self._edge(platform, departure_node, action="board")
                        train_nodes[train_id] = nodes

        # A loop continuation is the same vehicle even when its next segment is another Train object.
        for train_id, nodes in train_nodes.items():
            train = train_objects[train_id]
            if not nodes or train.loop_next is None or nodes[-1][0] != next(reversed(train.departure_time)):
                continue
            following = train_nodes.get(id(train.loop_next), [])
            if following and following[0][0] == next(iter(train.loop_next.arrival_time)):
                self._continue(nodes[-1][2], following[0][1], loop=True)

        # Through services may change line without the passenger changing vehicle.
        for through_spec, services in through.items():
            if not through_spec.covers(day):
                continue
            for service in services:
                for first_leg, second_leg in zip(through_spec.spec, through_spec.spec[1:]):
                    left = train_nodes.get(id(service.trains[first_leg[0].name]), [])
                    right = train_nodes.get(id(service.trains[second_leg[0].name]), [])
                    left_train, right_train = service.trains[first_leg[0].name], service.trains[second_leg[0].name]
                    if left and right and left[-1][0] == next(reversed(left_train.departure_time)) and \
                            right[0][0] == next(iter(right_train.arrival_time)) and left[-1][0] == right[0][0]:
                        self._continue(left[-1][2], right[0][1], loop=False)

        platform_times: PlatformTimes = {}
        by_station: dict[str, list[PlatformKey]] = defaultdict(list)
        for key, departures in platforms.items():
            departures.sort()
            platform_times[key] = [item[0] for item in departures]
            by_station[key[0]].append(key)
            for (first_time, first_node), (second_time, second_node) in zip(departures, departures[1:]):
                self._edge(first_node, second_node, wait=second_time - first_time)

        for key in by_station[start]:
            initial_platform = _first_platform(platforms, platform_times, key, initial)
            if initial_platform is not None:
                self._edge(self.source, initial_platform[1], wait=initial_platform[0] - initial, ready=initial)

        virtual_by_station: dict[str, list[tuple[str, Transfer]]] = defaultdict(list)
        if virtual_transfers:
            for (station, target), transfer in city.virtual_transfers.items():
                virtual_by_station[station].append((target, transfer))

        for arrival_node in arrivals:
            event = self.events[arrival_node]
            arriving_train = event.train
            assert arriving_train is not None
            if event.station == end:
                self._edge(arrival_node, self.sink)
            for key in by_station[event.station]:
                _, next_line, next_direction = key
                if arriving_train.line.name == next_line:
                    next_platform = _first_platform(platforms, platform_times, key, event.minute + int(exclude_edge))
                    if next_platform is not None:
                        self._edge(
                            arrival_node, next_platform[1],
                            wait=next_platform[0] - event.minute, change=1, ready=event.minute
                        )
                    continue
                station_transfer = city.transfers.get(event.station)
                if station_transfer is not None:
                    transfer_spec = (arriving_train.line.name, arriving_train.direction, next_line, next_direction)
                    self._add_transfer(
                        arrival_node, station_transfer, transfer_spec, key,
                        platforms, platform_times, change=1
                    )
            self._add_virtual_walks(
                arrival_node, (arriving_train.line.name, arriving_train.direction), True,
                frozenset({event.station}), virtual_by_station, platforms, platform_times
            )

        # A journey can begin by walking between separately named stations.
        self._add_virtual_walks(
            self.source, None, False, frozenset({start}),
            virtual_by_station, platforms, platform_times
        )

    def _add_virtual_walks(
        self, source: int, incoming: tuple[str, str] | None, had_train: bool, visited: frozenset[str],
        virtual_by_station: dict[str, list[tuple[str, Transfer]]], platforms: Platforms,
        platform_times: PlatformTimes
    ) -> None:
        """ Add compatible virtual walks and onward boardings without revisiting a walk station. """
        event = self.events[source]
        for target, transfer in virtual_by_station.get(event.station, []):
            if target in visited:
                continue
            for transfer_spec in sorted(transfer.transfer_time.keys() | transfer.special_time.keys()):
                if incoming is not None and transfer_spec[:2] != incoming:
                    continue
                for walk_start, duration, data, special in self._transfer_options(transfer, transfer_spec, event.minute):
                    rounded_walk = duration - int(self.exclude_edge)
                    if target == self.end:
                        data = terminal_transfer_data(data)
                    walk = data[0]
                    ready = walk_start + rounded_walk
                    if ready > self.deadline:
                        continue
                    walk_node = self._node(target, ready, "walk")

                    vt: VTSpec = (event.station, target, transfer_spec, data, special)
                    self._edge(
                        source, walk_node, wait=ready - event.minute - walk, walk=walk,
                        action="virtual", virtual=vt
                    )
                    if target == self.end:
                        self._edge(walk_node, self.sink)
                        continue

                    key = (target, transfer_spec[2], transfer_spec[3])
                    if key in platforms:
                        platform = _first_platform(platforms, platform_times, key, ready + int(self.exclude_edge))
                        if platform is not None:
                            self._edge(
                                walk_node, platform[1], wait=platform[0] - ready,
                                change=1 if had_train else 0, ready=ready, margin_ready=walk_start + walk
                            )
                    self._add_virtual_walks(
                        walk_node, transfer_spec[2:], had_train, visited | {target},
                        virtual_by_station, platforms, platform_times
                    )

    def _node(self, station: str, minute: int, kind: str, train: Train | None = None) -> int:
        """ Append an event and return its graph index. """
        index = len(self.events)
        self.events.append(Event(station, minute, kind, train))
        self.edges.append([])
        return index

    def _edge(self, source: int, target: int, **kwargs: object) -> None:
        """ Add a transition unless a time or change component is negative """
        edge = Edge(target, **kwargs)  # type: ignore[arg-type]
        if min(edge.ride, edge.wait, edge.walk, edge.change) < 0:
            return

        first, second = self.events[source], self.events[target]
        if first.kind == "departure" and second.kind == "arrival" and first.station != second.station:
            assert first.train is not None
            edge.stations = 1
            edge.distance = first.train.two_station_dist(first.station, second.station)
        elif edge.action == "virtual":
            edge.stations = 1
        self.edges[source].append(edge)

    def _continue(self, source: int, target: int, *, loop: bool) -> None:
        """ Connect consecutive segments of the same vehicle when their times are valid. """
        first, second = self.events[source], self.events[target]
        if second.minute >= first.minute:
            assert first.train is not None and second.train is not None
            self.continuations.add((id(first.train), id(second.train)))
            self._edge(
                source, target, ride=second.minute - first.minute,
                action="loop" if loop else "through"
            )

    def _transfer_options(self, transfer: Transfer, spec: TransferSpec, minute: int) -> list[tuple[int, int, TransferData, bool]]:
        """ List feasible transfer start times and walking durations. """
        return transfer_options(
            transfer, spec, minute, day=self.day, deadline=self.deadline,
            allow_transfer_shortcuts=self.allow_transfer_shortcuts, exclude_edge=self.exclude_edge
        )

    def _add_transfer(
        self, source: int, transfer: Transfer, spec: TransferSpec, key: PlatformKey,
        platforms: Platforms, platform_times: PlatformTimes, *, change: int
    ) -> None:
        """ Connect an arrival to the first reachable departure for each transfer option. """
        event = self.events[source]
        for start, duration, data, special in self._transfer_options(transfer, spec, event.minute):
            walk = data[0]
            result = _first_platform(platforms, platform_times, key, start + duration)
            if result is None:
                continue
            departure, target = result
            self._edge(
                source, target, wait=departure - event.minute - walk, walk=walk,
                change=change, transfer=(data, special), ready=start + duration, margin_ready=start + walk
            )


@dataclass(slots=True)
class Label:
    """ A search state with its visited stations, itinerary, and train-change history """

    node: int
    visited: int
    cost: float
    restricted: bool
    signature: tuple[tuple[str, ...], ...]
    previous: int | None
    edge: Edge | None
    changes: int
    last_vehicle: int
    platform_ready: int
    margin_ready: float
    segment: tuple[SegmentEntry, ...]
    change_history: tuple[ChangeToken, ...]
    walk_context: WalkContext
    # duration, 2x weighted transfers, walking, negative minimum margin, stations, distance.
    rank: tuple[float, int, float, float, int, int]
    active: bool = True


def _signature_step(graph: TimetableGraph, edge: Edge) -> tuple[str, ...] | None:
    """ Describe a boarding or virtual walk for distinct-itinerary comparisons. """
    event = graph.events[edge.target]
    if edge.action in ("board", "through"):
        assert event.train is not None
        return "train", event.station, event.train.line.name, event.train.direction
    if edge.action == "virtual":
        assert edge.virtual is not None
        return "virtual", edge.virtual[0], edge.virtual[1]
    return None


def _path(
    graph: TimetableGraph, labels: list[Label], index: int
) -> tuple[Path, int, dict[int, tuple[TransferData, bool]], float, float]:
    """ Reconstruct the public Path representation and the true arrival minute """
    actions: list[tuple[int, Edge]] = []
    while labels[index].previous is not None:
        label = labels[index]
        assert label.edge is not None and label.previous is not None
        previous = labels[label.previous]
        actions.append((previous.node, label.edge))
        index = label.previous
    actions.reverse()

    path: Path = []
    overrides: dict[int, tuple[TransferData, bool]] = {}
    pending: tuple[TransferData, bool] | None = None
    waiting, walking = 0.0, 0.0
    arrival = graph.initial
    for source, edge in actions:
        waiting += edge.wait
        walking += edge.walk
        event = graph.events[edge.target]
        if event.kind != "sink":
            arrival = event.minute
        if edge.transfer is not None:
            pending = edge.transfer
        if edge.action in ("board", "through"):
            assert event.train is not None
            if pending is not None and path:
                overrides[len(path) - 1] = pending
            pending = None
            path.append((event.station, event.train))
        elif edge.action == "virtual":
            assert edge.virtual is not None
            pending = None
            path.append((graph.events[source].station, edge.virtual))

    if len(path) > 1 and isinstance(path[-1][1], Train) and path[-1][0] == graph.end:
        path.pop()
    return path, arrival, overrides, waiting, walking


def _lower_bounds(graph: TimetableGraph, weights: Weights, deadline: int) -> list[float]:
    """ Exact event-graph distances without station-revisit or express restrictions. """
    reverse: list[list[tuple[int, float]]] = [[] for _ in graph.events]
    for source, edges in enumerate(graph.edges):
        if graph.events[source].kind != "sink" and graph.events[source].minute > deadline:
            continue
        for edge in edges:
            target = graph.events[edge.target]
            if target.kind != "sink" and target.minute > deadline:
                continue
            reverse[edge.target].append((source, edge.score(weights)))

    infinity = 1 << 62
    distance: list[float] = [infinity] * len(graph.events)
    distance[graph.sink] = 0
    queue: list[tuple[float, int]] = [(0, graph.sink)]
    while queue:
        cost, node = heapq.heappop(queue)
        if cost != distance[node]:
            continue
        for previous, edge_cost in reverse[node]:
            new_cost = cost + edge_cost
            if new_cost < distance[previous]:
                distance[previous] = new_cost
                heapq.heappush(queue, (new_cost, previous))
    return distance


def _search(
    graph: TimetableGraph, weights: Weights, deadline: int, k: int,
    *, progress_callback: Callable[[int, int], None] | None = None
) -> list[tuple[float, Path, int, dict[int, tuple[TransferData, bool]], int, float, float, float]]:
    """ Search event, visited-station set and, for K, itinerary prefix """
    checks = SameLineContext(
        graph.initial, deadline, graph.city.transfers, graph.city.virtual_transfers,
        graph._transfer_options, graph.continuations, boarding_margin=int(graph.exclude_edge)
    )
    bounds = _lower_bounds(graph, weights, deadline)
    if bounds[graph.source] == 1 << 62:
        return []
    order = count()
    initial = Label(
        graph.source, graph.stations[graph.start], 0, False, (), None, None, 0, 0,
        graph.initial, graph.initial, (), (), (), (0, 0, 0, float('-inf'), 0, 0)
    )
    labels = [initial]
    queue: list[tuple[float, tuple[float, int, float, float, int, int], float, int, int]] = [
        (bounds[graph.source], initial.rank, 0, next(order), 0)
    ]

    # A lower-scoring label with fewer visited stations can make every continuation of a dominated label.
    # For K, differing itinerary prefixes must remain separate to preserve distinct alternatives.
    # Physical train and entry context remain distinct until same-line changes are validated.
    fronts: dict[tuple, list[int]] = {
        (graph.source, False, 0, 0, (), (), (), (), float('-inf'), graph.initial): [0]
    }
    results: list[tuple[float, Path, int, dict[int, tuple[TransferData, bool]], int, float, float, float]] = []
    found: set[tuple[tuple[str, ...], ...]] = set()
    while queue and len(results) < k:
        *_, index = heapq.heappop(queue)
        label = labels[index]
        if not label.active:
            continue
        event = graph.events[label.node]
        if event.kind == "sink":
            if label.signature in found:
                continue
            path, arrival, overrides, waiting, walking = _path(graph, labels, index)
            if not path or arrival > deadline:
                continue
            found.add(label.signature)
            results.append((label.cost, path, arrival, overrides, label.changes, waiting, walking, -label.rank[3]))
            if progress_callback is not None:
                progress_callback(len(results), k)
            continue

        for edge in graph.edges[label.node]:
            target = graph.events[edge.target]
            if target.kind != "sink" and target.minute > deadline:
                continue
            if bounds[edge.target] == 1 << 62:
                continue

            # A continuation at the destination cannot improve an already completed journey.
            if event.station == graph.end and target.station == graph.end and edge.action in ("through", "loop"):
                continue
            # A through segment with no riding cannot be used to board another service.
            if event.kind == "arrival" and label.segment and label.segment[-1][0] == event.station and (
                target.kind == "platform" or edge.action == "virtual"
            ):
                continue
            if label.restricted and (edge.action == "virtual" or target.kind in ("platform", "sink", "end")):
                continue

            last_vehicle = label.last_vehicle
            if (target.kind == "platform" or edge.action == "virtual") and event.kind == "arrival":
                assert event.train is not None
                last_vehicle = id(event.train)
            if edge.action == "board":
                assert target.train is not None
                next_vehicle = id(target.train)
                if last_vehicle == next_vehicle or (last_vehicle, next_vehicle) in graph.continuations:
                    continue
                last_vehicle = 0
            restricted = label.restricted
            if edge.action in ("board", "through"):
                assert target.train is not None
                must = target.train.line.must_include
                if not graph.include_express and must and target.station not in must:
                    restricted = True
            if target.kind == "arrival" and target.train is not None and \
                    target.station in target.train.line.must_include and target.station not in target.train.skip_stations:
                restricted = False

            visited = label.visited
            stations = edge.via
            if target.station != event.station and target.kind != "sink":
                stations += (target.station,)
            for station in stations:
                station_bit = graph.stations[station]
                if visited & station_bit:
                    break
                visited |= station_bit
            else:
                station = None
            if station is not None:
                continue
            step = _signature_step(graph, edge)

            same_line = (
                step is not None and step[0] == "train" and bool(label.signature) and
                label.signature[-1][0] == "train" and label.signature[-1][2] == step[2]
            )
            same_direction = same_line and step is not None and label.signature[-1][3] == step[3]
            signature = label.signature if step is None or same_direction else label.signature + (step,)
            cost = label.cost + edge.score(weights)
            changes = label.changes + edge.change
            duration, weighted, walking, margin, station_count, distance = label.rank
            if edge.action == "board" and label.segment:
                margin = max(margin, -(target.minute - label.margin_ready))
            rank = (
                duration + edge.ride + edge.wait + edge.walk,
                weighted + 2 * edge.change + int(edge.action == "virtual"),
                walking + edge.walk, margin,
                station_count + edge.stations, distance + edge.distance
            )
            platform_ready = edge.ready if edge.ready is not None else label.platform_ready
            margin_ready = (
                edge.margin_ready if edge.margin_ready is not None else
                edge.ready if edge.ready is not None else label.margin_ready
            )
            segment, change_history = label.segment, label.change_history
            walk_context = label.walk_context

            if edge.action == "virtual":
                assert edge.virtual is not None
                walk_context += ((edge.virtual[0], edge.virtual[1], *edge.virtual[2]),)
            if edge.action in ("board", "through"):
                assert target.train is not None
                ready = label.platform_ready if edge.action == "board" else target.minute
                previous_vehicle = (
                    id(event.train) if edge.action == "through" and event.train is not None
                    else label.last_vehicle
                )
                entry: SegmentEntry = (target.station, id(target.train), ready, previous_vehicle, walk_context)
                if same_line and edge.action == "board" and segment:
                    previous_station, previous_train, previous_ready, entry_vehicle, entry_walks = segment[-1]
                    change_history += ((
                            previous_station, previous_train, target.station, id(target.train),
                            previous_ready, entry_vehicle, entry_walks
                    ),)
                    segment += (entry,)
                elif same_line and edge.action == "through":
                    segment += (entry,)
                elif not same_line:
                    segment = (entry,)
                walk_context = ()
                platform_ready = 0
                margin_ready = 0

            # Keep different minimum margins separate
            key = (
                edge.target, restricted, last_vehicle, platform_ready if target.kind == "platform" else 0,
                signature if k > 1 else (), segment, change_history, walk_context, margin, margin_ready
            )
            front = fronts.setdefault(key, [])
            if any(
                labels[other].active and (labels[other].cost, labels[other].rank) <= (cost, rank) and
                labels[other].visited & visited == labels[other].visited for other in front
            ):
                continue
            new_index = len(labels)
            labels.append(Label(
                edge.target, visited, cost, restricted, signature, index, edge, changes, last_vehicle,
                platform_ready, margin_ready, segment, change_history, walk_context, rank
            ))
            if change_history and (edge.action in ("board", "through") or target.kind == "sink"):
                path, *_ = _path(graph, labels, new_index)
                complete = target.kind == "sink"
                end = graph.end if complete else target.station
                if find_unnecessary_change(checks, path, end, complete=complete) is not None:
                    labels[new_index].active = False
                    continue
            for other in front:
                old = labels[other]
                if old.active and (cost, rank) <= (old.cost, old.rank) and old.visited & visited == visited:
                    old.active = False
            front.append(new_index)
            heapq.heappush(queue, (cost + bounds[edge.target], rank, cost, next(order), new_index))
    return results


def _last_service_minute(
    city: City, trains: dict[str, dict[str, dict[str, list[Train]]]], day: date, initial: int,
    *, virtual_transfers: bool
) -> int:
    """ Bound the service-day search window, allowing for walks after the last train. """
    minutes = [
        to_minutes(*spec)
        for line_name, directions in trains.items()
        for groups in directions.values()
        for group, group_trains in groups.items()
        if city.lines[line_name].date_groups[group].covers(day)
        for train in group_trains
        for spec in (*train.arrival_time.values(), *train.departure_time.values())
    ]
    last = max(minutes, default=initial)
    if virtual_transfers:
        # A journey can end with a walk after the last train, including after a shortcut opens.
        starts = [initial, last]
        longest = 0
        for transfer in city.virtual_transfers.values():
            for data in transfer.transfer_time.values():
                longest = max(longest, ceil(data[0]))
            for data, interval in transfer.special_time.values():
                longest = max(longest, ceil(data[0]))
                for group, start, _ in interval.time_intervals:
                    if start is not None and (group is None or group.covers(day)):
                        starts.append(to_minutes(*start))
        last = max(last, max(starts) + longest * len(city.virtual_transfers))
    return min(last, 47 * 60 + 59)


def scored_paths(
    city: City, trains: dict[str, dict[str, dict[str, list[Train]]]],
    through: dict[ThroughSpec, list[ThroughTrain]], start: str, end: str, day: date, departure: TimeSpec,
    *, options: ScoredPathOptions, progress_callback: Callable[[int, int], None] | None = None
) -> list[tuple[BFSResult, Path]]:
    """ Return distinct station-simple itineraries ordered by their weighted timetable score """
    if options.k < 1:
        raise ValueError("k must be at least 1")
    if options.mode not in ("recommended", "less_transfer"):
        raise ValueError(f"Unknown score mode: {options.mode}")
    start_time, start_day = departure
    initial = to_minutes(*departure)
    end_of_service = _last_service_minute(city, trains, day, initial, virtual_transfers=options.virtual_transfers)
    if start not in city.station_lines or end not in city.station_lines or initial > end_of_service:
        return []
    virtual = city.virtual_transfers if options.virtual_transfers else {}

    # Existing time mode supplies a tentative window, never the final optimum.
    # The event search below verifies it and expands the window when necessary.
    upper = end_of_service
    try:
        baseline = bfs(city.lines, trains, through, city.transfers, virtual, options=BFSOptions(
            start, day, (start_time, start_day), exclude_edge=options.exclude_edge,
            include_express=options.include_express, allow_transfer_shortcuts=options.allow_transfer_shortcuts
        ))
        fastest_existing = get_result(baseline, end, city.transfers, through)
        if fastest_existing is not None:
            result = fastest_existing[1]
            candidate = result.shortest_path(baseline)
            trace = [station for station, _ in expand_path(candidate, end, expand_all=True)] + [end]
            if len(trace) == len(set(trace)):
                duration = result.total_duration()
                upper = min(upper, initial + duration + guardrail_minutes(duration))
    except (AssertionError, KeyError, ValueError):
        pass

    build_graph = partial(
        TimetableGraph, city, trains, through, start, end, day, initial,
        virtual_transfers=options.virtual_transfers, exclude_edge=options.exclude_edge,
        include_express=options.include_express,
        allow_transfer_shortcuts=options.allow_transfer_shortcuts
    )

    graph = build_graph(deadline=upper)
    fastest = _search(graph, Weights(0, 0), upper, 1)
    # The old BFS is only a hint. If its route was infeasible under this search's
    # stricter rules, rebuild far enough to establish a valid fastest journey.
    if not fastest and upper < end_of_service:
        upper = end_of_service
        graph = build_graph(deadline=upper)
        fastest = _search(graph, Weights(0, 0), upper, 1)
    if not fastest:
        return []
    fastest_duration = fastest[0][2] - initial
    deadline = min(end_of_service, initial + fastest_duration + guardrail_minutes(fastest_duration))
    if deadline > upper:
        graph = build_graph(deadline=deadline)
    weights = score_weights(options.mode, fastest_duration)
    found = _search(graph, weights, deadline, options.k, progress_callback=progress_callback)
    results = []
    for score, path, arrival, overrides, changes, waiting, walking, minimum_margin in found:
        arr_time, arr_day = from_minutes(arrival)
        results.append((BFSResult(
            end, day, departure, (arr_time, arr_day),
            allow_transfer_shortcuts=options.allow_transfer_shortcuts,
            score_details=ScoreDetails(overrides, score / 10, changes, waiting, walking, fastest_duration, minimum_margin)
        ), path))
    return results
