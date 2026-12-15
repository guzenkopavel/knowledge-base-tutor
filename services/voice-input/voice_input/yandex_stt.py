"""SpeechKit v3 streaming transcription; Smart Turn retains turn ownership."""
import asyncio
import grpc
from yandex.cloud.ai.stt.v3 import stt_pb2 as pb, stt_service_pb2_grpc as rpc
from pipecat.frames.frames import InterimTranscriptionFrame, TranscriptionFrame, ErrorFrame
from pipecat.services.stt_service import STTService
from pipecat.services.settings import STTSettings
from pipecat.transcriptions.language import Language
from pipecat.utils.time import time_now_iso8601


def transcript_frame(response,offset_ms=0):
    event=response.WhichOneof('Event')
    # Refinements describe the same final segment. Emitting both would append it twice.
    if event not in ('partial','final'):return None
    alternatives=getattr(response,event).alternatives
    if not alternatives or not alternatives[0].text.strip():return None
    if offset_ms:
        for alternative in alternatives:
            alternative.start_time_ms+=offset_ms;alternative.end_time_ms+=offset_ms
    cls=TranscriptionFrame if event=='final' else InterimTranscriptionFrame
    kwargs={'finalized':True} if event=='final' else {}
    return cls(alternatives[0].text,'user',time_now_iso8601(),language=Language.RU,
        result=response,**kwargs)


class YandexSTTService(STTService):
    # SpeechKit permits five minutes per stream. Renew between complete turns.
    MAX_STREAM_SECONDS=240
    WRITE_TIMEOUT_SECONDS=3
    def __init__(self,*,api_key,model='general'):
        super().__init__(sample_rate=16000,settings=STTSettings(model=model,language=Language.RU))
        self._key=api_key;self._channel=None;self._stream=None;self._reader=None
        self._closing=False;self._failed=False
        self._total_bytes=0;self._stream_bytes=0;self._stream_offset_ms=0
        self._write_lock=asyncio.Lock()

    async def setup(self,setup):
        await super().setup(setup)
        await self._connect()

    async def _connect(self):
        self._closing=False;self._failed=False
        self._stream_bytes=0;self._stream_offset_ms=round(self._total_bytes/32)
        self._channel=grpc.aio.secure_channel('stt.api.cloud.yandex.net:443',grpc.ssl_channel_credentials())
        try:
            await asyncio.wait_for(self._channel.channel_ready(),5)
            self._stream=rpc.RecognizerStub(self._channel).RecognizeStreaming(
                metadata=(('authorization','Api-Key '+self._key),))
            options=pb.StreamingOptions(recognition_model=pb.RecognitionModelOptions(
                model=self._settings.model,
                audio_format=pb.AudioFormatOptions(raw_audio=pb.RawAudio(
                    audio_encoding=pb.RawAudio.LINEAR16_PCM,sample_rate_hertz=self.sample_rate,audio_channel_count=1)),
                text_normalization=pb.TextNormalizationOptions(
                    text_normalization=pb.TextNormalizationOptions.TEXT_NORMALIZATION_DISABLED,
                    literature_text=False,profanity_filter=False),
                language_restriction=pb.LanguageRestrictionOptions(
                    restriction_type=pb.LanguageRestrictionOptions.WHITELIST,language_code=['ru-RU']),
                audio_processing_type=pb.RecognitionModelOptions.REAL_TIME),
                eou_classifier=pb.EouClassifierOptions(external_classifier=pb.ExternalEouClassifier()))
            await asyncio.wait_for(self._stream.write(pb.StreamingRequest(session_options=options)),
                self.WRITE_TIMEOUT_SECONDS)
            # Establish authorization before marking the local pipeline ready.
            initial=await asyncio.wait_for(self._stream.read(),5)
            if initial is grpc.aio.EOF:raise RuntimeError('SpeechKit closed before ready')
            self._reader=self.create_task(self._receive())
        except asyncio.CancelledError:
            await self._disconnect()
            raise
        except Exception:
            await self._disconnect()
            raise RuntimeError('SpeechKit STT: не удалось подключиться. Проверьте ключ, права и сеть.') from None

    async def _error(self):
        if self._closing or self._failed:return
        self._failed=True
        # gRPC details can contain provider metadata; expose only our safe message.
        await self.push_frame(ErrorFrame(error='SpeechKit STT недоступен. Повторите звонок.'))

    async def _receive(self):
        try:
            while not self._closing:
                response=await self._stream.read()
                if response is grpc.aio.EOF:
                    await self._error();return
                frame=transcript_frame(response,self._stream_offset_ms)
                if frame:await self.push_frame(frame)
        except asyncio.CancelledError:raise
        except Exception:await self._error()

    async def run_stt(self,audio):
        if await self._send(pb.StreamingRequest(chunk=pb.AudioChunk(data=audio))):
            self._total_bytes+=len(audio);self._stream_bytes+=len(audio)
            if self._stream_bytes>=self.MAX_STREAM_SECONDS*32000 and not self._need_reconnect:
                await self._request_reconnect()
        yield None

    async def _send(self,request):
        # VAD system frames and audio data frames can arrive concurrently.
        async with self._write_lock:
            stream=self._stream
            if self._closing or self._failed or not stream:return False
            try:
                await asyncio.wait_for(stream.write(request),self.WRITE_TIMEOUT_SECONDS)
                return True
            except Exception:
                stream.cancel();await self._error();return False

    async def _handle_vad_user_stopped_speaking(self,frame):
        await super()._handle_vad_user_stopped_speaking(frame)
        # Finalize an ASR segment at a local acoustic pause, never the user's
        # entire thought. Smart Turn still owns the complete-turn decision.
        await self._send(pb.StreamingRequest(eou=pb.Eou()))

    async def _do_reconnect(self):
        await self._disconnect()
        await self._connect()

    async def _disconnect(self):
        self._closing=True
        if self._stream:self._stream.cancel();self._stream=None
        if self._reader:
            await self.cancel_task(self._reader);self._reader=None
        if self._channel:
            await self._channel.close();self._channel=None

    async def cancel(self,frame):
        await self._disconnect()
        await super().cancel(frame)

    async def stop(self,frame):
        await self._disconnect()
        await super().stop(frame)

    async def cleanup(self):
        await self._disconnect()
        await super().cleanup()
