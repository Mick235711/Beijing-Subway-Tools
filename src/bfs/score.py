#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Score concrete timetable journeys using the routing weights. """

# Libraries
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Literal

from src.city.through_spec import ThroughSpec
from src.city.transfer import Transfer, get_station_transfer_time, terminal_transfer_data
from src.common.common import TimeSpec, diff_time_tuple, to_minutes
from src.routing.through_train import ThroughTrain
from src.routing.train import Train

if TYPE_CHECKING:
    from src.bfs.avg_shortest_time import PathInfo
    from src.bfs.bfs import BFSResult, Path


ScoreMode = Literal["recommended", "less_transfer"]


@dataclass(frozen=True, slots=True)
class Weights:
    """ Extra walking and train-change costs in tenths of a minute """

    walk: int
    change: int

    @property
    def virtual(self) -> int:
        """ Return the additional cost of a virtual walk in tenths of a minute """
        return self.change // 2

    def score(self, ride: float, waiting: float, walking: float, changes: int, virtual: int = 0) -> float:
        """ Return the weighted cost of these components in tenths of a minute """
        return (
            (ride + waiting + walking) * 10 + walking * self.walk +
            changes * self.change + virtual * self.virtual
        )


def less_transfer_penalty(fastest_duration: int) -> int:
    """ Return the transfer penalty from the fastest available journey """
    if fastest_duration < 0:
        raise ValueError("fastest duration must not be negative")
    # clamp(ceil(fastest duration * 0.15), 5, 15)
    return min(15, max(5, (3 * fastest_duration + 19) // 20))


def score_weights(mode: ScoreMode, fastest_duration: int) -> Weights:
    """ Return the walking and transfer costs for a score mode """
    if mode == "recommended":
        return Weights(10, 50)
    return Weights(0, less_transfer_penalty(fastest_duration) * 10)


@dataclass(frozen=True, slots=True)
class ScoreBreakdown:
    """ Journey components used by both weighted routing modes, in minutes """

    ride: float
    waiting: float
    walking: float
    changes: int
    virtual: int

    def tenths(self, weights: Weights) -> float:
        """ Compute the weighted score in tenths of a minute """
        return weights.score(self.ride, self.waiting, self.walking, self.changes, self.virtual)

    def score(self, mode: ScoreMode, fastest_duration: int | None = None) -> float:
        """ Compute a mode's generalized score in minutes """
        if mode == "less_transfer" and fastest_duration is None:
            raise ValueError("fastest duration is required for fewer-transfers scoring")
        return self.tenths(score_weights(mode, fastest_duration or 0)) / 10

    def tooltip(self, weights: Weights) -> str:
        """ Describe the contribution of each journey component """
        parts = [
            ("Duration", self.ride + self.waiting + self.walking, 10),
            ("Walking", self.walking, weights.walk),
            ("Transfers", self.changes, weights.change),
            ("Virtual transfers", self.virtual, weights.virtual),
        ]
        lines = [f"{name}: {amount} × {weight / 10:g} = {amount * weight / 10:.1f}"
                 for name, amount, weight in parts]
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class _TrainLeg:
    """ Timing and connection details for one train in a concrete path. """

    departure: int
    day_shift: int
    continuation: bool
    transfer_walk: float
    arrival_spec: TimeSpec
    duration: int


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
        fastest = info[2].fastest_duration
        return score_weights(mode, info[0] if fastest is None else fastest)

    def tenths(self, info: PathInfo, mode: ScoreMode) -> float:
        """ Score a concrete journey in tenths of a minute """
        return self.breakdown(info).tenths(self.weights(info, mode))

    def score(self, info: PathInfo, mode: ScoreMode) -> float:
        """ Score a concrete journey in generalized minutes """
        return self.tenths(info, mode) / 10

    def _train_leg(
        self, result: BFSResult, path: Path, index: int, previous: Train | None,
        previous_spec: TimeSpec | None, previous_day_shift: int, via_virtual: bool, cursor: int
    ) -> _TrainLeg:
        """ Resolve one train's times, continuity, and station transfer walk. """
        station, train = path[index]
        assert isinstance(train, Train)
        departure = to_minutes(*train.departure_time[station])
        day_shift = 0
        while departure + day_shift < cursor:
            day_shift += 24 * 60
        departure += day_shift
        continuation = False
        transfer_walk = 0.0
        if previous is not None and not via_virtual:
            query_date = result.start_date + timedelta(days=previous_day_shift // (24 * 60))
            continuation = (previous == train or previous.loop_next == train or any(
                spec.covers(query_date) for spec in self.continuations.get((previous, train), [])
            ))
            if not continuation and previous.line.name != train.line.name:
                assert previous_spec is not None
                override = None if result.transfer_overrides is None else result.transfer_overrides.get(index - 1)
                transfer = override if override is not None else get_station_transfer_time(
                    self.transfers, station, previous.line, previous.direction, train.line, train.direction,
                    query_date, *previous_spec, allow_transfer_shortcuts=result.allow_transfer_shortcuts
                )
                transfer_walk = transfer[0][0]
        end = result.station if index + 1 == len(path) else path[index + 1][0]
        arrival_spec = train.departure_time[station] if station == end else train.arrival_time_after(station, end)
        duration = diff_time_tuple(arrival_spec, train.departure_time[station])
        if duration < 0:
            duration += 24 * 60
        return _TrainLeg(departure, day_shift, continuation, transfer_walk, arrival_spec, duration)

    def minimum_transfer_margin(self, result: BFSResult, path: Path) -> float:
        """ Minimum time after a transfer walk until boarding, excluding initial boarding. """
        from src.bfs.bfs import BFSOptions
        from src.bfs.same_line import transfer_options

        if result.minimum_margin is not None:
            return result.minimum_margin
        minimum = float('inf')
        previous: Train | None = None
        previous_spec = None
        previous_day_shift = 0
        cursor = to_minutes(result.initial_time, result.initial_day)
        via_virtual = False
        virtual_slack = 0.0
        for index, (_, train) in enumerate(path):
            if not isinstance(train, Train):
                walk = BFSOptions.process_edge(train[3][0], exclude_edge=False)
                network = result.search_network
                transfer = None if network is None else network.virtual_transfers.get((train[0], train[1]))
                if transfer is not None:
                    choices = transfer_options(
                        transfer, train[2], cursor, day=result.start_date, deadline=47 * 60 + 59,
                        allow_transfer_shortcuts=result.allow_transfer_shortcuts, exclude_edge=False
                    )
                    matching = [choice for choice in choices if choice[2] == train[3] and choice[3] == train[4]]
                    if matching:
                        cursor = min(start + duration for start, duration, _, _ in matching)
                    else:
                        cursor += walk
                else:
                    cursor += walk
                via_virtual = True
                virtual_slack = walk - train[3][0]
                continue
            leg = self._train_leg(result, path, index, previous, previous_spec, previous_day_shift, via_virtual, cursor)
            if previous is not None and not leg.continuation:
                minimum = min(minimum, leg.departure - cursor - leg.transfer_walk + virtual_slack)
            previous_spec, previous_day_shift = leg.arrival_spec, leg.day_shift
            cursor, previous, via_virtual = leg.departure + leg.duration, train, False
            virtual_slack = 0.0
        return minimum

    def breakdown(self, info: PathInfo, *, cache: bool = True) -> ScoreBreakdown:
        """ Calculate score components for the exact trains and walks in a path """
        from src.bfs.bfs import BFSOptions

        result = info[2]
        cached = self.cache.get(id(result)) if cache else None
        if cached is not None and cached[0] is info:
            return cached[1]
        path = info[1]
        virtual = sum(not isinstance(train, Train) for _, train in path)
        if result.scored_waiting is not None and result.scored_walking is not None and result.actual_changes is not None:
            waiting, walking, changes = result.scored_waiting, result.scored_walking, result.actual_changes
            ride = result.total_duration() - waiting - walking
        else:
            ride = changes = 0
            walking = 0.0
            previous: Train | None = None
            previous_arrival = 0
            previous_spec = None
            previous_day_shift = 0
            via_virtual = False
            cursor = to_minutes(result.initial_time, result.initial_day)
            for index, (_, train) in enumerate(path):
                if not isinstance(train, Train):
                    duration = BFSOptions.process_edge(train[3][0], exclude_edge=False)
                    walking += terminal_transfer_data(train[3])[0] if index == len(path) - 1 else train[3][0]
                    cursor += duration
                    via_virtual = True
                    continue
                leg = self._train_leg(
                    result, path, index, previous, previous_spec, previous_day_shift, via_virtual, cursor
                )
                if previous is not None:
                    if leg.continuation:
                        ride += leg.departure - previous_arrival
                    else:
                        changes += 1
                        walking += leg.transfer_walk
                ride += leg.duration
                previous_arrival = leg.departure + leg.duration
                previous_spec = leg.arrival_spec
                previous_day_shift = leg.day_shift
                cursor = previous_arrival
                previous, via_virtual = train, False
            walking += result.pending_walking
            waiting = result.total_duration() - ride - walking
        breakdown = ScoreBreakdown(ride, waiting, walking, changes, virtual)
        if cache:
            self.cache[id(result)] = (info, breakdown)
        return breakdown
