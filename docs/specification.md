# Structure for a City
For every city/metro group, it should have its own directory within the `data/` folder. Under which are several [JSON5](https://json5.org/) files documenting the schedules and other data.
```
data/<city>/
- <line x>.json5: station definition and train schedule for the line
- metadata.json5: transfer station and other metadata
- carriage_types.json5: carriage types for this city
- fare_rules.json5: fare rules for this city
- maps/: directory for subway maps
```

# Line Specification Format
**Schema**: [`line.schema.json5`](/docs/schema/line.schema.json5)

This specification describes the key-values within `<line x>.json5`.

| Key                                                         | Required              | Type    | Default                  | Value                                                                                                                                                 |
|-------------------------------------------------------------|-----------------------|---------|--------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------|
| name                                                        | Yes                   | string  |                          | Name of the line                                                                                                                                      |
| color                                                       | No                    | string  |                          | Color of the line, in hex format (i.e. "#FF0000"). Used for drawing the line badges.                                                                  |
| badge                                                       | No                    | string  | `code or str(index)`     | Badge for the line, used in the frontend UI.                                                                                                          |
| badge_icon                                                  | No                    | string  |                          | Optional icon for the line badge.                                                                                                                     |
| index                                                       | No                    | int     | First number in filename | Number index of the line, used for sorting.                                                                                                           |
| aliases                                                     | No                    | array   | []                       | Aliases (English) for the line                                                                                                                        |
| code                                                        | No                    | string  |                          | Shorthand code for the line.                                                                                                                          |
| code_separator                                              | No                    | string  | ""                       | Separation characters between line code and station code                                                                                              |
| station_index_width                                         | No                    | int     | 2                        | Minimum zero-padded width of automatically generated station indexes (at least 1). Explicit indexes are preserved.                                    |
| index_reversed                                              | No                    | boolean | false                    | If true, the index is reversed (i.e. decrease instead of increase.)                                                                                   |
| carriage_num                                                | Yes                   | int     |                          | Maximum number of carriages in use.                                                                                                                   |
| carriage_type                                               | Yes                   | string  |                          | Type of carriage in use.                                                                                                                              |
| design_speed                                                | Yes                   | int     |                          | Design speed of the line (in km/h).                                                                                                                   |
| stations                                                    | No                    | array   |                          | An array describing properties of stations. See below for fields.                                                                                     |
| must_include                                                | No                    | array   | []                       | An array of station names that must be included in the routing (i.e. for express train services).                                                     |
| force_start                                                 | No                    | boolean | false                    | If true, routes using this line will only be shown if at least one of starting/ending point is on this line.<br>Ignored if `must_include` is present. |
| station_names                                               | Without `stations`    | array   |                          | An array of station names. Ignored if `stations` is provided.                                                                                         |
| station_dists                                               | Without `stations`    | array   |                          | Distances in meters between stations; one fewer than `station_names`, or the same length for a loop. Ignored if `stations` is provided.               |
| station_aliases                                             | Without `stations`    | object  |                          | Maps station names to arrays of English aliases. May be empty. Ignored if `stations` is provided.                                                     |
| station_indexes                                             | Without `stations`    | array   |                          | Station indexes in station order, one per station. Ignored if `stations` is provided.                                                                 |
| loop                                                        | No                    | boolean | false                    | Indicate if this line is a loop line                                                                                                                  |
| loop_last_segment                                           | If loop is true       | int     |                          | Indicate the minutes required for last segment.                                                                                                       |
| clockwise_direction                                         | If loop is true       | string  |                          | Indicate the clockwise direction                                                                                                                      |
| train_routes                                                | Yes                   | object  |                          | Data on all possible train routing. Must have 1 or 2 keys representing the general direction (i.e. eastbound, counterclockwise, etc.).                |
| train_routes.`<direction>`                                  | Yes                   | object  |                          | Train routing in this direction. Keys should be the name of the routing (i.e. short turn, branch A, etc.).                                            |
| train_routes.`<direction>`.aliases                          | No                    | array   | []                       | Aliases (English) for the direction                                                                                                                   |
| train_routes.`<direction>`.icon                             | No                    | string  |                          | Icon displayed for the direction.                                                                                                                     |
| train_routes.`<direction>`.reversed                         | No                    | boolean | false                    | If true, these trains runs in the opposite direction to the direction specified with `stations` or `station_names`.                                   |
| train_routes.`<direction>`.end_circle                       | No                    | bool    | false                    | Specify that this direction ends in itself.                                                                                                           |
| train_routes.`<direction>`.end_circle_split_dist            | if end_circle is true | int     |                          | Specify the distance of split (see [a-new-line docs](/docs/a-new-line-from-scratch.md)).                                                              |
| train_routes.`<direction>`.end_circle_start                 | if end_circle is true | string  |                          | Specify the split station (see [a-new-line docs](/docs/a-new-line-from-scratch.md)).                                                                  |
| train_routes.`<direction>`.`<routing_name>`                 | Yes                   | object  |                          | See ["Routing Specification Format"](#routing-specification-format) below.                                                                            |
| date_groups                                                 | Yes                   | object  |                          | Data on all possible date groups for train schedule (i.e. Weekday, Saturday, etc.). Keys should be the name of the group.                             |
| date_groups.`<group_name>`                                  | Yes                   | object  |                          | See ["Date Group Specification Format"](#date-group-specification-format) below.                                                                      |
| timetable                                                   | Yes                   | object  |                          | Data on the train schedule on this line. Keys should be the station names + direction + date group name.                                              |
| timetable.`<station>`.`<direction>`.`<group_name>`          | Yes                   | object  |                          | Data on the train schedule leaving this station in this direction on those dates.                                                                     |
| timetable.`<station>`.`<direction>`.`<group_name>`.schedule | Unless derived        | array   |                          | See ["Schedule Specification Format"](#schedule-specification-format) below.                                                                          |
| timetable.`<station>`.`<direction>`.`<group_name>`.filters  | No                    | array   | []                       | See ["Schedule Filter Specification Format"](#schedule-filter-specification-format) below.                                                            |

## Station Specification Format
These fields specify the elements of the array `stations`.

| Key        | Required                         | Type          | Default | Value                                   |
|------------|----------------------------------|---------------|---------|-----------------------------------------|
| name       | Yes                              | string        |         | Name of the station                     |
| dist       | If loop or not the first station | int           |         | Distance to last station in meters      | 
| aliases    | No                               | array         | []      | Aliases (English) for the station       |
| index      | No                               | string or int |         | Shorthand station code for this station |
| badge_icon | No                               | string        |         | Optional icon for the station badge     |

`dist` is required on each station after the first; on a loop, the first station's `dist`
is also required and represents the distance from the last station back to the first.
Must be in order of the line.
`stations` may be omitted when all four legacy fields `station_names`, `station_dists`,
`station_aliases`, and `station_indexes` are present. If `stations` is present, those fields are ignored.
If `index` is not provided and the line has a `code`, it is assumed to be the last station's index +1 (or -1 when `index_reversed` is true),
starting at 1 for the first station. Generated indexes are zero-padded to at least `station_index_width` digits:
the default 2 produces "01", "02", etc.; 1 produces "1", "2", etc. Explicit `index` values are kept as written,
including leading zeros and suffixes such as "14a". Integer station indexes are converted to strings.
An automatically generated index following an explicit index requires that preceding index to be numeric.
Explicit `station_indexes` arrays are also preserved.

## Routing Specification Format
A train route refers to a regularly scheduled train visiting several predetermined stations in order. Common train routing includes "Full route", "Short turn on Station X",
"Clockwise", "Branch A", etc. The routing for a line is specified under `train_routes.<direction>.<routing_name>`.

| Key            | Required | Type          | Default           | Value                                                                                                   |
|----------------|----------|---------------|-------------------|---------------------------------------------------------------------------------------------------------|
| starts_with    | No       | string        | The first station | Specify that those trains starts at this station.                                                       |
| ends_with      | No       | string        | The last station  | Specify that those trains ends at this station.                                                         |
| skip           | No       | array         | []                | Specify that those station will be skipped.                                                             |
| skip_timetable | No       | bool or array | false             | True if all skipped stations have times, false if none do, or a list of skipped stations without times. |
| stations       | No       | array         |                   | Specify the stations on this route. If present, `starts_with` and `ends_with` are ignored.              |
| loop           | No       | bool          | Line's `loop`     | Override whether this route is a loop, for example `false` for a depot-return train.                    |
| real_start     | No       | string        | The first station | Skip all stations before this passenger stop.                                                           |
| real_end       | No       | string        | The last station  | Skip all stations after this passenger stop.                                                            |
| carriage_num   | No       | int           | Same as line      | Specify that this route use fewer carriages.                                                            |
| stopping_times | No       | object        | `{}`              | Map station names to whole minutes every train on this route stops before departing.                    |

`skip` and `skip_timetable` still apply when `stations` is supplied. A route whose final station
is not the final station of the direction is treated as non-looping regardless of its `loop` value.
The real start and end are always the first and last non-skipped stations. The `real_start` and
`real_end` fields add to `skip`; a warning is printed if additional skips change the requested boundary.
Each route and each route combination must have at least two passenger stops.

Timetable schedule entries remain **departure times**. For a route with
`stopping_times: {"Station A": 3}`, a train scheduled at `08:05` at Station A arrives at `08:02`
and departs at `08:05`. Missing entries mean zero minutes at the source timetable's minute precision.

Stopping times must be non-negative integers. A station must belong to the route and must not be listed
in `skip`. When a train is assigned multiple routes, annotations for the same station must agree;
omitted values are ignored when detecting conflicts, while an explicit zero is still an annotation.
Derived arrivals must not precede the previous station's departure. A skipped station has a single passing time. Passenger-facing
semantics use departure at a route origin, arrival at a terminus, and both times at intermediate,
through-service, and loop junction stations.

## Date Group Specification Format
A date group is a couple of dates where trains are scheduled the same, such as Weekdays, Saturdays, etc.
The date groups for a line are specified under `date_groups.<group_name>`.

| Key     | Required | Type                     | Default                 | Value                                                                                                                           |
|---------|----------|--------------------------|-------------------------|---------------------------------------------------------------------------------------------------------------------------------|
| aliases | No       | array                    | []                      | Aliases (English) for the group                                                                                                 |
| weekday | No       | array                    | `[1, 2, 3, 4, 5, 6, 7]` | Specify the day of week this group includes.                                                                                    |
| kinds   | No       | array                    | All kinds               | Any of `"Weekday"`, `"Weekend"`, and `"Holiday"`; a date must match one of the specified kinds.                                 |
| dates   | No       | array                    |                         | Specify the dates (`["2022-02-02", ...]`) this group includes. If present, `weekday`, `kinds`, `from`, and `until` are ignored. |
| from    | No       | string<br>("yyyy-mm-dd") | Forever                 | The starting date of this group.                                                                                                |
| until   | No       | string<br>("yyyy-mm-dd") | Forever                 | The ending date of this group.                                                                                                  |

`kinds` uses the Chinese public-holiday calendar. `Holiday` means an announced holiday-period day,
`Weekday` includes make-up workdays on weekends, and `Weekend` means an ordinary weekend day.
If `chinese_calendar` is not available, `Weekday` means Monday–Friday, `Weekend` means Saturday–Sunday, and `Holiday` never matches.

## Schedule Specification Format
At a station, direction, or date group, `derive_from: {name: "...", offset: N}` copies the source timetable. `name` defaults to the current station, direction, or date group at the respective level. `offset` is an optional integer number of minutes (default 0, negative values are allowed). At station level the name identifies a station on this line; at direction level it identifies a direction; at date group level it identifies a date group.

A direction-level reference may also specify `station` to select a direction at another station on the same line, for example `derive_from: {station: "园博园", name: "西南行", offset: 2}`.

A date-group reference may specify `station` and `direction` to select the source on the same line. Each defaults to the destination's station or direction when omitted.

At any level, `exclude` may list source route names. A source train is not inherited if any of its routes has a listed name; trains in the destination's own `schedule` are unaffected. For example, `derive_from: {station: "古城", name: "西行", offset: 5, exclude: ["古城回库车"]}` omits all trains assigned to `古城回库车`, including trains with multiple routes.

An upper-level derivation copies all source keys, including keys omitted at the destination. Destination entries for existing keys add to the copied trains. New destination-only keys start independently and may specify their own `derive_from`; a key already inherited from an upper level must not specify another derivation. A derived date group may omit `schedule`. Its `filters` apply only to its additional scheduled trains, and inherited trains retain their route assignments. When copying between directions, route names must exist in the destination direction.

Sources may appear later in the file and derivations may be chained, but cycles and missing sources are errors. Offsets are applied to each copied train, including across midnight; results must remain within the service day and the following day. An additional train at the same departure time as an inherited train is an error.

Train schedule is specified as one of the two formats: the simple format and the delta format.
The `timetable.<station>.<direction>.<group_name>.schedule` key is an array of a list of schedules, all schedules are added together to form the schedule of this line.
Times accept `H:MM` or `HH:MM`; hours 24 through 47 represent the following day.

In the simple format, the schedule is just `{trains: ["hh:mm", "hh:mm", ...]}` specifying the leaving time of trains.

In the delta format, the schedule is `{first_train: "hh:mm", delta: [...]}` specifying the first leaving time, and then deltas are added to the first leaving time to get all other leaving time. If both `trains` and delta fields are present, `trains` takes precedence.
The format of the delta array is:
```
delta_array := "[" (single_spec | multi_spec)* "]"
single_spec := int
multi_spec := "[" non_negative_int "," delta_array "]"
```
For example, assume the first time is 07:00:
```
[2, 3, 4, 5] -> 07:02, 07:05, 07:09, 07:14
[4, [2]] = [2, 2, 2, 2] -> 07:02, 07:04, 07:06, 07:08
[2, 3, [4, [2]]] = [2, 3, 2, 2, 2, 2]
[3, [2, 3, 4]] = [2, 3, 4, 2, 3, 4, 2, 3, 4]
```
It is advisable to not handwrite the specifications. Instead, you can use `timetable/input_to_timetable.py` to generate specification from input,
or use `timetable/timetable_from_prev.py` to generate next station's schedule from this station's.

## Schedule Filter Specification Format
Filters is a way to associate train routing to schedule (i.e., specify that some trains end at station A, etc.).
They are specified in the `timetable.<station>.<direction>.<group_name>.filters` array. Each entry contains an object with the following properties:

| Key         | Required | Type                | Default               | Value                                                                                                                  |
|-------------|----------|---------------------|-----------------------|------------------------------------------------------------------------------------------------------------------------|
| plan        | Yes      | string              |                       | Train routing name                                                                                                     |
| trains      | No       | array               |                       | Specify the trains leaving time (`["hh:mm", ...]`) this filter includes. If present, all other attributes are ignored. |
| first_train | No       | string<br>("hh:mm") | First scheduled train | Specify the first leaving time within this filter.                                                                     |
| skip_trains | No       | int                 | 0                     | Specify that N trains should be skipped.                                                                               |
| until       | No       | string<br>("hh:mm") | Last scheduled train  | Specify the last leaving time within this filter.                                                                      |
| count       | No       | int                 | All trains between    | Specify the number of trains within this filter. If present, `until` does not limit the selection.                     |

When both `count` and `until` are present, the loader still parses and validates `until` before using `count`.

For example, assuming the schedule is trained every 2 minutes from 07:00:
```
{trains: ["07:04", "07:09"]} -> those two trains follow the plan
{} -> all trains follow the plan
{first_train: "08:06"} -> train leaving on and after 08:06 follow the plan
{first_train: "08:06", skip_trains: 3, until: "08:30"} -> train leaving at 08:06, 08:14, 08:22, 08:30 follow the plan
{first_train: "08:06", skip_trains: 3, count: 4} -> train leaving at 08:06, 08:14, 08:22, 08:30 follow the plan
{first_train: "08:06", count: 4} -> train leaving at 08:06, 08:08, 08:10, 08:12 follow the plan
```

# Metadata Specification Format
**Schema**: [`metadata.schema.json5`](/docs/schema/metadata.schema.json5)

This specification describes the key-values within `metadata.json5`.

| Key               | Required | Type   | Default | Value                                                                                       |
|-------------------|----------|--------|---------|---------------------------------------------------------------------------------------------|
| city_name         | Yes      | string |         | Name of the city                                                                            |
| city_aliases      | No       | array  | []      | Aliases (English) for the city                                                              |
| transfers         | No       | object |         | A dictionary (station_name to array of sub-specifications) of station's transfer time data. |
| virtual_transfers | No       | array  | []      | An array of object detailing a virtual transfer.                                            |
| through_trains    | No       | array  | []      | An array of object detailing through trains.                                                |

For each sub-specification, its structure must be
```json5
{from: "Line Name", [from_direction: "Direction",]
 to: "Line Name", [to_direction: "Direction",]
 minutes: <minutes needed for transfer>, [distance: <horizontal distance in meters>, stairs: <# of stairs>,]
 [apply_time: [{[date_group: "Group", ]start: "HH:MM", end: "HH:MM"} * N]]}
```
If no direction is provided for from or to, it is assumed that the same time is needed to reach both directions (i.e., island platform).
If only time from Line A to Line B is provided, then the reverse direction is assumed to be at the same time.

`apply_time` field can be present when this time only applies under specific time (such as a shortcut that can only be taken under non-peak times).
All three fields are optional, `start` and `end` defaults to the first/last train of the day, and if `date_group` is not present
all dates are applicable. `date_group` should be one of the from line's date group names.

For a virtual transfer specification, each element of the array should be something like
```json5
{from_station: "Station A", to_station: "Station B", times: [{ array of transfer specs }]}
```

For a through train specification, each element of the array should follow the following format:
(Note that either `route` or `routes` must be provided)

| Key         | Required | Type   | Default                          | Value                                                                                |
|-------------|----------|--------|----------------------------------|--------------------------------------------------------------------------------------|
| lines       | Yes      | array  |                                  | An array of line names that the through train runs on.                               |
| direction   | No       | string | Automatically deduced            | The direction of the through train. Ignored if `directions` is present.              |
| directions  | No       | array  | `[direction for line in lines]`  | The direction (for each line) of the through train.                                  |
| route       | No       | string |                                  | The route of the through train. Ignored if `routes` is present.                      |
| routes      | No       | array  | `[route for line in lines]`      | The route (for each line) of the through train.                                      |
| date_group  | No       | string | All dates                        | The date group that this through train runs on. Ignored if `date_groups` is present. |
| date_groups | No       | array  | `[date_group for line in lines]` | The date group (for each line) that this through train runs on.                      |

Each plural array has one element per line; repeated values are allowed. When neither date-group
field is present, all lines must have the same date-group names in the same order, and a through
train is created for each group.

# Carriage Specification Format
**Schema**: [`carriage_types.schema.json5`](/docs/schema/carriage_types.schema.json5)

This specification describes the key-values within `carriage_types.json5`.
In the global dict, key is the code for this carriage type, value is specified as follows:

| Key           | Required | Type   | Default          | Value                                   |
|---------------|----------|--------|------------------|-----------------------------------------|
| name          | Yes      | string |                  | Name of the carriage type               |
| aliases       | No       | array  | []               | Aliases (English) for the carriage type |
| capacity      | Yes      | int    |                  | Capacity for each carriage              |
| head_capacity | No       | int    | Same as capacity | Capacity for head (driver) carriage     |


# Map Specification Format
**Schema**: [`maps.schema.json5`](/docs/schema/maps.schema.json5)

This specification describes the key-values within `maps/*.json5`.

| Key                | Required              | Type           | Default  | Value                                                                             |
|--------------------|-----------------------|----------------|----------|-----------------------------------------------------------------------------------|
| name               | Yes                   | string         |          | Name of the map                                                                   |
| path               | Yes                   | string         |          | Path to the described map                                                         |
| shape_type         | No                    | string         | circle   | Shape of station. Currently can only be circle or rectangle.                      |
| radius             | Yes                   | number or pair |          | Radius of the circle, or `[rx, ry]` for an ellipse, on a regular station          |
| width              | If shape is rectangle | float          |          | Width of the rectangle on a regular station.                                      |
| height             | If shape is rectangle | float          |          | Height of the rectangle on a regular station.                                     |
| font_size          | No                    | float          |          | Font size for regular stations. Will be automatically determined if not provided  |
| transfer_radius    | No                    | number or pair | `radius` | Radius of the circle, or `[rx, ry]` for an ellipse, on a transfer station         |
| transfer_width     | No                    | float          | `width`  | Width of the rectangle on a transfer station.                                     |
| transfer_height    | No                    | float          | `height` | Height of the rectangle on a transfer station.                                    |
| transfer_font_size | No                    | float          |          | Font size for transfer stations. Will be automatically determined if not provided |
| coordinates        | Yes                   | object         |          | Contains mapping from station to `{x: <x>, y: <y>[, r: <r>]}`                     |

Note that the coordinate system starts in the upper left corner as `(0, 0)`. Also notice that the x-y coordinates are not
the circle center, but the upper-left corner of the bounding box too.

For different `shape_type`s, the possible radius specification (fields for `coordinates` beside `x` and `y`) are different:
- For `circle`, a numeric default radius gives circles and accepts an optional `r` override. A two-element default radius gives ellipses and accepts `rx` and `ry` overrides.
- For `rectangle`, `w` and `h` override the map's width and height; `r` overrides its corner radius. Map-level `width` and `height` are required even when an individual station switches to a rectangle.

For each station's coordinate specification, it is also possible to specify `path_coords` field to indicate that
these coordinates should be used instead when drawing paths. A station may have both its normal
`x`/`y` and `path_coords`, only `path_coords` (no station shape), or a null coordinate (no shape).
Setting `path_coords` to null suppresses the station's path shape while retaining its normal shape.

# Fare Rule Specification Format
**Schema**: [`fare_rules.schema.json5`](/docs/schema/fare_rules.schema.json5)

This specification describes the key-values within `fare_rules.json5`.

| Key                | Required                     | Type   | Default  | Value                                                                                                                       |
|--------------------|------------------------------|--------|----------|-----------------------------------------------------------------------------------------------------------------------------|
| currency           | No                           | string | ""       | Currency symbol                                                                                                             |
| rule_groups        | Yes                          | array  |          | Rule groups                                                                                                                 |
| Within each group: |                              |        |          |                                                                                                                             |
| name               | Yes                          | string |          | Name for this group                                                                                                         |
| derive_from        | No                           | object |          | Source group and optional fare multiplier; see inheritance rules below.                                                     |
| lines              | No                           | array  | All left | Applicable lines                                                                                                            |
| starting_stations  | No                           | array  | []       | Applicable starting stations                                                                                                |
| ending_stations    | No                           | array  | []       | Applicable ending stations                                                                                                  |
| basis              | If `derive_from` is empty    | string |          | Fare rule basis (see below)                                                                                                 |
| rules              | Unless derived               | array  |          | Fare rule specification (see below)                                                                                         |
| inner_basis        | If `apply_time` is not empty | string |          | Whether the apply_time field applies to entries (`entry`) or exits (`exit`)                                                 |
| apply_time         | No                           | array  | []       | Applicable date and time                                                                                                    |

In general, the fare rules for a city are specified by several groups; each group denotes the fare rule
for a set of lines denoted by the `lines` field. When `lines` is not present, this group will apply to all lines
not described by other groups. (There can be at most one group without a `lines` field.)

Currently, there are four types of a fare basis supported as `basis` field:
- `single`: Fare is constant regardless of how far you traveled.
    - In this case, the `rules` field can simply be `[{fare: N}]`. You can also optionally supply the `apply_time` fields.
- `distance`: Fare is calculated based on the distance traveled.
- `station`: Fare is calculated based on the number of stations traveled.
- `manual`: Fare is specified manually for each pair of stations.

If `derive_from` is supplied, this group's info will be derived from another group.
The source group may appear anywhere in `rule_groups`; derivations may be chained, but missing references and cycles are errors. Group order still determines fare-rule precedence.
The `derive_from` format is `{name: "some_group", portion: N}`, where `portion` defaults to 1.
`basis`, `lines`, `starting_stations`, and `ending_stations` inherit from the source unless supplied
on the derived group. If `rules` is omitted, the source rules are copied and their fares multiplied
by `portion`; explicit `rules` replace them and are not multiplied. A group-level `apply_time`
overrides the copied rules' time intervals and basis. Otherwise copied rules keep their own intervals.

In cases other than `single`, the `rules` field should be supplied as an array of objects, each describing one fare type.
Each object should contain the following fields:

| Key        | Required                                              | Type       | Default             | Value                                                                       |
|------------|-------------------------------------------------------|------------|---------------------|-----------------------------------------------------------------------------|
| fare       | Yes                                                   | float      |                     | Fare for this group                                                         |
| start      | For `manual`                                          | int/string | 0                   | Starting station/distance in meter (inclusive)                              |
| end        | For `manual`                                          | int/string | Largest possible    | Ending station/distance in meter (inclusive)                                |
| basis      | If `apply_time` is present and no group `inner_basis` | string     | Group `inner_basis` | Whether the apply_time field applies to entries (`entry`) or exits (`exit`) |
| apply_time | No                                                    | array      | []                  | Applicable date and time                                                    |

The `apply_time` field allows you to specify that this fare rule only applies on specific date and/or time.
The format of this field is the same as it in [the metadata section](#metadata-specification-format).

If `manual` is used, the `start` and `end` fields should be station names instead of distances.
The fare specified will default to being the same for journey from end to start, except when there is a separate entry for end to start.

Note that if all fares in a rule group have the same `apply_time` specification, you can specify it in the group itself.
