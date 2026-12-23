#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Print loop trains obtained from any city's timetable """

# Libraries
import argparse
from collections.abc import Sequence

from src.city.ask_for_city import ask_for_train_list
from src.common.common import suffix_s, diff_time_tuple, format_duration, segment_speed, speed_str
from src.routing.show_trains import ask_for_train
from src.routing.train import Train


def average_speed(
    trains: Sequence[Train], start: str | Sequence[str], end: str | Sequence[str], *, allow_reverse: bool = False
) -> tuple[int, float, float]:
    """ Return average minutes and speed between two stations in all trains """
    total_cnt, total_duration, total_speed = 0, 0, 0.0
    for i, train in enumerate(trains):
        start_elem = start if isinstance(start, str) else start[i]
        end_elem = end if isinstance(end, str) else end[i]
        if allow_reverse and train.direction != train.line.determine_direction(start_elem, end_elem):
            start_elem, end_elem = end_elem, start_elem
        if start_elem not in train.arrival_time or end_elem not in train.arrival_time_virtual(start_elem):
            continue
        if start_elem in train.skip_stations or end_elem in train.skip_stations:
            continue
        total_cnt += 1
        single_duration = diff_time_tuple(
            train.arrival_time_virtual(start_elem)[end_elem], train.departure_time[start_elem]
        )
        total_duration += single_duration
        total_speed += segment_speed(train.two_station_dist(start_elem, end_elem), single_duration)
    return total_cnt, total_duration / total_cnt, total_speed / total_cnt


def find_overtaken(train: Train, train_list: list[Train]) -> list[tuple[str, str, Train]]:
    """ Find all the overtaken trains. Returns (overtaken start, overtaken end, overtaken train) """
    overtaken: list[tuple[str, str, Train]] = []
    for candidate in train_list:
        candidate_stations = [
            station for station in candidate.service_stations()
            if station in train.service_stations() and
               station in candidate.arrival_time and station in train.arrival_time
        ]
        for station1, station2 in zip(candidate_stations[:-1], candidate_stations[1:]):
            # if at station1 train > candidate, and at station2 train < candidate, then overtaken
            if diff_time_tuple(
                train.departure_time[station1], candidate.departure_time[station1]
            ) > 0 > diff_time_tuple(
                train.arrival_time[station2], candidate.arrival_time[station2]
            ):
                overtaken.append((station1, station2, candidate))
        for station in candidate_stations:
            if train.stopping_time(station) > 0 or candidate.stopping_time(station) == 0:
                continue
            passing = train.departure_time[station]
            if diff_time_tuple(passing, candidate.arrival_time[station]) >= 0 and \
                    diff_time_tuple(candidate.departure_time[station], passing) >= 0:
                entry = (station, station, candidate)
                if entry not in overtaken:
                    overtaken.append(entry)
    return overtaken


def main() -> None:
    """ Main function """
    parser = argparse.ArgumentParser()
    parser.add_argument("--show-full-movement", action="store_true", help="Show passing movements outside passenger service")
    args = parser.parse_args()

    # Ask for an express train
    train_list = ask_for_train_list(only_express=True)
    train_list_express = [train for train in train_list if train.is_express()]
    train = ask_for_train(train_list_express, with_speed=True)
    assert isinstance(train, Train), train
    overtaken = find_overtaken(train, train_list)

    # Print
    print("Train basic info:")
    train.pretty_print(with_speed=True, show_full_movement=args.show_full_movement)

    route_base = train.service_stations()
    route_start_index = min(route_base.index(s) for s in train.internal_skips()) - 1
    route_end_index = max(route_base.index(s) for s in train.internal_skips()) + 1
    route_start, route_end = route_base[route_start_index], route_base[route_end_index]
    print(f"\nExpress segment: {train.two_station_str(route_start, route_end)}")
    print("Skip " + suffix_s("station", len(train.internal_skips())))

    _, express_duration, express_speed = average_speed([train], route_start, route_end)
    print(f"Segment speed: {format_duration(express_duration)}, {speed_str(express_speed)}")

    print("\nThis train overtakes " + suffix_s("train", len(overtaken)) + ".")
    route_start_list: list[str] = []
    route_end_list: list[str] = []
    for i, (station1, station2, overtake) in enumerate(overtaken):
        over_start = route_start if route_start in overtake.service_stations() and route_start not in overtake.skip_stations else overtake.real_start
        over_end = route_end if route_end in overtake.service_stations() and route_end not in overtake.skip_stations else overtake.real_end
        route_start_list.append(over_start)
        route_end_list.append(over_end)
        print(f"Overtake #{i + 1}: {overtake.two_station_str(over_start, over_end)} ", end="")
        if station1 == station2:
            print(f"(overtake at {station1})")
        else:
            print(f"(overtake at {station1} -> {station2})")
    if len(overtaken) > 0:
        _, overtake_duration, overtake_speed = average_speed(
            [x[2] for x in overtaken], route_start_list, route_end_list
        )
        print(f"Overtaken train's average segment speed: {format_duration(overtake_duration)}, " +
              speed_str(overtake_speed))

    overall_cnt, overall_duration, overall_speed = average_speed(
        [train for train in train_list if not train.is_express()], route_start, route_end
    )
    print("\nAverage over all " + suffix_s("non-express train", overall_cnt) +
          f", segment speed: {format_duration(overall_duration)}, {speed_str(overall_speed)}")


# Call main
if __name__ == "__main__":
    main()
