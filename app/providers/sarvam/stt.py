"""RED stub: replaced by the real Saaras client in the GREEN commit."""


STT_PATH = "/speech-to-text"


class Transcript:
    pass


class SarvamSTT:
    def __init__(self, client) -> None:
        self._client = client

    async def transcribe(self, audio, **kwargs):
        return None
