from dataclasses import dataclass


@dataclass(frozen=True)
class Office:
    name: str
    utc_offset: int


OFFICES = {
    o.name: o
    for o in [
        Office("Copenhagen", 1),
        Office("Athens", 2),
        Office("London", 0),
        Office("Praia", -1),
        Office("Noronha", -2),
        Office("Buenos Aires", -3),
        Office("New York", -5),
        Office("Karachi", 5),
    ]
}
