#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Fill in new timetable for a direction in a line """


# Libraries
import argparse
import re
import sys
import traceback
from copy import copy, deepcopy
from enum import Enum, auto

import pyjson5
import questionary

from src.city.ask_for_city import ask_for_city, ask_for_line, ask_for_direction, ask_for_date_group
from src.city.date_group import DateGroup
from src.city.line import Line
from src.city.train_route import TrainRoute
from src.common.common import ask_for_int, suffix_s
from src.timetable.input_to_timetable import parse_input, validate_timetable, to_json_format
from src.timetable.timetable import Timetable
from src.timetable.timetable_from_prev import add_delta, modify_timetable


def load_raw_timetable(line):
    """ Load timetable specifications before derivations are resolved """
    with open(line.line_file, encoding="utf-8") as fp:
        return pyjson5.decode_io(fp).get("timetable", {})


def is_derived(raw, station, direction, group):
    """ Check for a derivation at the station, direction, or date-group level """
    station_data = raw.get(station, {})
    direction_data = station_data.get(direction, {})
    group_data = direction_data.get(group, {})
    return any("derive_from" in entry for entry in (station_data, direction_data, group_data))


def is_higher_level_derived(raw, station, direction):
    """ Check whether a station or direction inherits its timetable """
    station_data = raw.get(station, {})
    return "derive_from" in station_data or "derive_from" in station_data.get(direction, {})


def warn_derived(station, direction, group):
    """ Explain why an entry is being skipped """
    print(f"Warning: skipping derived timetable {station} / {direction} / {group}; please review manually.")


class _TimetableInputAction(Enum):
    """ Special actions accepted in place of timetable input """
    MODIFY_PREVIOUS = auto()


def double_confirm() -> bool:
    """ Confirm exit/retry """
    answer = questionary.confirm("Exit (n) or retry (y)?").ask()
    if answer is None or not answer:
        answer = questionary.confirm("Exit without saving?").ask()
        if answer is None or answer:
            sys.exit(0)
        return False
    return True


def get_timetable(
    date_group: DateGroup, base_route: TrainRoute, routes: dict[str, TrainRoute], tolerate: bool = False,
    *, allow_modify: bool = False
) -> Timetable | _TimetableInputAction | None:
    """ Get timetable with interrupt protection """
    while True:
        try:
            if allow_modify:
                input_lines = list(sys.stdin)
                input_text = "".join(input_lines)
                if input_text.strip() == "MODIFY":
                    return _TimetableInputAction.MODIFY_PREVIOUS
                timetable = parse_input(
                    tolerate, (date_group, base_route, routes), input_lines=input_lines
                )
            else:
                timetable = parse_input(tolerate, (date_group, base_route, routes))
            if len(timetable.trains) == 0:
                raise ValueError("Empty timetable")
            return timetable
        except:
            traceback.print_exc()
            if not double_confirm():
                return None


def find_closing_brace(content: str, start_index: int, left: str = "{", right: str = "}") -> int:
    """ Return the index of the closing brace at the same level """
    index = start_index
    level = 0
    while index < len(content):
        if content[index] == left:
            level += 1
        elif content[index] == right:
            level -= 1
            if level == 0:
                return index
        index += 1
    assert False, start_index


def inject_to_last(orig_content: str, inject_str: str, second_to_last: int) -> str:
    """ Inject a new JSON element """
    third_to_last = second_to_last - 1
    while third_to_last >= 0 and orig_content[third_to_last] in " \t\r\n":
        third_to_last -= 1
    assert third_to_last >= 0, (second_to_last, third_to_last)
    init_char = "," if orig_content[third_to_last] == "}" else ""
    third_to_last += 1
    return orig_content[:third_to_last] + init_char + inject_str + orig_content[third_to_last:].lstrip("\r\n")


def find_timetable_object(content: str) -> tuple[int, int]:
    """ Return the bounds of the root timetable object """
    match = re.search(r'(?m)^[ \t]*(?:"timetable"|timetable)[ \t]*:[ \t]*\{', content)
    if match is None:
        raise ValueError("Line file does not contain a timetable object")
    return match.start(), find_closing_brace(content, match.start())


def input_timetables(
    line: Line, direction: str, date_group: DateGroup, *, level: int = 0, break_entries: int = 15
) -> dict[str, Timetable]:
    """ Get timetable for all stations from user input """
    stations = line.direction_stations(direction)
    timetables: dict[str, Timetable] = {}
    timetables_appending = dict(line.timetables().items())
    asked_skipping: bool | None = None
    raw = load_raw_timetable(line)
    protected = set()
    for i, station in enumerate(stations):
        derived = is_derived(raw, station, direction, date_group.name)
        higher_derived = is_higher_level_derived(raw, station, direction)
        if derived and not higher_derived and asked_skipping is None:
            asked_skipping = questionary.confirm("Detected existing timetable, overwrite (y) or append (n)?").ask()
            if asked_skipping is None:
                sys.exit(0)
        if higher_derived or (derived and not asked_skipping):
            warn_derived(station, direction, date_group.name)
            protected.add(station)
            existing = line.timetables().get(station, {}).get(direction, {}).get(date_group.name)
            if existing is None:
                print("Cannot continue without a previous timetable; please review manually.")
                break
            timetables[station] = existing
            continue
        if station not in timetables_appending:
            timetables_appending[station] = {}
        if direction not in timetables_appending[station]:
            timetables_appending[station][direction] = {}
        if station in line.timetables() and direction in line.timetables()[station] and\
                date_group.name in line.timetables()[station][direction]:
            if asked_skipping is None:
                asked_skipping = questionary.confirm("Detected existing timetable, overwrite (y) or append (n)?").ask()
                if asked_skipping is None:
                    sys.exit(0)
            if asked_skipping is not None and not asked_skipping:
                print(f"Skipping {station}...")
                timetables[station] = line.timetables()[station][direction][date_group.name]
                timetables_appending[station][direction][date_group.name] = timetables[station]
                continue
        print(f"[Station {i + 1:>{len(str(len(stations)))}}/{len(stations)}] {line.station_full_name(station)} - {line.name} {direction}:")
        if i == 0:
            print("Please input proper timetable for this station:")
            new_timetable = get_timetable(date_group, line.direction_base_route[direction], line.train_routes[direction])
            assert not isinstance(new_timetable, _TimetableInputAction), new_timetable
            if new_timetable is None:
                break
            timetables[station] = new_timetable
            timetables_appending[station][direction][date_group.name] = new_timetable
            print("Insertion successful! Parsed timetable:")
            print(to_json_format(new_timetable, level=level, break_entries=break_entries, with_date_group=date_group.name))
            print()
            continue

        prev_timetable = timetables[stations[i - 1]]
        if not line.loop and i == len(stations) - 1:
            delta = ask_for_int(
                f"What is the running time (in minutes) from {stations[i - 1]} to {station}?",
                with_default=0
            )
            final_timetable = add_delta(prev_timetable, station, delta)
        else:
            while True:
                print("Please input new timetable for this station:")
                timetable_input = get_timetable(
                    date_group, line.direction_base_route[direction], line.train_routes[direction], True,
                    allow_modify=True
                )
                if timetable_input is _TimetableInputAction.MODIFY_PREVIOUS:
                    prev_station = stations[i - 1]
                    if prev_station in protected:
                        warn_derived(prev_station, direction, date_group.name)
                        continue
                    prev_timetable = modify_timetable(
                        deepcopy(prev_timetable), prev_station, direction, date_group
                    )
                    timetables[prev_station] = prev_timetable
                    timetables_appending[prev_station][direction][date_group.name] = prev_timetable
                    print("Modification successful! Updated previous timetable:")
                    print(to_json_format(
                        prev_timetable, level=level, break_entries=break_entries,
                        with_date_group=date_group.name
                    ))
                    print()
                    continue
                if timetable_input is None:
                    break
                timetable = timetable_input
                try:
                    final_timetable = validate_timetable(
                        line, copy(prev_timetable), stations[i - 1], direction, date_group, timetable,
                        tolerate=True, timetables=timetables_appending
                    )
                    break
                except:
                    traceback.print_exc()
                    if not double_confirm():
                        timetable_input = None
                        break
            if timetable_input is None:
                break
        timetables[station] = final_timetable
        timetables_appending[station][direction][date_group.name] = final_timetable
        print("Validation successful! Parsed timetable:")
        print(to_json_format(final_timetable, level=level, break_entries=break_entries, with_date_group=date_group.name))
        print()
    return {station: table for station, table in timetables.items() if station not in protected}


def main() -> None:
    """ Main function """
    parser = argparse.ArgumentParser()
    parser.add_argument("-l", "--level", type=int, default=0,
                        help="Indentation level before each line")
    parser.add_argument("-b", "--break", type=int, default=15, dest="break_entries",
                        help="Entry break")
    args = parser.parse_args()

    city = ask_for_city()
    line = ask_for_line(city)
    direction = ask_for_direction(line)
    date_group = ask_for_date_group(line)
    timetables = input_timetables(line, direction, date_group, level=args.level, break_entries=args.break_entries)
    write_timetables(line, direction, date_group, timetables, level=args.level, break_entries=args.break_entries,
                     overwrite_derived_groups=True)


def write_timetables(
    line: Line, direction: str, date_group: DateGroup, timetables: dict[str, Timetable],
    *, level: int = 0, break_entries: int = 15, overwrite_derived_groups: bool = False
) -> None:
    """ Write station timetables to the line file, preserving other content. """
    stations = line.direction_stations(direction)
    print("Writing " + suffix_s("timetable", len(timetables)) + "...")
    with open(line.line_file) as fp:
        orig_content = fp.read()
    raw = load_raw_timetable(line)
    backup = line.line_file + ".bak"
    with open(backup, "w") as fp:
        fp.write(orig_content.strip() + "\n")
    start = " " * (level * 4)
    for station in stations:
        if station not in timetables:
            continue
        if is_higher_level_derived(raw, station, direction) or (
            not overwrite_derived_groups and is_derived(raw, station, direction, date_group.name)
        ):
            warn_derived(station, direction, date_group.name)
            continue

        # Find the corresponding entry
        timetable_json = to_json_format(
            timetables[station], level=(level + 3), break_entries=break_entries, with_date_group=date_group.name
        ).lstrip()
        timetable_index, timetable_close = find_timetable_object(orig_content)
        station_index = orig_content.find(f"\"{station}\":", timetable_index, timetable_close)
        if station_index == -1:
            print(f"Warning: {station} does not exist, adding to the end...")
            timetable_json = timetable_json.rstrip("\r\n")
            orig_content = inject_to_last(orig_content, f"""
{start}\"{station}\": {{
{start}    \"{direction}\": {{
{start}        {timetable_json}
{start}    }}
{start}}}\n""", timetable_close)
            continue
        station_close = find_closing_brace(orig_content, station_index)
        direction_index = orig_content.find(f"\"{direction}\":", station_index)
        if direction_index == -1 or direction_index > station_close:
            print(f"Warning: {station} does not have {direction}, adding to the end...")
            timetable_json = timetable_json.rstrip("\r\n")
            orig_content = inject_to_last(orig_content, f"""
{start}    \"{direction}\": {{
{start}        {timetable_json}
{start}    }}\n""", station_close)
            continue
        direction_close = find_closing_brace(orig_content, direction_index)
        date_index = orig_content.find(f"\"{date_group.name}\":", direction_index)
        if date_index == -1 or date_index > direction_close:
            print(f"Warning: {station} - {direction} does not have {date_group.name}, adding to the end...")
            timetable_json = timetable_json.rstrip("\r\n")
            orig_content = inject_to_last(orig_content, f"""
{start}        {timetable_json}\n""", direction_close)
            continue
        date_close = find_closing_brace(orig_content, date_index)
        assert date_close < direction_close < station_close, (
            station_index, station_close, direction_index, direction_close, date_index, date_close
        )
        leftover = orig_content[date_close + 1:].lstrip("\r\n")
        if leftover.startswith(","):
            timetable_json = timetable_json.rstrip("\r\n")
        orig_content = orig_content[:date_index] + timetable_json + leftover
        print(f"Updated {station}...")
    with open(line.line_file, "w") as fp:
        fp.write(orig_content.strip() + "\n")
    print(f"Write finished. Backup created at {backup}.")


# Call main
if __name__ == "__main__":
    main()
