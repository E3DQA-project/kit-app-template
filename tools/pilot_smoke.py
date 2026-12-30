"""Run inside Kit via ./run_pilot.sh --no-window --exec "$PWD/tools/pilot_smoke.py".

Exercise the live widget models and navigation callbacks without entering scoring.
Use the normal MOS launcher with the same --exec option to check the legacy prompt.
"""

import asyncio
import gc
import traceback

import carb.settings
import omni.kit.app

from nycu.mos_app_extension import MosAppExtension


async def smoke():
    app = omni.kit.app.get_app()

    async def settle():
        for _ in range(8):
            await app.next_update_async()

    try:
        await settle()
        await settle()
        ext = next(obj for obj in gc.get_objects() if isinstance(obj, MosAppExtension))
        if not carb.settings.get_settings().get_as_bool("/exts/nycu.mos_app_extension/pilot"):
            assert ext._prompt_win.visible and ext._pilot is None
            print("LEGACY PASS", flush=True)
            app.post_quit()
            return

        pilot = ext._pilot
        assert pilot.window.visible and ext._prompt_win is None
        for language in ("zh-TW", "en"):
            session = pilot.session_id
            pilot._choose(language)
            await settle()
            pilot.name.set_value("   ")
            assert not pilot.next_button.enabled
            pilot._advance()
            assert pilot.page == 1
            pilot.name.set_value(" Demo 測試 ")
            assert pilot.next_button.enabled
            pilot._advance()
            await settle()
            pilot._show(1)
            await settle()
            assert pilot.name.get_value_as_string() == "Demo 測試"
            for page in range(2, 7):
                pilot._advance()
                await settle()
                assert pilot.page == page and pilot.next_button is not None
                assert pilot.session_id == session and pilot.language == language
                if page in (3, 4):
                    assert pilot.example is None and pilot.next_button.enabled
                    pilot._advance()
                    await settle()
                    assert pilot.example is not None and not pilot.example.revealed
                    pilot._back()
                    await settle()
                    assert pilot.page == page and pilot.example is None
                    pilot._advance()
                    await settle()
                if page in (3, 4, 6):
                    example = pilot.example
                    assert not example.next.enabled
                    pilot._advance()
                    assert pilot.page == page
                    await example.task
                    assert not example.failed
                    example.proceed()
                    await example.task
                    assert example.revealed and example.next.enabled
                else:
                    assert pilot.example is None
            assert pilot.practice_task is None and pilot.practice is None
            assert not ext._scenes and not ext._participant and not ext._scoring_win
            pilot._restart()
            await settle()
            assert pilot.session_id != session and not pilot.name.get_value_as_string()
        print("PILOT PASS", flush=True)
    except Exception:
        traceback.print_exc()
        app.post_quit(1)
        return
    app.post_quit()


asyncio.ensure_future(smoke())
