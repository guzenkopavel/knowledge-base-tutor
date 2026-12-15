"""One native CPU slot; cancelling an await never releases running native work."""
import asyncio,time
from concurrent.futures import ThreadPoolExecutor

class NativeSlot:
    def __init__(self):
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='voice-analysis')
        self.busy=False;self.closed=False;self.last_native_ms=0

    async def run(self,fn,*,timeout=2.5):
        if self.busy or self.closed:return {'status':'busy'}
        self.busy=True;at=time.monotonic()
        future=asyncio.get_running_loop().run_in_executor(self.pool,fn)
        def finished(f):
            self.busy=False;self.last_native_ms=round((time.monotonic()-at)*1000)
            if not f.cancelled():f.exception()
        future.add_done_callback(finished)
        try:return await asyncio.wait_for(asyncio.shield(future),timeout)
        except TimeoutError:return {'status':'deadline'}

    def close(self):
        self.closed=True;self.pool.shutdown(wait=False,cancel_futures=True)
