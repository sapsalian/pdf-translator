"""추출·번역·조판이 함께 쓰는 자료 구조."""
from __future__ import annotations

from dataclasses import dataclass, field

Box = tuple[float, float, float, float]


def union(boxes) -> Box:
    boxes = list(boxes)
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def mark(x: float, y: float) -> tuple[int, int]:
    return round(x * 2), round(y * 2)


def place(item) -> Box:
    return item.spot or item.box


def contains(outer: Box, inner: Box, tol: float = 1.0) -> bool:
    """inner의 중심이 outer 안에 있는가."""
    cx, cy = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    return outer[0] - tol <= cx <= outer[2] + tol and outer[1] - tol <= cy <= outer[3] + tol


@dataclass(frozen=True)
class Style:
    """글자의 겉모습. 위치나 앞 글자와의 간격은 스타일이 아니다."""
    bold: bool = False
    italic: bool = False
    mono: bool = False
    color: int = 0
    script: int = 0          # 1 위첨자, -1 아래첨자
    link: int | None = None  # Page.links의 번호


@dataclass
class Char:
    c: str
    box: Box
    x: float          # 기준선 위의 시작점
    y: float
    size: float
    font: str
    style: Style
    math: bool = False
    ink: Box | None = None          # 실제로 잉크가 묻는 영역(수식 글자만)
    origin: tuple[float, float] = (0.0, 0.0)      # PDF에 적힌 기준점


@dataclass
class Line:
    chars: list[Char]
    box: Box
    y: float          # 기준선
    size: float       # 가장 많이 쓰인 글자 크기

    @property
    def text(self) -> str:
        return "".join(c.c for c in self.chars)


@dataclass
class Atom:
    """번역하지 않고 원본 모습 그대로 옮겨 그리는 조각(문장 속 수식)."""
    page: int
    box: Box
    y: float          # 원본 기준선
    text: str
    marks: frozenset = frozenset()      # 여기 속한 글자들의 기준점. 조각을 떠낼 때 다른 글자를 걸러 낸다


@dataclass
class Para:
    id: str
    page: int
    kind: str                       # title heading body list caption footnote abstract author ref
    lines: list[Line]
    box: Box
    size: float
    base: Style
    align: str = "justify"          # justify left center
    indent: float = 0.0             # 첫 줄 들여쓰기
    left: float = 0.0               # 단 왼쪽 끝에서 문단 전체가 들어간 정도
    gap: float = 0.0                # 앞 요소와의 세로 간격
    frame: int = 0                  # 속한 틀 번호(본문 흐름)
    text: str = ""                  # 태그가 붙은 원문
    styles: dict[int, Style] = field(default_factory=dict)
    atoms: dict[int, Atom] = field(default_factory=dict)
    continues: str | None = None    # 앞 단·앞쪽에서 이어진 문단이면 그 id
    rules: list[Box] = field(default_factory=list)     # 글 밑에 그은 밑줄
    room: Box | None = None         # 표의 칸이 쓸 수 있는 자리
    spot: Box | None = None         # 번역문을 놓을 자리(원래 자리와 다를 때)


@dataclass
class Fixed:
    """원본 그대로 두는 영역. movable이면 본문과 함께 흐른다(별도 줄 수식)."""
    page: int
    kind: str                       # table figure equation furniture
    box: Box
    movable: bool = False
    gap: float = 0.0
    frame: int = 0
    spot: Box | None = None
    marks: frozenset = frozenset()



@dataclass
class Page:
    number: int
    width: float
    height: float
    paras: list[Para]
    fixed: list[Fixed]
    frames: list[Box]               # 본문이 차례로 흘러가는 틀
    flow: list[Para | Fixed]        # 읽는 순서
    links: list[dict]
    origins: list[float] = field(default_factory=list)      # 좌우를 뒤집기 전 틀의 왼쪽 끝


@dataclass
class Document:
    path: str
    body_size: float
    leading: float
    serif: bool
    pages: list[Page]
