"""Which firmware(s) can a transfer target, and does the user need to be asked?

Implements the "skip the destination dialog when there is only one choice" rule and the
"Remember my choice" behaviour from the product spec.  Pure logic, fully unit-tested.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

from podbridge.device_manager.models import DeviceInfo


class Destination(enum.Enum):
    APPLE = "apple"
    ROCKBOX = "rockbox"
    BOTH = "both"


@dataclass(frozen=True)
class DestinationResolution:
    destination: Destination | None  # set when no question is needed
    options: tuple[Destination, ...]  # what the dialog should offer
    needs_dialog: bool

    @property
    def impossible(self) -> bool:
        return not self.options


def available_destinations(device: DeviceInfo) -> tuple[Destination, ...]:
    apple = device.apple.ipod_control_present
    rockbox = device.rockbox.installed
    if apple and rockbox:
        return (Destination.APPLE, Destination.ROCKBOX, Destination.BOTH)
    if apple:
        return (Destination.APPLE,)
    if rockbox:
        return (Destination.ROCKBOX,)
    return ()


# Destinations PodBridge can actually write to. Apple is Experimental (audio only, one iPod verified).
IMPLEMENTED: frozenset[Destination] = frozenset({Destination.ROCKBOX, Destination.APPLE, Destination.BOTH})


def resolve_destination(
    device: DeviceInfo,
    remembered: Destination | None = None,
    implemented: frozenset[Destination] | None = None,
) -> DestinationResolution:
    options = available_destinations(device)
    if implemented is not None:
        options = tuple(o for o in options if o in implemented)
    if not options:
        return DestinationResolution(None, (), needs_dialog=False)
    if len(options) == 1:
        return DestinationResolution(options[0], options, needs_dialog=False)
    if remembered in options:
        return DestinationResolution(remembered, options, needs_dialog=False)
    return DestinationResolution(None, options, needs_dialog=True)
