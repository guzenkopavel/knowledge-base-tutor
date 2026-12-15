import asyncio,threading,time
import pytest
from voice_analysis.worker import NativeSlot

async def test_timed_out_native_work_keeps_its_slot_and_never_queues_more():
    slot=NativeSlot();release=threading.Event();entered=threading.Event()
    def work():entered.set();release.wait(1);return {'status':'aligned'}
    try:
        assert await slot.run(work,timeout=.01)=={'status':'deadline'}
        assert entered.is_set()
        assert await slot.run(lambda:pytest.fail('must not start'))=={'status':'busy'}
        release.set()
        for _ in range(50):
            if not slot.busy:break
            await asyncio.sleep(.01)
        assert await slot.run(lambda:{'status':'aligned'})=={'status':'aligned'}
    finally:release.set();slot.close()

async def test_cancelled_await_does_not_release_running_native_work():
    slot=NativeSlot();release=threading.Event()
    try:
        task=asyncio.create_task(slot.run(lambda:release.wait(1)))
        await asyncio.sleep(.02);task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        assert slot.busy
        assert await slot.run(lambda:None)=={'status':'busy'}
    finally:release.set();slot.close()
