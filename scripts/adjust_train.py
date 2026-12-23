#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Adjust the routes assigned to a selected train in station timetables """

# Libraries
import argparse
from copy import deepcopy

from src.city.ask_for_city import ask_for_through_train
from src.city.train_route import TrainRoute
from src.common.common import complete_pinyin
from src.routing.show_trains import ask_for_train
from src.routing.through_train import ThroughTrain
from src.routing.train import Train
from src.timetable.fill_timetable import is_derived, load_raw_timetable, warn_derived, write_timetables
from src.timetable.timetable import Timetable, route_stations


def ask_for_routes(train: Train) -> list[TrainRoute]:
    """ Select one or more routes for a line segment """
    available = train.line.train_routes[train.direction]
    selected: list[TrainRoute] = []
    while True:
        choices = {name: repr(route) for name, route in available.items() if route not in selected}
        name = complete_pinyin(
            f"Please add a route for {train.line.name} {train.direction} (empty to stop):",
            choices, allow_empty=True
        )
        if not name:
            if selected:
                return selected
            print("Please select at least one route.")
            continue
        route = available[name]
        base = train.line.direction_base_route[train.direction]
        if (route == base and selected) or (route != base and base in selected):
            print("The base route cannot be combined with other routes.")
            continue
        selected.append(route)


def adjusted_timetables(train: Train, routes: list[TrainRoute]) -> dict[str, Timetable]:
    """ Copy and update each station entry belonging to the selected train """
    result: dict[str, Timetable] = {}
    new_stations = set(route_stations(routes)[0])
    raw = load_raw_timetable(train.line)
    for station, (leaving_time, next_day) in train.departure_time.items():
        if is_derived(raw, station, train.direction, train.date_group):
            warn_derived(station, train.direction, train.date_group)
            continue
        table = train.line.timetables()[station][train.direction][train.date_group]
        entry = table.trains.get(leaving_time)
        if entry is None or entry.next_day != next_day:
            raise ValueError(f"Cannot identify the selected train at {station}")
        result[station] = deepcopy(table)
        if station in new_stations:
            result[station].trains[leaving_time].train_route = routes[0] if len(routes) == 1 else routes[:]
        else:
            del result[station].trains[leaving_time]
    return result


def main() -> None:
    """ Main function """
    parser = argparse.ArgumentParser()
    parser.add_argument("-l", "--level", type=int, default=0, help="Indentation level before each line")
    parser.add_argument("-b", "--break", type=int, default=15, dest="break_entries", help="Entry break")
    args = parser.parse_args()

    *_, trains = ask_for_through_train()
    selected = ask_for_train(trains, with_speed=True)
    selected.pretty_print(with_speed=True)
    segments = list(selected.trains.values()) if isinstance(selected, ThroughTrain) else [selected]
    updates = [(train, adjusted_timetables(train, ask_for_routes(train))) for train in segments]
    for train, tables in updates:
        write_timetables(
            train.line, train.direction, train.line.date_groups[train.date_group], tables,
            level=args.level, break_entries=args.break_entries
        )


# Call main
if __name__ == "__main__":
    main()
