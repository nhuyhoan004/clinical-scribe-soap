"""Provider-independent speech-to-text pipeline for recorded clinical audio."""

from src.stt.contracts import FinalTranscription
from src.stt.orchestrator import STTOrchestrator

__all__ = ["FinalTranscription", "STTOrchestrator"]
