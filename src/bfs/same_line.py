#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Shared feasibility checks for removing same-line train changes. """

# Libraries
from dataclasses import dataclass
from datetime import date
from typing import Callable

from src.bfs.common import Path
from src.city.transfer import Transfer, TransferData, TransferSpec, transfer_boarding_minutes
from src.common.common import from_minutes, to_minutes
from src.routing.train import Train

TransferOptions = Callable[[Transfer, TransferSpec, int], list[tuple[int, int, TransferData, bool]]]


def transfer_options(
    transfer: Transfer, spec: TransferSpec, minute: int, *, day: date, deadline: int,
    allow_transfer_shortcuts: bool, exclude_edge: bool
) -> list[tuple[int, int, TransferData, bool]]:
    """ List relevant transfer starts and durations within the search window. """
    if spec not in transfer.transfer_time and spec not in transfer.special_time:
        return []
    starts = {minute}
    special = transfer.special_time.get(spec)
    if allow_transfer_shortcuts and special is not None:
        for group, interval_start, interval_end in special[1].time_intervals:
            if group is not None and not group.covers(day):
                continue
            if interval_start is not None:
                starts.add(to_minutes(*interval_start))
            if interval_end is not None:
                starts.add(to_minutes(*interval_end) + 1)
    options = []
    for start in sorted(x for x in starts if minute <= x <= deadline):
        try:
            data, is_special = transfer.get_transfer_time(
                *spec, day, *from_minutes(start), allow_transfer_shortcuts=allow_transfer_shortcuts
            )
        except (AssertionError, KeyError):
            continue
        walk = transfer_boarding_minutes(data[0], exclude_edge=exclude_edge)
        options.append((start, walk, data, is_special))
    return options


@dataclass
class SameLineContext:
    """ Timetable and transfer information needed to check a replacement train. """

    initial: int
    deadline: int
    transfers: dict[str, Transfer]
    virtual_transfers: dict[tuple[str, str], Transfer]
    transfer_options: TransferOptions
    continuations: set[tuple[int, int]]
    initial_line_direction: tuple[str, str] | None = None
    protected_stations: set[str] | None = None
    boarding_margin: int = 0


def _continues(context: SameLineContext, first: Train, second: Train) -> bool:
    """ Return whether two train records represent one continuous vehicle. """
    return first is second or first.loop_next is second or (id(first), id(second)) in context.continuations


def _simple_alternative(path: Path, end: str, *, complete: bool, protected: set[str] | None) -> bool:
    """ Check that an alternative avoids revisits and retains protected stations. """
    prefix = path
    if not complete and prefix and isinstance(prefix[-1][1], Train) and prefix[-1][0] == end:
        prefix = prefix[:-1]
    if not prefix:
        return True
    try:
        stations: list[str] = []
        for index, (station, train) in enumerate(prefix):
            following = end if index + 1 == len(prefix) else prefix[index + 1][0]
            stations.extend(
                [train[0]] if not isinstance(train, Train)
                else train.two_station_interval(station, following, expand_all=True)
            )
        stations.append(end)
    except (AssertionError, KeyError, ValueError):
        return False
    return len(stations) == len(set(stations)) and (not protected or protected.issubset(stations))


def _same_physical_segment(
    first: Train, second: Train, replacement: Train,
    origin: str, change: str, end: str
) -> bool:
    """ Check whether a partial replacement visits precisely the same stations. """
    try:
        original = first.two_station_interval(origin, change, expand_all=True)
        if change != end:
            original += second.two_station_interval(change, end, expand_all=True)
        return original == replacement.two_station_interval(origin, end, expand_all=True)
    except (AssertionError, KeyError, ValueError):
        return False


def _can_follow(context: SameLineContext, first: Train | None, path: Path, index: int, arrival: int) -> bool:
    """ Check that the unchanged suffix is reachable from an arrival. """
    if index == len(path):
        return arrival <= context.deadline
    station, following = path[index]
    if isinstance(following, Train):
        departure = to_minutes(*following.departure_time[station])
        if first is None:
            return arrival <= departure
        if _continues(context, first, following):
            return arrival <= departure
        if first.line.name == following.line.name:
            return arrival + context.boarding_margin <= departure
        transfer = context.transfers.get(station)
        if transfer is None:
            return False
        spec = (first.line.name, first.direction, following.line.name, following.direction)
        return any(start + walk <= departure for start, walk, _, _ in context.transfer_options(transfer, spec, arrival))
    ready = arrival
    incoming = None if first is None else (first.line.name, first.direction)
    while index < len(path) and not isinstance(path[index][1], Train):
        virtual = path[index][1]
        assert not isinstance(virtual, Train)
        if incoming is not None and virtual[2][:2] != incoming:
            return False
        transfer = context.virtual_transfers.get((virtual[0], virtual[1]))
        if transfer is None:
            return False
        options = context.transfer_options(transfer, virtual[2], ready)
        if not options:
            return False
        ready = min(start + walk - context.boarding_margin for start, walk, _, _ in options)
        incoming = virtual[2][2:]
        index += 1
    if index == len(path):
        return ready <= context.deadline
    station, following = path[index]
    assert isinstance(following, Train)
    return incoming == (following.line.name, following.direction) and \
        ready + context.boarding_margin <= to_minutes(*following.departure_time[station])


def _can_board(context: SameLineContext, path: Path, index: int, train: Train) -> bool:
    """ Check that the replacement train can be boarded after the unchanged prefix. """
    station = path[index][0]
    if index == 0:
        departure = to_minutes(*train.departure_time[station])
        if context.initial_line_direction is None:
            return context.initial <= departure
        line, direction = context.initial_line_direction
        if line == train.line.name:
            return direction == train.direction and context.initial <= departure
        transfer = context.transfers.get(station)
        if transfer is None:
            return False
        spec = (line, direction, train.line.name, train.direction)
        return any(
            start + walk <= departure for start, walk, _, _ in
            context.transfer_options(transfer, spec, context.initial)
        )
    previous_index = index - 1
    while previous_index >= 0 and not isinstance(path[previous_index][1], Train):
        previous_index -= 1
    if previous_index < 0:
        arrival = context.initial
        previous = None
    else:
        previous_station, previous_entry = path[previous_index]
        assert isinstance(previous_entry, Train)
        previous = previous_entry
        next_station = path[previous_index + 1][0]
        if previous_station == next_station and not previous.can_reach(previous_station, next_station):
            arrival = to_minutes(*previous.departure_time[previous_station])
        else:
            arrival = to_minutes(*previous.arrival_time_after(previous_station, next_station))
    suffix = path[previous_index + 1:index] + [(station, train)]
    return _can_follow(context, previous, suffix, 0, arrival)


def find_unnecessary_change(
    context: SameLineContext, path: Path, end: str, *, complete: bool
) -> tuple[int, Train] | None:
    """ Find a same-line change replaceable by one train without disrupting the path. """
    for index, (origin, first) in enumerate(path[:-1]):
        change, second = path[index + 1]
        if not isinstance(first, Train) or not isinstance(second, Train) or \
                first.line.name != second.line.name or _continues(context, first, second):
            continue
        next_index = index + 2
        segment_end = end if next_index == len(path) else path[next_index][0]
        for replacement in (second, second.loop_prev, first):
            if replacement is None or origin not in replacement.departure_time or origin in replacement.skip_stations:
                continue
            if not replacement.can_reach(origin, segment_end):
                continue
            if replacement is not first:
                if index > 0 and isinstance(path[index - 1][1], Train):
                    previous = path[index - 1][1]
                    assert isinstance(previous, Train)
                    if _continues(context, previous, first) and not _continues(context, previous, replacement):
                        continue
                if not replacement.can_reach(origin, change) or not _can_board(context, path, index, replacement):
                    continue
            elif next_index == len(path) and not complete:
                continue
            if not complete and not _same_physical_segment(first, second, replacement, origin, change, segment_end):
                continue
            alternative = path[:index] + [(origin, replacement)] + path[next_index:]
            if not _simple_alternative(alternative, end, complete=complete, protected=context.protected_stations):
                continue
            if replacement is first:
                if next_index < len(path) and isinstance(path[next_index][1], Train):
                    following = path[next_index][1]
                    assert isinstance(following, Train)
                    if _continues(context, second, following) and not _continues(context, first, following):
                        continue
                arrival = to_minutes(*first.arrival_time_after(origin, segment_end))
                if next_index < len(path) and not _can_follow(context, first, path, next_index, arrival):
                    continue
            return index, replacement
    return None
