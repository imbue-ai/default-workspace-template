from pathlib import Path

from supervisord_client.data_types import SupervisorMethod


class SupervisorError(Exception):
    """A call to supervisord over its control socket did not succeed."""


class SupervisorUnreachableError(SupervisorError, OSError):
    """supervisord could not be asked over its control socket, or its answer could not be read."""

    def __init__(
        self, method: SupervisorMethod, socket_path: Path, reason: str
    ) -> None:
        self.method = method
        self.socket_path = socket_path
        self.reason = reason
        super().__init__(f"cannot reach supervisord at {socket_path}: {reason}")


class SupervisorFaultError(SupervisorError):
    """supervisord answered with a fault (supervisor.xmlrpc.Faults): an unknown program, a spawn error, ..."""

    def __init__(
        self, method: SupervisorMethod, fault_code: int, fault_string: str
    ) -> None:
        self.method = method
        self.fault_code = fault_code
        self.fault_string = fault_string
        super().__init__(f"supervisord refused {method}: {fault_string}")
