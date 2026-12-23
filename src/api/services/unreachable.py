"""When a source cannot be reached at all, the jobs that ask it for hundreds of things stop early."""

# Things in a row that nobody answered for. Each takes a minute of timeouts, so a full run would last over a day.
UNREACHABLE_LIMIT = 5


class SourceUnreachable(RuntimeError):
    """No connection or no answer in time. Any other failure is about the one thing asked for."""
