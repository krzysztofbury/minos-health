"""Release tests judge what the host tools do, not how fast the machine runs.

The tools bound a transition by the clock and each Docker call by a timeout.
Under load a healthy fixture then fails like a broken release (#556). Here only
the tool's own waits pass time, so an unhealthy container still reaches its
limit and a slow machine reaches none. Only a command that outlasts the hang
guard moves the clock too.
"""

import threading
import time
from typing import Protocol, cast, final

# Why: ends a hung child process; an overloaded machine must not reach it.
HANG_GUARD_S = 600


@final
class HostClock:
    strftime = staticmethod(time.strftime)
    gmtime = staticmethod(time.gmtime)

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("sleep length must be non-negative")
        self.now += seconds


class _Run(Protocol):
    def __call__(self, arguments: list[str], timeout_s: float) -> str: ...


class _BoundedCommand(Protocol):
    def __call__(
        self, arguments: list[str], *, timeout_s: float | None = None
    ) -> dict[str, object]: ...


class _HostModule(Protocol):
    COMPOSE_TIMEOUT_S: float
    time: object
    run: _Run
    bounded_command: _BoundedCommand


def ignore_machine_speed(module: object) -> None:
    """Change a loaded copy of ``validation_host``, never the imported module."""
    host = cast(_HostModule, module)
    run, bounded_command = host.run, host.bounded_command
    clock = HostClock()

    def patient_run(arguments: list[str], timeout_s: float) -> str:
        del timeout_s
        return run(arguments, HANG_GUARD_S)

    def patient_command(
        arguments: list[str], *, timeout_s: float | None = None
    ) -> dict[str, object]:
        del timeout_s
        finished = threading.Event()

        def end_hung_command() -> None:
            # Why: repeats, as a jump before the command reads the clock ends nothing.
            while not finished.wait(HANG_GUARD_S):
                clock.sleep(host.COMPOSE_TIMEOUT_S)

        # Why: with a frozen clock an open output pipe would be read forever.
        guard = threading.Thread(target=end_hung_command)
        guard.start()
        try:
            return bounded_command(arguments)
        finally:
            finished.set()
            guard.join()

    host.time = clock
    host.run = patient_run
    host.bounded_command = patient_command
