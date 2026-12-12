#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Store map metadata """

# Libraries
import os
from abc import ABC, abstractmethod
from glob import glob
from typing import Any, Literal

import pyjson5
from PIL import ImageDraw

from src.city.city import City
from src.city.line import Line


# Color utilities
def color_to_hex(color_str: str) -> tuple[float, float, float]:
    """ Transform from hex color #AAAAAA to color tuple """
    assert color_str.startswith("#") and len(color_str) == 7, color_str
    return int(color_str[1:3], 16) / 255, int(color_str[3:5], 16) / 255, int(color_str[5:7], 16) / 255


def is_black(color: tuple[float, float, float]) -> bool:
    """ Return true if the text on color should be drawn black instead of white """
    def linearize(component: float) -> float:
        """ Map the color component to linear space """
        value = max(min(component / 255, 1.0), 0.0)
        if value <= 0.04045:
            return value / 12.92
        return ((value + 0.055) / 1.055) ** 2.4

    # Apply WCAG 4.5:1 contrast ratio threshold for black text on color background
    r, g, b = (linearize(component) for component in color)
    luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return luminance >= 0.17913


class Shape(ABC):
    """ Represent an abstract shape """

    @abstractmethod
    def center_point(self) -> tuple[float, float]:
        """ Return the center point of the shape """
        pass

    @abstractmethod
    def max_width(self) -> float:
        """ Return the max allowed width """
        pass

    @abstractmethod
    def draw(self, draw: ImageDraw.ImageDraw, **kwargs: Any) -> None:
        """ Draw this shape on the image """
        pass


class Circle(Shape):
    """ Represents a circle """

    def __init__(self, x: float, y: float, r: float) -> None:
        """ Constructor """
        self.x = x
        self.y = y
        self.r = r

    def center_point(self) -> tuple[float, float]:
        """ Return the center point of the circle """
        return self.x + self.r, self.y + self.r

    def max_width(self) -> float:
        """ Return the max allowed width """
        return self.r * 2

    def draw(self, draw: ImageDraw.ImageDraw, **kwargs: Any) -> None:
        """ Draw this circle on the image """
        if "fill" not in kwargs:
            kwargs["fill"] = "white"
        draw.ellipse(
            [(self.x, self.y), (self.x + 2 * self.r, self.y + 2 * self.r)],
            **kwargs
        )


class Ellipse(Shape):
    """ Represents an ellipse """

    def __init__(self, x: float, y: float, rx: float, ry: float) -> None:
        """ Constructor """
        self.x = x
        self.y = y
        self.rx = rx
        self.ry = ry

    def center_point(self) -> tuple[float, float]:
        """ Return the center point of the circle """
        return self.x + self.rx, self.y + self.ry

    def max_width(self) -> float:
        """ Return the max allowed width """
        return min(self.rx, self.ry) * 2

    def draw(self, draw: ImageDraw.ImageDraw, **kwargs: Any) -> None:
        """ Draw this circle on the image """
        if "fill" not in kwargs:
            kwargs["fill"] = "white"
        draw.ellipse(
            [(self.x, self.y), (self.x + 2 * self.rx, self.y + 2 * self.ry)],
            **kwargs
        )


class Rectangle(Shape):
    """ Represents an rectangle """

    def __init__(self, x: float, y: float, w: float, h: float, corner_radius: float = 0.0) -> None:
        """ Constructor """
        self.x = x
        self.y = y
        self.w = w
        self.h = h
        self.corner_radius = corner_radius

    def center_point(self) -> tuple[float, float]:
        """ Return the center point of the circle """
        return self.x + self.w // 2, self.y + self.h // 2

    def max_width(self) -> float:
        """ Return the max allowed width """
        return min(self.w, self.h)

    def draw(self, draw: ImageDraw.ImageDraw, **kwargs: Any) -> None:
        """ Draw this circle on the image """
        if "fill" not in kwargs:
            kwargs["fill"] = "white"
        if self.corner_radius > 0:
            draw.rounded_rectangle(
                ((self.x, self.y), (self.x + self.w, self.y + self.h)),
                radius=self.corner_radius, **kwargs
            )
            return
        draw.rectangle(
            ((self.x, self.y), (self.x + self.w, self.y + self.h)),
            **kwargs
        )


class Map:
    """ A class for storing a map """

    def __init__(
        self, map_file: str, name: str, path: str, radius: float, transfer_radius: float,
        coordinates: dict[str, Shape | None], path_coords: dict[str, Shape | None]
    ) -> None:
        """ Constructor """
        self.map_file = map_file
        self.name = name
        assert os.path.exists(path), path
        self.path = path
        self.radius, self.transfer_radius = radius, transfer_radius
        self.coordinates = coordinates
        self.path_coords = path_coords
        self.font_size: float | None = None
        self.transfer_font_size: float | None = None

    def __repr__(self) -> str:
        """ Get string representation """
        return f"<{self.name}: {self.path}>"

    def get_path_coords(self, station: str) -> Shape | None:
        """ Get path coordinates for a station """
        if station in self.path_coords:
            return self.path_coords[station]
        return self.coordinates[station]


def parse_coords(
    station: str, spec: dict[str, float], station_lines: dict[str, set[Line]], *,
    shape_type: Literal["circle", "rectangle"] = "circle", radius: float, transfer_radius: float,
    width: float | None = None, height: float | None = None,
    transfer_width: float | None = None, transfer_height: float | None = None
) -> Shape:
    """ Parse coordinate specification """
    x, y = spec["x"], spec["y"]
    single_type = spec.get("shape_type", shape_type)
    if single_type == "circle":
        default_radius = radius if len(station_lines[station]) == 1 else transfer_radius
        if isinstance(default_radius, (int, float)):
            r = spec.get("r", default_radius)
            return Circle(x, y, r)
        elif isinstance(default_radius, list):
            rx = spec.get("rx", default_radius[0])
            ry = spec.get("ry", default_radius[1])
            assert len(default_radius) == 2, default_radius
            return Ellipse(x, y, rx, ry)
        else:
            assert False, default_radius
    elif single_type == "rectangle":
        assert width is not None and height is not None and\
               transfer_width is not None and transfer_height is not None, (width, height, transfer_width, transfer_height)
        w = spec.get("w", width if len(station_lines[station]) == 1 else transfer_width)
        h = spec.get("h", height if len(station_lines[station]) == 1 else transfer_height)
        r = spec.get("r", radius if len(station_lines[station]) == 1 else transfer_radius)
        return Rectangle(x, y, w, h, r or 0)
    else:
        assert False, single_type


def parse_map(map_file: str, station_lines: dict[str, set[Line]]) -> Map | None:
    """ Parse a single map JSON5 file """
    assert os.path.exists(map_file), map_file
    with open(map_file) as fp:
        map_dict = pyjson5.decode_io(fp)

    path = os.path.join(os.path.dirname(map_file), map_dict["path"])
    if not os.path.exists(path):
        print(f"Warning: map path {path} does not exist, ignoring...")
        return None
    shape_type = map_dict.get("shape_type", "circle")
    radius = map_dict["radius"]
    width = map_dict.get("width")
    height = map_dict.get("height")
    transfer_radius = map_dict.get("transfer_radius", radius)
    transfer_width = map_dict.get("transfer_width", width)
    transfer_height = map_dict.get("transfer_height", height)
    coords: dict[str, Shape | None] = {}
    path_coords: dict[str, Shape | None] = {}
    for station, spec in map_dict["coordinates"].items():
        if station not in station_lines:
            print(f"Warning: unknown station {station} ignored!")
            continue
        if spec is not None and "path_coords" in spec:
            if spec["path_coords"] is None:
                path_coords[station] = None
            else:
                path_coords[station] = parse_coords(
                    station, spec["path_coords"], station_lines, shape_type=shape_type,
                    radius=radius, transfer_radius=transfer_radius,
                    width=width, height=height, transfer_width=transfer_width, transfer_height=transfer_height
                )
        if spec is None or ("x" not in spec and "y" not in spec):
            coords[station] = None
            continue
        coords[station] = parse_coords(
            station, spec, station_lines, shape_type=shape_type, radius=radius, transfer_radius=transfer_radius,
            width=width, height=height, transfer_width=transfer_width, transfer_height=transfer_height
        )

    map_obj = Map(map_file, map_dict["name"], path, radius, transfer_radius, coords, path_coords)
    map_obj.font_size = map_dict.get("font_size")
    map_obj.transfer_font_size = map_dict.get("transfer_font_size")
    return map_obj


def get_all_maps(city: City) -> dict[str, Map]:
    """ Get all the maps present """
    # Construct station → lines mapping
    res: dict[str, Map] = {}
    for map_file in glob(os.path.join(city.root, "maps", "*.json5")):
        map_obj = parse_map(map_file, city.station_lines)
        if map_obj is not None:
            res[map_obj.name] = map_obj
    return res
