from dataclasses import dataclass


@dataclass(frozen=True)
class PipelineBenchmark:
    name: str
    target_seconds: float


DEFAULT_BENCHMARKS = [
    PipelineBenchmark(name="signal_to_draft", target_seconds=60.0),
    PipelineBenchmark(name="signal_to_send", target_seconds=180.0),
]

