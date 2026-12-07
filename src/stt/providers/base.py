from typing import Protocol

from src.stt.contracts import AsrTranscript, FinalizedAudioAsset


class FileTranscriber(Protocol):
    async def transcribe(self, audio: FinalizedAudioAsset) -> AsrTranscript: ...
