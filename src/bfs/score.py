#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Score concrete timetable journeys using the routing weights. """

# Libraries
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal

from src.bfs.avg_shortest_time import PathInfo
from src.bfs.bfs import BFSOptions
from src.city.through_spec import ThroughSpec
from src.city.transfer import Transfer, get_station_transfer_time
from src.common.common import diff_time_tuple, to_minutes
from src.routing.through_train import ThroughTrain
from src.routing.train import Train


ScoreMode = Literal["recommended", "less_transfer"]


@dataclass(frozen=True, slots=True)
class Weights:
    """ Integer tenths of a minute per minute or train change """

    ride: int
    wait: int
    walk: int
    change: int

    @property
    def virtual(self) -> int:
        """ Return the additional cost of a virtual walk in tenths of a minute """
        return self.change // 2

    def score(self, ride: int, waiting: int, walking: int, changes: int, virtual: int = 0) -> int:
        """ Return the weighted cost of these components in tenths of a minute. """
        return (
            ride * self.ride + waiting * self.wait + walking * self.walk +
            changes * self.change + virtual * self.virtual
        )


RECOMMENDED = Weights(10, 21, 25, 50)
FASTEST = Weights(10, 10, 10, 0)


def less_transfer_penalty(fastest_duration: int) -> int:
    """ Return the transfer penalty from the fastest available journey """
    if fastest_duration < 0:
        raise ValueError("fastest duration must not be negative")
    # clamp(ceil(fastest duration * 0.15), 5, 15)
    return min(15, max(5, (3 * fastest_duration + 19) // 20))


def less_transfer_weights(fastest_duration: int) -> Weights:
    """ Set the transfer cost from the fastest available journey, in minutes """
    return Weights(10, 11, 15, less_transfer_penalty(fastest_duration) * 10)


@dataclass(frozen=True, slots=True)
class ScoreBreakdown:
    """ Journey components used by both weighted routing modes, in minutes. """

    ride: int
    waiting: int
    walking: int
    changes: int
    virtual: int

    def tenths(self, weights: Weights) -> int:
        """ Compute the weighted score in tenths of a minute. """
        return weights.score(self.ride, self.waiting, self.walking, self.changes, self.virtual)

    def score(self, mode: ScoreMode, fastest_duration: int | None = None) -> float:
        """ Compute a mode's generalized score in minutes """
        if mode == "recommended":
            return self.tenths(RECOMMENDED) / 10
        if fastest_duration is None:
            raise ValueError("fastest duration is required for fewer-transfers scoring")
        return self.tenths(less_transfer_weights(fastest_duration)) / 10

    def tooltip(self, weights: Weights) -> str:
        """ Describe the contribution of each journey component. """
        parts = [
            ("Moving", self.ride, weights.ride),
            ("Waiting", self.waiting, weights.wait),
            ("Walking", self.walking, weights.walk),
            ("Transfers", self.changes, weights.change),
            ("Virtual transfers", self.virtual, weights.virtual),
        ]
        lines = [f"{name}: {amount} × {weight / 10:g} = {amount * weight / 10:.1f}"
                 for name, amount, weight in parts]
        return "\n".join(lines)


class ScoreCalculator:
    """ Compute and cache scores for the concrete journeys in an analysis. """

    def __init__(
        self, transfers: dict[str, Transfer], through: dict[ThroughSpec, list[ThroughTrain]]
    ) -> None:
        """ Index through-train continuations for repeated timetable comparisons. """
        self.transfers = transfers
        self.continuations: dict[tuple[Train, Train], list[ThroughSpec]] = {}
        for spec, services in through.items():
            for service in services:
                for first, second in zip(spec.spec, spec.spec[1:]):
                    pair = (service.trains[first[0].name], service.trains[second[0].name])
                    self.continuations.setdefault(pair, []).append(spec)
        self.cache: dict[int, tuple[PathInfo, ScoreBreakdown]] = {}

    def weights(self, info: PathInfo, mode: ScoreMode) -> Weights:
        """ Select weights using the journey's fastest-duration context """
        if mode == "recommended":
            return RECOMMENDED
        fastest = info[2].fastest_duration
        return less_transfer_weights(info[0] if fastest is None else fastest)

    def tenths(self, info: PathInfo, mode: ScoreMode) -> int:
        """ Score a concrete journey in integer tenths of a minute """
        return self.breakdown(info).tenths(self.weights(info, mode))

    def score(self, info: PathInfo, mode: ScoreMode) -> float:
        """ Score a concrete journey in generalized minutes """
        return self.tenths(info, mode) / 10

    def breakdown(self, info: PathInfo) -> ScoreBreakdown:
        """ Calculate the score components for the exact trains and walks in a path. """
        result = info[2]
        cached = self.cache.get(id(result))
        if cached is not None and cached[0] is info:
            return cached[1]
        path = info[1]
        virtual = sum(not isinstance(train, Train) for _, train in path)
        if result.scored_waiting is not None and result.scored_walking is not None and result.actual_changes is not None:
            waiting, walking, changes = result.scored_waiting, result.scored_walking, result.actual_changes
            ride = result.total_duration() - waiting - walking
        else:
            ride = walking = changes = 0
            exclude_edge = result.search_options is not None and result.search_options.exclude_edge
            previous: Train | None = None
            previous_arrival = 0
            previous_spec = None
            previous_day_shift = 0
            via_virtual = False
            cursor = to_minutes(result.initial_time, result.initial_day)
            for index, (station, train) in enumerate(path):
                if not isinstance(train, Train):
                    duration = BFSOptions.process_edge(train[3][0], exclude_edge=exclude_edge)
                    walking += duration
                    cursor += duration
                    via_virtual = True
                    continue
                departure = to_minutes(*train.departure_time[station])
                day_shift = 0
                while departure + day_shift < cursor:
                    day_shift += 24 * 60
                departure += day_shift
                continuation = False
                if previous is not None and not via_virtual:
                    query_date = result.start_date + timedelta(days=previous_day_shift // (24 * 60))
                    continuation = (previous == train or previous.loop_next == train or any(
                        spec.covers(query_date) for spec in self.continuations.get((previous, train), [])
                    ))
                if previous is not None:
                    if continuation:
                        ride += departure - previous_arrival
                    else:
                        changes += 1
                        if not via_virtual and previous.line.name != train.line.name:
                            assert previous_spec is not None
                            override = None if result.transfer_overrides is None else result.transfer_overrides.get(index - 1)
                            transfer = override if override is not None else get_station_transfer_time(
                                self.transfers, station, previous.line, previous.direction, train.line, train.direction,
                                result.start_date + timedelta(days=previous_day_shift // (24 * 60)), *previous_spec,
                                allow_transfer_shortcuts=result.allow_transfer_shortcuts
                            )
                            walking += BFSOptions.process_edge(transfer[0][0], exclude_edge=exclude_edge)
                end = result.station if index + 1 == len(path) else path[index + 1][0]
                arrival_spec = (
                    train.departure_time[station] if station == end
                    else train.arrival_time_after(station, end)
                )
                duration = diff_time_tuple(arrival_spec, train.departure_time[station])
                if duration < 0:
                    duration += 24 * 60
                ride += duration
                previous_arrival = departure + duration
                previous_spec = arrival_spec
                previous_day_shift = day_shift
                cursor = previous_arrival
                previous, via_virtual = train, False
            waiting = result.total_duration() - ride - walking
        breakdown = ScoreBreakdown(ride, waiting, walking, changes, virtual)
        self.cache[id(result)] = (info, breakdown)
        return breakdown
