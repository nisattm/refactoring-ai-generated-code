"""A garage that follows tool/umlgen/samples/parking.mmd: the reference code of the UML conformance tests (#296)."""

from __future__ import annotations

from abc import ABC, abstractmethod


class Vehicle(ABC):
    def __init__(self, plate: str):
        self.plate = plate

    @abstractmethod
    def size(self) -> int: ...


class Car(Vehicle):
    def size(self) -> int:
        return 1


class Truck(Vehicle):
    def __init__(self, plate: str, axles: int = 2):
        super().__init__(plate)
        self.axles = axles

    def size(self) -> int:
        return 1 + self.axles // 2


class Spot:
    def __init__(self, number: int, capacity: int = 1):
        self.number = number
        self.capacity = capacity

    def fits(self, vehicle: Vehicle) -> bool:
        return vehicle.size() <= self.capacity


class Garage:
    def __init__(self, capacities: list[int]):
        self.spots = [Spot(n, c) for n, c in enumerate(capacities, 1)]
        self.parked: dict[str, tuple[Vehicle, Spot]] = {}

    def park(self, vehicle: Vehicle) -> int:
        taken = {spot.number for _, spot in self.parked.values()}
        for spot in self.spots:
            if spot.number not in taken and spot.fits(vehicle):
                self.parked[vehicle.plate] = (vehicle, spot)
                return spot.number
        raise LookupError("no free spot")

    def leave(self, plate: str) -> Vehicle:
        return self.parked.pop(plate)[0]

    def free_spots(self) -> int:
        return len(self.spots) - len(self.parked)
