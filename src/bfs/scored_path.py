#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Timetable-event search for weighted, station-simple journeys. """

# Libraries
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from functools import partial
import heapq
from itertools import count
from math import ceil
from typing import Literal

from src.bfs.bfs import BFSOptions, BFSResult, Path, ScoreDetails, bfs, expand_path, get_result
from src.bfs.common import VTSpec
from src.city.city import City
from src.city.transfer import Transfer, TransferData, TransferSpec
from src.city.through_spec import ThroughSpec
from src.common.common import from_minutes, to_minutes, TimeSpec
from src.routing.through_train import ThroughTrain
from src.routing.train import Train

ScoreMode = Literal["recommended", "less_transfer"]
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


@dataclass(frozen=True, slots=True)
class Weights:
    """ Integer tenths of a minute per minute, change, or virtual transfer. """
    ride: int
    wait: int
    walk: int
    change: int
    virtual: int = 0


RECOMMENDED = Weights(10, 21, 25, 10, 5)
LESS_TRANSFER = Weights(10, 11, 15, 50, 20)
FASTEST = Weights(10, 10, 10, 0)


@dataclass(slots=True)
class Event:
    """ An arrival, departure, platform departure, or journey endpoint. """
    station: str
    minute: int
    kind: str
    train: Train | None = None


@dataclass(slots=True)
class Edge:
    """ A timed graph transition and its score, transfer, and path metadata. """

    target: int
    ride: int = 0
    wait: int = 0
    walk: int = 0
    change: int = 0
    action: str = ""
    virtual: VTSpec | None = None
    via: tuple[str, ...] = ()
    transfer: tuple[TransferData, bool] | None = None
    ready: int | None = None

    def score(self, weights: Weights) -> int:
        """ Return this transition's weighted cost in tenths of a minute. """
        return self.ride * weights.ride + self.wait * weights.wait + self.walk * weights.walk + \
            self.change * weights.change + (weights.virtual if self.action == "virtual" else 0)


def guardrail_minutes(fastest: int) -> int:
    """ Maximum allowed delay relative to the fastest journey. """
    return min(15, max(5, ceil(fastest * 0.2)))


def _transfer_starts(transfer: Transfer, spec: TransferSpec, day: date, minute: int, deadline: int) -> list[int]:
    """ Times at which the applicable transfer duration can change. """
    starts = {minute}
    special = transfer.special_time.get(spec)
    if special is not None:
        for group, start, end in special[1].time_intervals:
            if group is not None and not group.covers(day):
                continue
            if start is not None:
                starts.add(to_minutes(*start))
            if end is not None:
                starts.add(to_minutes(*end) + 1)
    return sorted(x for x in starts if minute <= x <= deadline)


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
                    next_platform = _first_platform(platforms, platform_times, key, event.minute)
                    if next_platform is not None:
                        self._edge(arrival_node, next_platform[1], wait=next_platform[0] - event.minute,
                                   change=1, ready=event.minute)
                    continue
                station_transfer = city.transfers.get(event.station)
                if station_transfer is not None:
                    transfer_spec = (arriving_train.line.name, arriving_train.direction, next_line, next_direction)
                    self._add_transfer(arrival_node, station_transfer, transfer_spec, key,
                                       platforms, platform_times, change=1)
            self._add_virtual_walks(arrival_node, (arriving_train.line.name, arriving_train.direction), True,
                                    frozenset({event.station}), virtual_by_station, platforms, platform_times)

        # A journey can begin by walking between separately named stations.
        self._add_virtual_walks(self.source, None, False, frozenset({start}),
                                virtual_by_station, platforms, platform_times)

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
                for walk_start, walk, data, special in self._transfer_options(transfer, transfer_spec, event.minute):
                    ready = walk_start + walk
                    if ready > self.deadline:
                        continue
                    walk_node = self._node(target, ready, "walk")
                    vt: VTSpec = (event.station, target, transfer_spec, data, special)
                    self._edge(source, walk_node, wait=walk_start - event.minute, walk=walk,
                               action="virtual", virtual=vt)
                    if target == self.end:
                        self._edge(walk_node, self.sink)
                        continue
                    key = (target, transfer_spec[2], transfer_spec[3])
                    if key in platforms:
                        platform = _first_platform(platforms, platform_times, key, ready)
                        if platform is not None:
                            self._edge(walk_node, platform[1], wait=platform[0] - ready,
                                       change=1 if had_train else 0, ready=ready)
                    self._add_virtual_walks(walk_node, transfer_spec[2:], had_train, visited | {target},
                                            virtual_by_station, platforms, platform_times)

    def _node(self, station: str, minute: int, kind: str, train: Train | None = None) -> int:
        """ Append an event and return its graph index. """
        index = len(self.events)
        self.events.append(Event(station, minute, kind, train))
        self.edges.append([])
        return index

    def _edge(self, source: int, target: int, **kwargs: object) -> None:
        """ Add a transition unless one of its time or change components is negative. """
        edge = Edge(target, **kwargs)  # type: ignore[arg-type]
        if min(edge.ride, edge.wait, edge.walk, edge.change) < 0:
            return
        self.edges[source].append(edge)

    def _continue(self, source: int, target: int, *, loop: bool) -> None:
        """ Connect consecutive segments of the same vehicle when their times are valid. """
        first, second = self.events[source], self.events[target]
        if second.minute >= first.minute:
            assert first.train is not None and second.train is not None
            self.continuations.add((id(first.train), id(second.train)))
            self._edge(source, target, ride=second.minute - first.minute,
                       action="loop" if loop else "through")

    def _transfer_options(self, transfer: Transfer, spec: TransferSpec, minute: int) -> list[tuple[int, int, TransferData, bool]]:
        """ List feasible transfer start times, walking durations, and underlying transfer data. """
        if spec not in transfer.transfer_time and spec not in transfer.special_time:
            return []
        options = []
        starts = (_transfer_starts(transfer, spec, self.day, minute, self.deadline)
                  if self.allow_transfer_shortcuts else [minute])
        for start in starts:
            cur_time, cur_day = from_minutes(start)
            try:
                data, special = transfer.get_transfer_time(
                    *spec, self.day, cur_time, cur_day, allow_transfer_shortcuts=self.allow_transfer_shortcuts
                )
            except (AssertionError, KeyError):
                # A transfer can exist only during its time-limited interval.
                continue
            walk = BFSOptions.process_edge(data[0], exclude_edge=self.exclude_edge)
            options.append((start, walk, data, special))
        return options

    def _add_transfer(self, source: int, transfer: Transfer, spec: TransferSpec, key: PlatformKey,
                      platforms: Platforms, platform_times: PlatformTimes, *, change: int) -> None:
        """ Connect an arrival to the first reachable departure for each transfer option. """
        event = self.events[source]
        for start, walk, data, special in self._transfer_options(transfer, spec, event.minute):
            result = _first_platform(platforms, platform_times, key, start + walk)
            if result is None:
                continue
            departure, target = result
            self._edge(source, target, wait=departure - event.minute - walk, walk=walk,
                       change=change, transfer=(data, special), ready=start + walk)


@dataclass(slots=True)
class Label:
    """ A search state with its visited stations, itinerary, and train-change history. """

    node: int
    visited: int
    cost: int
    restricted: bool
    signature: tuple[tuple[str, ...], ...]
    previous: int | None
    edge: Edge | None
    changes: int
    last_vehicle: int
    platform_ready: int
    segment: tuple[SegmentEntry, ...]
    change_history: tuple[ChangeToken, ...]
    walk_context: WalkContext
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
) -> tuple[Path, int, dict[int, tuple[TransferData, bool]], int, int]:
    """ Reconstruct the existing public Path representation and the true arrival minute. """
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
    waiting, walking = 0, 0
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
    return path, arrival, overrides, waiting, walking


def _simple_alternative(path: Path, end: str, *, complete: bool) -> bool:
    """ Check that replacing a train segment does not introduce a station revisit. """
    prefix = path
    if not complete and prefix and isinstance(prefix[-1][1], Train) and prefix[-1][0] == end:
        prefix = prefix[:-1]
    if not prefix:
        return True
    try:
        stations = [station for station, _ in expand_path(prefix, end, expand_all=True)] + [end]
    except (AssertionError, KeyError, ValueError):
        return False
    return len(stations) == len(set(stations))


def _same_physical_segment(
    first: Train, second: Train, replacement: Train, origin: str, change: str, end: str
) -> bool:
    """ Check whether a partial replacement visits precisely the same stations. """
    try:
        original = first.two_station_interval(origin, change, expand_all=True)
        if change != end:
            original += second.two_station_interval(change, end, expand_all=True)
        replacement_stations = replacement.two_station_interval(origin, end, expand_all=True)
    except (AssertionError, KeyError, ValueError):
        return False
    return original == replacement_stations


def _can_follow_suffix(
    graph: TimetableGraph, first: Train, path: Path, index: int, arrival: int, deadline: int
) -> bool:
    """ Whether the unchanged remainder can be taken after continuing on the first train. """
    if index == len(path):
        return arrival <= deadline
    station, following = path[index]
    if isinstance(following, Train):
        departure = to_minutes(*following.departure_time[station])
        if first.line.name == following.line.name or (id(first), id(following)) in graph.continuations:
            return arrival <= departure
        transfer = graph.city.transfers.get(station)
        if transfer is None:
            return False
        spec = (first.line.name, first.direction, following.line.name, following.direction)
        return any(start + walk <= departure for start, walk, _, _ in graph._transfer_options(transfer, spec, arrival))

    ready = arrival
    while index < len(path) and not isinstance(path[index][1], Train):
        virtual = path[index][1]
        assert not isinstance(virtual, Train)
        transfer = graph.city.virtual_transfers.get((virtual[0], virtual[1]))
        if transfer is None:
            return False
        options = graph._transfer_options(transfer, virtual[2], ready)
        if not options:
            return False
        ready = min(start + walk for start, walk, _, _ in options)
        index += 1
    if index == len(path):
        return ready <= deadline
    station, following = path[index]
    assert isinstance(following, Train)
    return ready <= to_minutes(*following.departure_time[station])


def _can_board_at_origin(
    graph: TimetableGraph, path: Path, index: int, train: Train, deadline: int
) -> bool:
    """ Check all applicable transfer times before boarding a replacement train. """
    station = path[index][0]
    departure = to_minutes(*train.departure_time[station])
    if index == 0:
        return graph.initial <= departure
    previous_index = index - 1
    while previous_index >= 0 and not isinstance(path[previous_index][1], Train):
        previous_index -= 1
    if previous_index < 0:
        arrival = graph.initial
        previous = train  # The initial virtual walks do not use an incoming train.
    else:
        previous_station, previous_entry = path[previous_index]
        assert isinstance(previous_entry, Train)
        previous = previous_entry
        next_station = path[previous_index + 1][0]
        arrival = to_minutes(*previous.arrival_time_after(previous_station, next_station))
    suffix = path[previous_index + 1:index] + [(station, train)]
    return _can_follow_suffix(graph, previous, suffix, 0, arrival, deadline)


def _necessary_same_line_changes(
    graph: TimetableGraph, path: Path, end: str, deadline: int, *, complete: bool
) -> bool:
    """ Reject avoidable same-line changes without disturbing the rest of the itinerary. """
    for index, (origin, first) in enumerate(path[:-1]):
        change_station, second = path[index + 1]
        if not isinstance(first, Train) or not isinstance(second, Train) or \
                first.line.name != second.line.name or \
                first is second or (id(first), id(second)) in graph.continuations:
            continue

        # Boarding the later train at the original station preserves the later train and its connections.
        for candidate in (second, second.loop_prev):
            if candidate is None or origin not in candidate.departure_time or origin in candidate.skip_stations:
                continue
            if not candidate.can_reach(origin, change_station) or \
                    not _can_board_at_origin(graph, path, index, candidate, deadline):
                continue
            next_station = end if index + 2 == len(path) else path[index + 2][0]
            if not candidate.can_reach(origin, next_station):
                continue
            if not complete and not _same_physical_segment(first, second, candidate, origin,
                                                            change_station, next_station):
                continue
            alternative = path[:index] + [(origin, candidate)] + path[index + 2:]
            if _simple_alternative(alternative, end, complete=complete):
                return False

        # The end of this line segment is not known until the next boarding or the destination.
        next_index = index + 2
        if next_index == len(path) and not complete:
            continue
        segment_end = end if next_index == len(path) else path[next_index][0]
        if not first.can_reach(origin, segment_end):
            continue
        if not complete and not _same_physical_segment(first, second, first, origin,
                                                        change_station, segment_end):
            continue
        alternative = path[:index] + [(origin, first)] + path[next_index:]
        if not _simple_alternative(alternative, end, complete=complete):
            continue
        arrival = to_minutes(*first.arrival_time_after(origin, segment_end))
        if complete and next_index == len(path):
            # Reaching the final destination faster alone does not justify a
            # same-line change when the original train reaches it directly.
            return False
        if _can_follow_suffix(graph, first, path, next_index, arrival, deadline):
            return False
        # If the first train reaches the segment end but misses the onward connection,
        # only a genuine rapid/local change is useful under the selected route policy.
        if first.is_express() == second.is_express():
            return False
    return True


def _lower_bounds(graph: TimetableGraph, weights: Weights, deadline: int) -> list[int]:
    """ Exact event-graph distances without station-revisit or express restrictions. """
    reverse: list[list[tuple[int, int]]] = [[] for _ in graph.events]
    for source, edges in enumerate(graph.edges):
        if graph.events[source].kind != "sink" and graph.events[source].minute > deadline:
            continue
        for edge in edges:
            target = graph.events[edge.target]
            if target.kind != "sink" and target.minute > deadline:
                continue
            reverse[edge.target].append((source, edge.score(weights)))
    infinity = 1 << 62
    distance = [infinity] * len(graph.events)
    distance[graph.sink] = 0
    queue = [(0, graph.sink)]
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
    graph: TimetableGraph, weights: Weights, deadline: int, k: int
) -> list[tuple[int, Path, int, dict[int, tuple[TransferData, bool]], int, int, int]]:
    """ Exact A* over event, visited-station set and, for K, itinerary prefix. """
    bounds = _lower_bounds(graph, weights, deadline)
    if bounds[graph.source] == 1 << 62:
        return []
    order = count()
    initial = Label(graph.source, graph.stations[graph.start], 0, False, (), None, None, 0, 0,
                    graph.initial, (), (), ())
    labels = [initial]
    queue: list[tuple[int, int, int, int, int, int]] = [
        (bounds[graph.source], 0, graph.initial, 0, next(order), 0)
    ]
    # A lower-scoring label with fewer visited stations can make every continuation of a dominated label.
    # For K, differing itinerary prefixes must remain separate to preserve distinct alternatives.
    # Physical train and entry context remain distinct until same-line changes are validated.
    fronts: dict[tuple, list[int]] = {
        (graph.source, False, 0, 0, (), (), (), ()): [0]
    }
    results: list[tuple[int, Path, int, dict[int, tuple[TransferData, bool]], int, int, int]] = []
    found: set[tuple[tuple[str, ...], ...]] = set()
    while queue and len(results) < k:
        _, _, _, _, _, index = heapq.heappop(queue)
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
            results.append((label.cost, path, arrival, overrides, label.changes, waiting, walking))
            continue
        for edge in graph.edges[label.node]:
            target = graph.events[edge.target]
            if target.kind != "sink" and target.minute > deadline:
                continue
            if bounds[edge.target] == 1 << 62:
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
            same_line = (step is not None and step[0] == "train" and bool(label.signature) and
                         label.signature[-1][0] == "train" and label.signature[-1][2] == step[2])
            same_direction = same_line and step is not None and label.signature[-1][3] == step[3]
            signature = label.signature if step is None or same_direction else label.signature + (step,)
            cost = label.cost + edge.score(weights)
            changes = label.changes + edge.change
            platform_ready = edge.ready if edge.ready is not None else label.platform_ready
            segment, change_history = label.segment, label.change_history
            walk_context = label.walk_context
            if edge.action == "virtual":
                assert edge.virtual is not None
                walk_context += ((edge.virtual[0], edge.virtual[1], *edge.virtual[2]),)
            if edge.action in ("board", "through"):
                assert target.train is not None
                ready = label.platform_ready if edge.action == "board" else target.minute
                previous_vehicle = (id(event.train) if edge.action == "through" and event.train is not None
                                    else label.last_vehicle)
                entry: SegmentEntry = (target.station, id(target.train), ready, previous_vehicle, walk_context)
                if same_line and edge.action == "board" and segment:
                    previous_station, previous_train, previous_ready, entry_vehicle, entry_walks = segment[-1]
                    change_history += ((previous_station, previous_train, target.station, id(target.train),
                                        previous_ready, entry_vehicle, entry_walks),)
                    segment += (entry,)
                elif same_line and edge.action == "through":
                    segment += (entry,)
                elif not same_line:
                    segment = (entry,)
                walk_context = ()
                platform_ready = 0
            key = (edge.target, restricted, last_vehicle, platform_ready if target.kind == "platform" else 0,
                   signature if k > 1 else (), segment, change_history, walk_context)
            front = fronts.setdefault(key, [])
            if any(labels[other].active and labels[other].cost <= cost and
                   labels[other].visited & visited == labels[other].visited for other in front):
                continue
            new_index = len(labels)
            labels.append(Label(edge.target, visited, cost, restricted, signature, index, edge, changes, last_vehicle,
                                platform_ready, segment, change_history, walk_context))
            if change_history and (edge.action in ("board", "through") or target.kind == "sink"):
                path, _, _, _, _ = _path(graph, labels, new_index)
                complete = target.kind == "sink"
                end = graph.end if complete else target.station
                if not _necessary_same_line_changes(graph, path, end, deadline, complete=complete):
                    labels[new_index].active = False
                    continue
            for other in front:
                old = labels[other]
                if old.active and cost <= old.cost and old.visited & visited == visited:
                    old.active = False
            front.append(new_index)
            heapq.heappush(queue, (cost + bounds[edge.target], cost, target.minute, changes, next(order), new_index))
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
    through: dict[ThroughSpec, list[ThroughTrain]], start: str, end: str, day: date,
    departure: TimeSpec, *, options: ScoredPathOptions
) -> list[tuple[BFSResult, Path]]:
    """ Return distinct station-simple itineraries ordered by their weighted timetable score.

    Only the current service day's trains are considered. The deadline is based on the
    fastest station-simple journey, plus the configured elapsed-time guardrail.
    """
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

    build_graph = partial(TimetableGraph, city, trains, through, start, end, day, initial,
                          virtual_transfers=options.virtual_transfers, exclude_edge=options.exclude_edge,
                          include_express=options.include_express,
                          allow_transfer_shortcuts=options.allow_transfer_shortcuts)

    graph = build_graph(deadline=upper)
    fastest = _search(graph, FASTEST, upper, 1)
    # The old BFS is only a hint. If its route was infeasible under this search's
    # stricter rules, rebuild far enough to establish a valid fastest journey.
    if not fastest and upper < end_of_service:
        upper = end_of_service
        graph = build_graph(deadline=upper)
        fastest = _search(graph, FASTEST, upper, 1)
    if not fastest:
        return []
    fastest_duration = fastest[0][2] - initial
    deadline = min(end_of_service, initial + fastest_duration + guardrail_minutes(fastest_duration))
    if deadline > upper:
        graph = build_graph(deadline=deadline)
    weights = RECOMMENDED if options.mode == "recommended" else LESS_TRANSFER
    found = _search(graph, weights, deadline, options.k)
    results = []
    for score, path, arrival, overrides, changes, waiting, walking in found:
        arr_time, arr_day = from_minutes(arrival)
        results.append((BFSResult(end, day, departure, (arr_time, arr_day),
                                  allow_transfer_shortcuts=options.allow_transfer_shortcuts,
                                  score_details=ScoreDetails(overrides, score / 10, changes, waiting, walking)), path))
    return results
