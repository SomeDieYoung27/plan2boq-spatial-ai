"""
The engine-facing projection of an ElementGraph.

The BOQ engine only ever sees ElementView objects: type, level, props, spec and status.
Geometry and source references are deliberately absent. If the engine ever needs them,
the Element Graph is missing a property. Add it there instead.
"""
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

from .schema import (
    OPENING_TYPES,
    ElementGraph,
    FaceRoom,
    GenericProps,
    MepProps,
    OpeningProps,
    RoomProps,
    Spec,
    StructuralProps,
    WallFace,
    WallProps,
)


@dataclass(frozen=True)
class ElementView:
    uid: str
    type: str
    level: str
    level_name: str
    name: Optional[str]
    props: object  # WallProps | OpeningProps | RoomProps | StructuralProps | MepProps | GenericProps
    spec: Spec
    status: str
    confidence: float

    @property
    def label(self) -> str:
        return self.name or f"{self.type}-{self.uid[:8]}"


@dataclass
class ElementGraphView:
    elements: List[ElementView]
    _openings_by_host: Dict[str, List[ElementView]] = field(default_factory=dict)
    _faces_by_room: Dict[str, List[Tuple[ElementView, WallFace, FaceRoom]]] = field(default_factory=dict)
    _by_uid: Dict[str, ElementView] = field(default_factory=dict)
    _framing: Dict[str, List[ElementView]] = field(default_factory=dict)
    _plumbing_by_room: Dict[str, List[ElementView]] = field(default_factory=dict)
    _typical: Dict[str, List[ElementView]] = field(default_factory=dict)

    def __post_init__(self):
        for el in self.elements:
            self._by_uid[el.uid] = el
            if el.type == "beam" and isinstance(el.props, StructuralProps):
                for support in el.props.supports:
                    self._framing.setdefault(support, []).append(el)
            if isinstance(el.props, MepProps) and el.props.system == "plumbing":
                if el.props.typical:
                    self._typical.setdefault(el.props.typical, []).append(el)
                elif el.type == "fixture" and el.props.room_uid:
                    self._plumbing_by_room.setdefault(el.props.room_uid, []).append(el)
            if el.type in OPENING_TYPES and isinstance(el.props, OpeningProps) and el.props.host_wall:
                self._openings_by_host.setdefault(el.props.host_wall, []).append(el)
            if el.type == "wall" and isinstance(el.props, WallProps):
                for face in el.props.faces:
                    for part in face.rooms:
                        self._faces_by_room.setdefault(part.room, []).append((el, face, part))

    def get(self, uid: Optional[str]) -> Optional[ElementView]:
        return self._by_uid.get(uid) if uid else None

    def openings_in(self, wall_uid: str) -> List[ElementView]:
        return list(self._openings_by_host.get(wall_uid, []))

    def faces_of(self, room_uid: str) -> List[Tuple[ElementView, WallFace, FaceRoom]]:
        """The parts of wall faces that look onto this room: (wall, face, part)."""
        return list(self._faces_by_room.get(room_uid, []))

    def framing_into(self, uid: str) -> List[ElementView]:
        """The beams whose ends sit on this column (or main beam)."""
        return list(self._framing.get(uid, []))

    def plumbing_in_room(self, room_uid: str) -> List[ElementView]:
        """Sanitary fittings drawn in this room (not on a typical detail)."""
        return list(self._plumbing_by_room.get(room_uid, []))

    def typical_plumbing(self, room_type: str) -> List[ElementView]:
        """Fixtures and pipes on typical details of this room type."""
        return list(self._typical.get(room_type, []))

    def of_type(self, *types: str) -> Iterable[ElementView]:
        return (e for e in self.elements if e.type in types)

    @classmethod
    def from_graph(cls, graph: ElementGraph, statuses: Iterable[str]) -> "ElementGraphView":
        allowed = set(statuses)
        level_names = {lv.uid: lv.name for lv in graph.levels}
        views = [
            ElementView(
                uid=e.uid,
                type=e.type,
                level=e.level,
                level_name=level_names.get(e.level, e.level),
                name=e.name,
                props=e.props,
                spec=e.spec,
                status=e.status,
                confidence=e.confidence,
            )
            for e in graph.elements
            if e.status in allowed
        ]
        return cls(elements=views)


__all__ = ["ElementView", "ElementGraphView", "WallProps", "OpeningProps", "RoomProps", "StructuralProps",
           "MepProps", "GenericProps"]
