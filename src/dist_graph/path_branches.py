#!/usr/bin/env python
# -*- coding: utf-8 -*-

""" Resolve parallel line choices without enumerating Graphillion paths """

# Libraries
from dataclasses import dataclass
from itertools import combinations, product

from graphillion import GraphSet  # type: ignore

from src.city.line import Line
from src.dist_graph.adaptor import to_line_graph
from src.dist_graph.shortest_path import Graph

StationPair = tuple[str, str]
LineChoices = dict[StationPair, Line | None]


def station_pair(start: str, end: str) -> StationPair:
    """ Canonical key for an undirected universe edge """
    return (start, end) if start <= end else (end, start)


def edge_options(graph: Graph) -> dict[StationPair, dict[Line | None, int]]:
    """ Collect available owners and weights, matching to_universe's direction merge """
    result: dict[StationPair, dict[Line | None, int]] = {}
    for start, edges in graph.items():
        for (end, line), distance in edges.items():
            options = result.setdefault(station_pair(start, end), {})
            options[line] = max(options.get(line, distance), distance)
    return result


@dataclass
class PathBranch:
    """ A compressed family of paths with fixed owners for ambiguous edges """

    paths: GraphSet
    choices: LineChoices


def exclude_unavailable_edges(paths: GraphSet, graph: Graph) -> GraphSet:
    """ Exclude station pairs with no allowed line or virtual transfer remaining """
    allowed = edge_options(graph)
    forbidden = [[(edge[0], edge[1])] for edge in GraphSet.universe()
                 if station_pair(edge[0], edge[1]) not in allowed]
    return paths.non_supergraphs(GraphSet(forbidden)) if forbidden else paths


def create_branches(paths: GraphSet, graph: Graph, *, mode: str, line_sensitive: bool) -> list[PathBranch]:
    """ Branch only on ambiguous edges; unconstrained objectives need one assignment """
    if not paths:
        return []
    ambiguous = {edge: options for edge, options in edge_options(graph).items() if len(options) > 1}
    if not line_sensitive:
        choose = min if mode == "min" else max
        return [PathBranch(paths, {
            edge: choose(options, key=options.__getitem__) for edge, options in ambiguous.items()
        })]
    # A shared edge on a pruned tail cannot affect any candidate. In particular,
    # do not multiply the branches for terminal overlaps outside the endpoints.
    ambiguous = {edge: options for edge, options in ambiguous.items() if paths.including(edge)}
    return [PathBranch(paths, dict(zip(ambiguous, owners))) for owners in product(*ambiguous.values())]


def union_paths(branches: list[PathBranch]) -> GraphSet:
    """ Count/filter station paths without counting overlapping assignments twice """
    if len(branches) == 1:
        return branches[0].paths
    result = GraphSet()
    for branch in branches:
        result = result | branch.paths
    return result


def line_edges(line: Line, choices: LineChoices) -> list[list[StationPair]]:
    """ Singleton patterns for the intervals this branch actually assigns to a line """
    return [pattern for pattern in to_line_graph(line) if all(
        choices.get(station_pair(start, end), line) is line for start, end in pattern
    )]


def include_line(branches: list[PathBranch], line: Line) -> list[PathBranch]:
    """ Apply inclusion to every branch; the caller skips only if all branches fail """
    result = []
    for branch in branches:
        paths = branch.paths.supergraphs(GraphSet(line_edges(line, branch.choices)))
        if paths:
            result.append(PathBranch(paths, branch.choices))
    return result


def transfer_patterns(station: str, graph: Graph, choices: LineChoices) -> list[list[StationPair]]:
    """ Forbidden two-edge turns between different physical lines at a station """
    neighbors: dict[str, Line | None] = {}
    for end, line in graph.get(station, {}):
        edge = station_pair(station, end)
        if edge not in choices or choices[edge] is line:
            neighbors[end] = line
    return [[(start, station), (station, end)]
            for (start, first), (end, second) in combinations(neighbors.items(), 2)
            if first is not None and second is not None and first is not second]


def best_path(
    branches: list[PathBranch], graph: Graph, *, mode: str
) -> tuple[list[StationPair], LineChoices]:
    """ Extract at most one optimum per branch, never enumerate its candidate set """
    options = edge_options(graph)
    universe_edges = [(edge[0], edge[1]) for edge in GraphSet.universe()]
    best: tuple[int, list[StationPair], LineChoices] | None = None
    for branch in branches:
        if not branch.paths:
            continue
        weights = {edge: owners[branch.choices[edge]] if edge in branch.choices else next(iter(owners.values()))
                   for edge, owners in options.items()}
        iterator_weights = {
            (start, end): weights[station_pair(start, end)] for start, end in universe_edges
            if station_pair(start, end) in weights
        }
        iterator = branch.paths.min_iter(iterator_weights) if mode == "min" else branch.paths.max_iter(iterator_weights)
        pairs = next(iterator)
        distance = sum(weights[station_pair(start, end)] for start, end in pairs)
        if best is None or (distance < best[0] if mode == "min" else distance > best[0]):
            best = distance, pairs, branch.choices
    if best is None:
        raise ValueError("No paths satisfy the requested constraints")
    return best[1], best[2]
