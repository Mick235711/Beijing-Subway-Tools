#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Print timetable from any city """

# Libraries
import argparse

from src.city.ask_for_city import ask_for_timetable
from src.city.train_route import TrainRoute
from src.common.common import parse_comma
from src.timetable.timetable import route_skip_stations


def in_route(
    train_route: list[TrainRoute], *,
    include_routes: set[str] | None = None, exclude_routes: set[str] | None = None
) -> bool:
    """ Determine if this train is in the given route """
    if include_routes and len(include_routes) > 0:
        return any(inner_route.name in include_routes for inner_route in train_route)
    if exclude_routes:
        return all(inner_route.name not in exclude_routes for inner_route in train_route)
    return True


def main() -> None:
    """ Main function """
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("-e", "--empty", action="store_true", help="Show empty timetable")
    group.add_argument("--only-show", help="Show only these routes")
    group2 = parser.add_mutually_exclusive_group()
    group2.add_argument("-i", "--include-routes", help="Include routes")
    group2.add_argument("-x", "--exclude-routes", help="Exclude routes")
    parser.add_argument("--show-skipping", action="store_true", help="Include trains passing through this station")
    args = parser.parse_args()

    _, station, _, _, timetable = ask_for_timetable()
    include_routes = parse_comma(args.include_routes)
    exclude_routes = parse_comma(args.exclude_routes)
    timetable.trains = {k: train for k, train in timetable.trains.items()
                        if in_route(train.route_iter(), include_routes=include_routes, exclude_routes=exclude_routes)
                        and (args.show_skipping or station not in route_skip_stations(train.train_route))}
    print(f"Timetable for {station}:")
    if args.only_show is not None:
        routes = parse_comma(args.only_show)
    elif args.empty:
        routes = set()
    else:
        routes = None
    timetable.pretty_print(show_routes=routes)


# Call main
if __name__ == "__main__":
    main()
