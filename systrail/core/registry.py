"""Generic plug-in registry (Registry + Factory patterns).

Collectors, log sources and text-to-speech engines register themselves with a decorator; the
composition root then instantiates them by name without importing each class explicitly::

    COLLECTORS = Registry("collector")

    @COLLECTORS.register("cpu")
    class CpuCollector(Collector): ...

    collector = COLLECTORS.create("cpu", fs=fs)
"""

from __future__ import annotations

from typing import Callable, Dict, Generic, Iterator, List, Tuple, Type, TypeVar

T = TypeVar("T")


class Registry(Generic[T]):
    """Ordered name -> class mapping with a registration decorator."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self._items: Dict[str, Type[T]] = {}

    def register(self, name: str) -> Callable[[Type[T]], Type[T]]:
        """Class decorator registering the class under ``name`` (names must be unique)."""

        def decorator(cls: Type[T]) -> Type[T]:
            if name in self._items and self._items[name] is not cls:
                raise ValueError(f"{self.kind} {name!r} is already registered")
            self._items[name] = cls
            return cls

        return decorator

    def get(self, name: str) -> Type[T]:
        try:
            return self._items[name]
        except KeyError:
            raise KeyError(f"unknown {self.kind}: {name!r} (known: {', '.join(self._items)})") from None

    def create(self, name: str, *args: object, **kwargs: object) -> T:
        """Instantiate the class registered under ``name``."""
        return self.get(name)(*args, **kwargs)

    def names(self) -> List[str]:
        return list(self._items)

    def items(self) -> List[Tuple[str, Type[T]]]:
        return list(self._items.items())

    def __contains__(self, name: object) -> bool:
        return name in self._items

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)
