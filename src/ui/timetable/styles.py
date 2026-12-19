#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Composable timetable appearance, resolution and automatic differentiation """

# Libraries
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field, fields, replace
import re
from string import Formatter
from typing import Literal

from src.city.train_route import TrainRoute
from src.routing.train import Train

StyleMode = Literal["prefix", "title", "list", "combined"]
FilterMode = Literal["route", "start", "end", "tag", "time"]
RouteKey = tuple[str, str]
Shape = Literal["square", "rounded", "circle"]
BOX_HEIGHT = 20
TITLE_HEIGHT = 16
INK_DARK = ("#ff7373", "#46cfe5", "#58d46c", "#f5ca45", "#bd8cff", "#fa80ba")
INK_LIGHT = ("#a61c22", "#006878", "#206329", "#795500", "#6534a2", "#a22164")
FILLS_DARK = ("#54292c", "#164650", "#25472d", "#514420", "#41305c", "#532b43")
FILLS_LIGHT = ("#ffe0de", "#cff4f8", "#d8f1da", "#fff0bb", "#e9ddff", "#ffdeed")


def route_key(route: TrainRoute) -> RouteKey:
    """ Keys are scoped by the presentation's city/line/station """
    return route.direction, route.name


def count_routes(trains: list[Train]) -> tuple[Counter[RouteKey], int]:
    """ Count each special route once per departure and trains without special routes """
    counts: Counter[RouteKey] = Counter()
    base_count = 0
    for train in trains:
        base = train.line.direction_base_route[train.direction]
        keys = {route_key(route) for route in train.routes if route != base}
        counts.update(keys)
        base_count += not keys
    return counts, base_count


@dataclass(frozen=True)
class Stroke:
    """ Color, width and pattern for a decoration """
    color: str = "currentColor"
    width: float = 1
    style: str = "solid"
    positions: tuple[str, ...] = ("bottom",)


@dataclass(frozen=True)
class Outline:
    """ Outline geometry and coverage """
    color: str = "currentColor"
    width: float = 1
    style: str = "solid"
    shape: Shape = "square"
    coverage: str = "minute"


@dataclass
class Appearance:
    """ Independent appearance overrides with explicit inheritance """
    foreground: str | None = None
    background: str | None = None
    bold: bool | None = None
    italic: bool | None = None
    border: Stroke | Literal[False] | None = None
    outline: Outline | Literal[False] | None = None
    shape: Shape | None = None
    coverage: str | None = None

    def merged(self, override: Appearance) -> Appearance:
        """ Merge only explicitly supplied values, including explicit clearing """
        return Appearance(
            **{
                f.name: getattr(override, f.name) if getattr(override, f.name) is not None else getattr(self, f.name)
                for f in fields(self)
            }
        )


@dataclass
class AnnotationPiece:
    """ One intact annotation string and its appearance """
    text: str = ""
    appearance: Appearance = field(default_factory=Appearance)
    match_minute: bool = True


@dataclass
class RouteStyle:
    """ Composable appearance, time format and annotation pieces """
    appearance: Appearance = field(default_factory=Appearance)
    text_format: str | None = None
    annotations: list[AnnotationPiece] = field(default_factory=list)


def clear_style_colors(style: RouteStyle) -> None:
    """ Clear all color overrides while retaining fonts, geometry and annotation text """
    for appearance in [style.appearance, *[piece.appearance for piece in style.annotations]]:
        appearance.foreground = appearance.background = None
        if isinstance(appearance.outline, Outline):
            appearance.outline = replace(appearance.outline, color="currentColor")
        if isinstance(appearance.border, Stroke):
            appearance.border = replace(appearance.border, color="currentColor")
    for piece in style.annotations:
        piece.match_minute = False


def unique_characters(names: list[str], *, reserved: set[str] | None = None) -> list[str | None]:
    """ Assign as many distinct name characters as possible without inventing labels """
    unavailable = reserved or set()
    candidates = [
        sorted(
            dict.fromkeys(c for c in name if c.isprintable() and not c.isspace() and c not in unavailable),
            key=lambda c: not c.isalnum()
        )
        for name in names
    ]
    owners: dict[str, int] = {}

    def assign(inner_index: int, visited: set[str]) -> bool:
        """ Reassign an earlier choice when that frees a character for another name """
        for inner_char in candidates[inner_index]:
            if inner_char in visited:
                continue
            visited.add(inner_char)
            if inner_char not in owners or assign(owners[inner_char], visited):
                owners[inner_char] = inner_index
                return True
        return False

    for index in range(len(names)):
        assign(index, set())
    result: list[str | None] = [None] * len(names)
    for character, index in owners.items():
        result[index] = character
    return result


@dataclass
class TableAppearance:
    """ Table background and optional alternating hour colors """
    background: str | None = None
    striped: bool = False
    odd: str = "@stripe"
    even: str = "transparent"
    row_gap: float = 4
    column_gap: float = 8


def table_css(table: TableAppearance) -> str:
    """ Share the table surface and spacing with departures, samples and legends """
    return (
        "background:" + css_color(table.background or "@surface") + ";" +
        f"--tt-row-gap:{table.row_gap:g}px;--tt-column-gap:{table.column_gap:g}px"
    )


@dataclass
class ResolvedStyle:
    """ Effective departure appearance and the sources of its settings """
    appearance: Appearance
    text_format: str | None
    annotations: list[AnnotationPiece]
    sources: dict[str, str] = field(default_factory=dict)


@dataclass
class TimetablePresentation:
    """ Card-local formatting state independent of rendered labels """
    minutes: RouteStyle = field(default_factory=RouteStyle)
    hours: RouteStyle = field(default_factory=lambda: RouteStyle(Appearance(background="@hour")))
    table: TableAppearance = field(default_factory=TableAppearance)
    routes: dict[RouteKey, RouteStyle] = field(default_factory=dict)
    priority: list[RouteKey] = field(default_factory=list)
    direction_minutes: dict[str, RouteStyle] = field(default_factory=dict)

    def resolve(self, keys: list[RouteKey], *, direction: str | None = None) -> ResolvedStyle:
        """ Highest explicit route setting wins; baseline needs no base-route membership """
        if direction is None and keys:
            direction = keys[0][0]
        baseline = self.direction_minutes.get(direction, self.minutes) if direction is not None else self.minutes
        appearance = deepcopy(baseline.appearance)
        template = baseline.text_format
        sources = {
            f.name: "Default minutes" for f in fields(appearance)
            if getattr(appearance, f.name) is not None
        }
        matching = [key for key in self.priority if key in keys and key in self.routes]
        for key in reversed(matching):
            style = self.routes[key]
            appearance = appearance.merged(style.appearance)
            for f in fields(appearance):
                if getattr(style.appearance, f.name) is not None:
                    sources[f.name] = key[1]
            if style.text_format is not None:
                template = style.text_format
                sources["text"] = key[1]
        annots = [deepcopy(piece) for key in matching for piece in self.routes[key].annotations]
        if not matching:
            annots.extend(deepcopy(baseline.annotations))
        return ResolvedStyle(appearance, template, annots, sources)

    def replace(self, other: TimetablePresentation) -> None:
        """ Commit a complete draft while retaining this state's identity """
        self.minutes = deepcopy(other.minutes)
        self.hours = deepcopy(other.hours)
        self.table = deepcopy(other.table)
        self.routes = deepcopy(other.routes)
        self.priority = other.priority[:]
        self.direction_minutes = deepcopy(other.direction_minutes)

    def regenerate(self, trains: list[Train], *, annotations_only: bool = False) -> None:
        """ Replace route styling intentionally, leaving hours/table/baseline alone """
        self.routes, self.priority = assign_styles(trains, annotations_only=annotations_only)


def validate_format(template: str | None) -> str | None:
    """ Accept documented fields and bounded format specifications only """
    if template is None:
        return None
    if len(template) > 200:
        return "Keep the template under 200 characters."
    try:
        for _, name, spec, conversion in Formatter().parse(template):
            if name is None:
                continue
            if name not in {"hour", "minute", "hour_24"} or conversion not in {None, "s", "r"}:
                return "Use only {hour}, {minute} and {hour_24}."
            spec = spec or ""
            if "{" in spec or any(int(n) > 100 for n in re.findall(r"\d+", spec)):
                return "Use a simple format with width/precision up to 100."
        result = template.format(hour=23, minute=59, hour_24=23)
        if len(result) > 300 or "\n" in result or "\r" in result:
            return "Use a short, single-line time format."
    except (ValueError, KeyError, IndexError, TypeError, OverflowError) as error:
        return str(error)
    return None


def format_time(
    mode: StyleMode, hour: int, minute: int = 0, next_day: bool = False,
    template: str | None = None, *, is_hour: bool = False
) -> str:
    """ Invalid templates fall back without breaking rendering """
    if is_hour:
        default = "{hour:02}" if mode in {"prefix", "combined"} else "{hour:02}:00 - {hour:02}:59"
    else:
        default = "{hour:02}:{minute:02}" if mode == "list" else "{minute:02}"
    if template is None or validate_format(template):
        template = default
    return template.format(hour=hour, minute=minute, hour_24=(hour + 24 if next_day else hour))


def semantic_color(value: str, dark: bool) -> str:
    """ Generated colors resolve identically here and in the renderer CSS """
    if re.fullmatch(r"@ink\d+", value):
        return (INK_DARK if dark else INK_LIGHT)[int(value[4:]) % len(INK_DARK)]
    if re.fullmatch(r"@fill\d+", value):
        return (FILLS_DARK if dark else FILLS_LIGHT)[int(value[5:]) % len(FILLS_DARK)]
    return {
        "@text": "#ffffff" if dark else "#1d1d1d", "@surface": "#1d1d1d" if dark else "#ffffff",
        "@stripe": "#ffffff0a" if dark else "#00000009", "@hour": "#0ea5e980"
    }.get(value, value)


def css_color(value: str) -> str:
    """ Semantic roles respond to theme changes; explicit colors remain literal """
    return f"var(--tt-{value[1:]})" if value.startswith("@") else value


def color_rgba(value: str) -> tuple[float, float, float, float] | None:
    """ Picker/browser formats; other valid CSS colors can be checked in the DOM """
    value = {
        "white": "#ffffff", "black": "#000000", "red": "#ff0000", "green": "#008000",
        "blue": "#0000ff", "yellow": "#ffff00", "transparent": "#00000000"
    }.get(value.lower(), value)
    if re.fullmatch(r"#[0-9a-fA-F]{3,8}", value):
        raw = value[1:]
        if len(raw) in {3, 4}:
            raw = "".join(c * 2 for c in raw)
        if len(raw) == 6:
            raw += "ff"
        if len(raw) == 8:
            return (
                int(raw[0:2], 16) / 255, int(raw[2:4], 16) / 255,
                int(raw[4:6], 16) / 255, int(raw[6:8], 16) / 255
            )
    match = re.fullmatch(r"rgba?\(([^)]+)\)", value)
    if match:
        try:
            parts = [float(x.strip()) for x in match[1].split(",")]
            if len(parts) in {3, 4}:
                return parts[0] / 255, parts[1] / 255, parts[2] / 255, parts[3] if len(parts) == 4 else 1
        except ValueError:
            pass
    return None


def blend(
    fg: tuple[float, float, float, float],
    bg: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    """ Composite onto an opaque resolved surface """
    a = fg[3]
    return fg[0] * a + bg[0] * (1 - a), fg[1] * a + bg[1] * (1 - a), fg[2] * a + bg[2] * (1 - a), 1


def contrast(foreground: str, background: str, *, dark: bool = True) -> float | None:
    """ Relative luminance after transparency is composited """
    fg, bg = color_rgba(foreground), color_rgba(background)
    if fg is None or bg is None:
        return None
    surface = color_rgba(semantic_color("@surface", dark))
    assert surface is not None
    bg = blend(bg, surface)
    fg = blend(fg, bg)

    def luminance(color: tuple[float, float, float, float]) -> float:
        """ Calculate relative luminance from linearized color channels """
        linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in color[:3]]
        return sum(c * weight for c, weight in zip(linear, (.2126, .7152, .0722)))

    a, b = sorted((luminance(fg), luminance(bg)))
    return (b + .05) / (a + .05)


def appearance_colors(style: RouteStyle, inherited_foreground: str = "@text") -> dict[str, list[str]]:
    """ Collect explicit route colors by visual category, resolving current text color """
    result: dict[str, list[str]] = {}

    def collect(appearance: Appearance, prefix: str, inner_fg: str, *, match_minute: bool = False) -> None:
        """ Add colors without mixing text, fill, outline or border categories """
        inner_fg = inner_fg if match_minute else appearance.foreground or inner_fg
        for attribute, label in (("foreground", "Text color"), ("background", "Fill color")):
            value = getattr(appearance, attribute)
            if value and value != "transparent" and not (attribute == "foreground" and match_minute):
                channel = prefix + label.lower() if prefix else label
                result.setdefault(channel, []).append(inner_fg if value == "currentColor" else value)
        for decoration, label in ((appearance.outline, "Outline color"), (appearance.border, "Border color")):
            if isinstance(decoration, (Outline, Stroke)):
                value = inner_fg if decoration.color == "currentColor" else decoration.color
                channel = prefix + label.lower() if prefix else label
                result.setdefault(channel, []).append(value)

    foreground = style.appearance.foreground or inherited_foreground
    collect(style.appearance, "", foreground)
    for piece in style.annotations:
        collect(
            piece.appearance, "Annotation ", foreground if piece.match_minute else "@text", match_minute=piece.match_minute
        )
    return result


def color_distance(first: str, second: str, background: str, *, dark: bool = True) -> float | None:
    """ Compare composited colors in OKLab, scaled to a roughly perceptual percentage """
    colors = [color_rgba(semantic_color(value, dark)) for value in (first, second, background, "@surface")]
    a, b, surface, theme = colors
    if a is None or b is None or surface is None or theme is None or min(a[3], b[3]) < .05:
        return None
    surface = blend(surface, theme)

    def oklab(color: tuple[float, float, float, float]) -> tuple[float, float, float]:
        """ Convert an opaque sRGB color to perceptually uniform OKLab coordinates """
        r, g, b = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in color[:3]]
        l = (.4122214708 * r + .5363325363 * g + .0514459929 * b) ** (1 / 3)
        m = (.2119034982 * r + .6806995451 * g + .1073969566 * b) ** (1 / 3)
        s = (.0883024619 * r + .2817188376 * g + .6299787005 * b) ** (1 / 3)
        return (
            .2104542553 * l + .7936177850 * m - .0040720468 * s,
            1.9779984951 * l - 2.4285922050 * m + .4505937099 * s,
            .0259040371 * l + .7827717662 * m - .8086757660 * s
        )

    return 100 * sum((x - y) ** 2 for x, y in zip(oklab(blend(a, surface)), oklab(blend(b, surface)))) ** .5


def similar_color_warning(
    presentation: TimetablePresentation, selected: RouteKey | None, *, dark: bool = True,
    normalized: dict[str, str] | None = None, base_name: str = "Base route"
) -> str | None:
    """ Warn about the nearest same-category explicit color on another route """
    palette = normalized or {}
    foreground = presentation.minutes.appearance.foreground or "@text"
    style = presentation.routes[selected] if selected is not None else presentation.minutes
    colors = appearance_colors(style, foreground)
    peers = [
        (presentation.routes[key], key[1]) for key in presentation.priority
        if key != selected and (selected is None or key[0] == selected[0])
    ]
    if selected is not None:
        peers.append((presentation.minutes, base_name))
    closest = 8.0
    warning = None
    background = presentation.table.background or "@surface"
    for other, name in peers:
        for channel, values in appearance_colors(other, foreground).items():
            for current in colors.get(channel, []):
                for value in values:
                    distance = color_distance(
                        palette.get(current, current), palette.get(value, value),
                        palette.get(background, background), dark=dark
                    )
                    if distance is not None and distance < closest:
                        closest = distance
                        warning = f"{channel} is too similar to {name}"
    return warning


def contrast_issues(presentation: TimetablePresentation, keys: list[RouteKey], *, dark: bool = True) -> list[str]:
    """ Check complete combinations against configured backgrounds, including stripes """
    resolved = presentation.resolve(keys)
    table = presentation.table
    surface = color_rgba(semantic_color(table.background or "@surface", dark))
    base_surface = color_rgba(semantic_color("@surface", dark))
    if surface is None or base_surface is None:
        return []
    surface = blend(surface, base_surface)
    issues: list[str] = []
    for row in ([table.even, table.odd] if table.striped else ["transparent"]):
        row_color = color_rgba(semantic_color(row, dark))
        if row_color is None:
            continue
        row_surface = blend(row_color, surface)
        fill = color_rgba(semantic_color(resolved.appearance.background or "transparent", dark))
        if fill is None:
            continue
        token_surface = blend(fill, row_surface)

        def hex_color(color: tuple[float, float, float, float]) -> str:
            """ Convert a resolved color to an opaque hex string """
            return "#" + "".join(f"{round(c * 255):02x}" for c in color[:3])

        fg = semantic_color(resolved.appearance.foreground or "@text", dark)
        ratio = contrast(fg, hex_color(token_surface), dark=dark)
        if ratio is not None and ratio < 4.5:
            issues.append(f"Low minute contrast ({ratio:.1f}:1)")
        coverage = resolved.appearance.coverage
        for piece in resolved.annotations:
            appearance = piece.appearance
            annotation_bg = token_surface if coverage == "group" else row_surface
            piece_fill = color_rgba(semantic_color(appearance.background or "transparent", dark))
            if piece_fill:
                annotation_bg = blend(piece_fill, annotation_bg)
            annotation_fg = fg if piece.match_minute else semantic_color(appearance.foreground or "@text", dark)
            ratio = contrast(annotation_fg, hex_color(annotation_bg), dark=dark)
            if ratio is not None and ratio < 4.5:
                issues.append(f"Low annotation contrast ({ratio:.1f}:1): {piece.text}")
    return list(dict.fromkeys(issues))


def assign_styles(
    trains: list[Train], *, annotations_only: bool = False
) -> tuple[dict[RouteKey, RouteStyle], list[RouteKey]]:
    """ Allocate distinct channels on coexistence edges; annotations never exhaust """
    counts: Counter[RouteKey] = Counter()
    neighbors: dict[RouteKey, set[RouteKey]] = {}
    combinations_seen: set[tuple[RouteKey, ...]] = set()
    for train in trains:
        base = train.line.direction_base_route[train.direction]
        keys = sorted({route_key(route) for route in train.routes if route != base})
        combinations_seen.add(tuple(keys))
        counts.update(keys)
        for key in keys:
            neighbors.setdefault(key, set()).update(set(keys) - {key})
    order = sorted(counts, key=lambda k: (-len(neighbors[k]), -counts[k], k))
    result: dict[RouteKey, RouteStyle] = {}
    channels: dict[RouteKey, str] = {}
    used: set[tuple[str, int]] = set()
    labels: set[str] = set()
    for key in order:
        occupied = {channels[n] for n in neighbors[key] if n in channels}
        chosen = False
        if not annotations_only:
            for channel in ("foreground", "background", "outline", "border"):
                if channel in occupied:
                    continue
                for index in range(len(INK_DARK)):
                    if (channel, index) in used:
                        continue
                    appearance = Appearance()
                    if channel == "foreground":
                        appearance.foreground = f"@ink{index}"
                    elif channel == "background":
                        appearance.background = f"@fill{index}"
                        appearance.shape = "square"
                    elif channel == "outline":
                        appearance.outline = Outline(f"@ink{index}")
                    else:
                        appearance.border = Stroke(f"@ink{index}", 2)
                    result[key] = RouteStyle(appearance)
                    candidate = TimetablePresentation(routes=result, priority=list(result))
                    relevant = [keys for keys in combinations_seen if key in keys]
                    if any(
                        contrast_issues(candidate, list(keys), dark=dark)
                        for keys in relevant for dark in (True, False)
                    ):
                        del result[key]
                        continue
                    channels[key] = channel
                    used.add((channel, index))
                    chosen = True
                    break
                if chosen:
                    break
        if not chosen:
            label = next((c for c in key[1] if c not in labels and not c.isspace()), key[1])
            while label in labels:
                label += "·"
            labels.add(label)
            result[key] = RouteStyle(annotations=[AnnotationPiece(label)])
            channels[key] = "annotation"
    return result, order
