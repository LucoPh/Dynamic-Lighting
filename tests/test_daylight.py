from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pytest
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResultType as F
from homeassistant.helpers import translation
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

D = "daylight_lighting"
A, B, C, X = "light.a", "light.b", "light.c", "light.white"
SW, NS = "switch.daylight_lighting_automatic_adjustment", "switch.daylight_lighting_night_mode"
MAN, CUR, RST = "sensor.daylight_lighting_manual_lights", "sensor.daylight_lighting_current_period", "button.daylight_lighting_reset_manual_changes"

class Env:
    def __init__(s, hass, freezer): s.h, s.f, s.calls = hass, freezer, []
    def put(s, l, state="on", b=100, k=4500, mode="color_temp"):
        white = l == X
        at = {"supported_color_modes": ["brightness"] if white else ["color_temp", "xy"], "friendly_name": l[6:].upper()}
        if not white: at |= {"min_color_temp_kelvin": 2300 if l == B else 2000, "max_color_temp_kelvin": 6500}
        if state == "on":
            at |= {"brightness": round(b * 2.55), "color_mode": "brightness" if white else mode}
            if not white: at["color_temp_kelvin"] = k if mode == "color_temp" else None
        s.h.states.async_set(l, state, at)
    async def turn_on(s, call):
        d = call.data
        for l in ([d["entity_id"]] if isinstance(d["entity_id"], str) else d["entity_id"]):
            s.calls.append((l, d["brightness_pct"], d.get("color_temp_kelvin"), d["transition"]))
            old = s.h.states.get(l).attributes
            s.put(l, b=(old["brightness"] / 2.55 + d["brightness_pct"]) / 2, k=int(((old.get("color_temp_kelvin") or 4500) + (d.get("color_temp_kelvin") or 4500)) / 2))
            s.put(l, b=d["brightness_pct"], k=(d.get("color_temp_kelvin") or 4500) + 12)
    def take(s): c, s.calls = s.calls, []; return c
    async def at(s, day, hm, sec=0):
        h, m = map(int, hm.split(":"))
        s.f.move_to(datetime(2026, 12, day, h, m, sec, tzinfo=ZoneInfo("Europe/Amsterdam")))
        async_fire_time_changed(s.h); await s.h.async_block_till_done()
    async def plus(s, n):
        await s.h.async_block_till_done(); s.f.tick(n); async_fire_time_changed(s.h); await s.h.async_block_till_done()
    def manual(s): return s.h.states.get(MAN).attributes["lights"]
    async def call(s, dom, srv, e): await s.h.services.async_call(dom, srv, {"entity_id": e}, blocking=True); await s.h.async_block_till_done()

@pytest.fixture
async def env(hass, freezer):
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    e = Env(hass, freezer)
    await e.at(28, "12:00")
    for l in (A, B, C, X): e.put(l)
    hass.states.async_set("light.room", "on", {"entity_id": {B, C}, "is_hue_group": True})
    hass.states.async_set("event.bed", "2026-01-01T00:00:00")
    hass.services.async_register("light", "turn_on", e.turn_on)
    return e

async def install(hass, night=None, lumens=None):
    fl = hass.config_entries.flow
    r = await fl.async_init(D, context={"source": "user"})
    assert r["step_id"] == "period"
    def sug(r): return {k.schema: k.description["suggested_value"] for k in r["data_schema"].schema if k.description and "suggested_value" in k.description}
    v = sug(r); assert v["name"] == "Day" and v["add_another"]
    r = await fl.async_configure(r["flow_id"], v | {"lights": []}); assert r["errors"] == {"lights": "no_lights"}
    r = await fl.async_configure(r["flow_id"], v | {"lights": [A, "light.room", X]})
    v = sug(r); assert v["name"] == "Evening" and v["lights"] == [A, B, C, X] and not v["add_another"], v
    assert r["description_placeholders"]["added"] == "Day"
    r = await fl.async_configure(r["flow_id"], v); assert r["step_id"] == "night"
    v = sug(r); assert v["night_end"] == "06:00:00"
    r = await fl.async_configure(r["flow_id"], v | {"night_triggers": ["event.bed"]} | (night or {})); assert r["step_id"] == "lumens"
    r = await fl.async_configure(r["flow_id"], {"dimming_curve": 2} | (lumens or {})); assert r["type"] is F.CREATE_ENTRY
    await hass.async_block_till_done()
    return r["result"]

async def test_day(hass, env):
    e = env
    entry = await install(hass, lumens={"A (light.a)": 1600, "B (light.b)": 800})
    assert [s.title for s in entry.subentries.values()] == ["Day", "Evening"]
    assert sorted(e.take()) == [(A, 71, 4500, 10), (B, 100, 4500, 10), (C, 100, 4500, 10), (X, 100, None, 10)]
    assert hass.states.get(CUR).state == "Day"
    # nothing during the day
    for m in range(1, 5): await e.plus(60)
    assert not e.take() and e.manual() == []
    e.put(C, "off")
    # evening fade minute by minute: small steps, no light falsely manual, off stays off
    n = {A: 0, B: 0}; last = {}
    for m in range(0, 245):
        await e.at(28, f"{18 + m // 60}:{m % 60:02}")
        for l, b, k, t in e.take():
            assert l != C and t == 10
            if l in n: n[l] += 1
            if l in last: assert abs(last[l][0] - b) <= 3 and abs((last[l][1] or 0) - (k or 0)) <= 70
            last[l] = (b, k)
        if m == 120: assert last[B] == (65, 3350) or abs(last[B][0] - 65) <= 2
    assert e.manual() == [] and last[A] == (21, 2200) and last[B] == (30, 2300) and last[X] == (30, None), last
    print("commands during fade", n)
    assert 30 < n[B] < 80
    # switch on
    e.put(C, "on", b=100); await hass.async_block_till_done()
    assert e.take() == [(C, 30, 2200, 1)]
    # held till the next morning
    await e.at(29, "03:00"); assert not e.take()
    await e.at(29, "06:00"); assert len(e.take()) == 4

async def test_night(hass, env):
    e = env; await install(hass); e.take()
    hass.states.async_set("event.bed", "2026-12-28T12:00:00"); await hass.async_block_till_done()
    assert hass.states.get(NS).state == "off"   # ignored by day
    await e.at(28, "21:00"); e.take(); await e.plus(20)
    e.put(A, b=90); await e.plus(20); assert e.manual() == [A]
    hass.states.async_set("event.bed", "2026-12-28T21:00:40"); await hass.async_block_till_done()
    assert hass.states.get(NS).state == "on" and e.manual() == [] and not e.take()
    for l in (A, B, C): e.put(l, "off")
    await e.plus(12); assert e.take() == [(X, 10, None, 10)]   # someone still up
    assert hass.states.get(CUR).state == "Night mode"
    await e.at(29, "03:00"); assert not e.take()
    e.put(A, b=90); await hass.async_block_till_done(); assert e.take() == [(A, 10, 2200, 1)]
    await e.at(29, "05:59"); assert not e.take()
    await e.at(29, "06:00"); assert sorted(e.take()) == [(A, 100, 4500, 10), (X, 100, None, 10)]
    assert hass.states.get(NS).state == "off"
    # next night without press: normal
    await e.at(29, "22:30"); assert (A, 30, 2200, 10) in e.take()
    await e.call("switch", "turn_on", NS); await e.plus(12); assert (A, 10, 2200, 10) in e.take()
    await e.call("switch", "turn_off", NS); assert (A, 30, 2200, 10) in e.take()

async def test_night_always(hass, env):
    e = env; await install(hass, {"night_mode": "always", "night_start": "23:00:00"}); e.take()
    assert hass.states.get(NS) is None
    await e.at(28, "22:59"); e.take(); await e.at(28, "23:00"); assert (A, 10, 2200, 10) in e.take()
    await e.at(29, "06:00"); assert (A, 100, 4500, 10) in e.take()

async def test_manual(hass, env):
    e = env; entry = await install(hass); e.take(); await e.plus(20)
    e.put(A, b=40); await e.plus(2); assert e.manual() == [A]
    e.put(B, mode="xy"); await e.plus(2); assert e.manual() == [A, B]
    e.put(C, b=98); await e.plus(2); assert e.manual() == [A, B]   # rounding
    await e.at(28, "20:00"); assert {c[0] for c in e.take()} == {C, X}
    e.put(A, "off"); await hass.async_block_till_done(); e.put(A, b=40); await hass.async_block_till_done(); assert not e.take()
    # change right after our own step is still noticed, and not overwritten by the next one
    e.put(C, b=5); await e.at(28, "20:00", 5); await e.at(28, "20:00", 16); assert C in e.manual()
    await e.plus(20); e.put(X, b=5); await hass.async_block_till_done(); await e.at(28, "20:30"); 
    assert X in e.manual() and not e.take()
    # survives a reload, reset button works
    assert await hass.config_entries.async_reload(entry.entry_id); await hass.async_block_till_done()
    assert e.manual() == [A, B, C, X] and not e.take()
    await e.call("button", "press", RST); assert len(e.take()) == 4 and e.manual() == []
    await e.plus(20); e.put(A, b=3); await e.plus(2); assert e.manual() == [A]
    await e.at(29, "06:00"); assert e.manual() == [] and (A, 100, 4500, 10) in e.take()
    # was down during reset time
    await e.plus(20); e.put(A, b=3); await e.plus(2); assert e.manual() == [A]
    assert await hass.config_entries.async_unload(entry.entry_id)
    await e.at(30, "09:00"); assert not e.take()
    assert await hass.config_entries.async_setup(entry.entry_id); await hass.async_block_till_done()
    assert e.manual() == [] and (A, 100, 4500, 10) in e.take()
    # pause
    await e.call("switch", "turn_off", SW); e.put(A, b=3); await e.plus(30); await e.at(30, "20:00"); assert not e.take() and e.manual() == []
    await e.call("switch", "turn_on", SW); assert (A, 65, 3350, 10) in e.take()
    # failure of one light doesn't stop others
    assert await hass.config_entries.async_remove(entry.entry_id)

async def test_edit(hass, env):
    e = env; entry = await install(hass); e.take()
    sf = hass.config_entries.subentries
    r = await sf.async_init((entry.entry_id, "period"), context={"source": "user"}); assert r["step_id"] == "user"
    r = await sf.async_configure(r["flow_id"], {"name": "Lunch", "lights": ["light.room"], "start": "11:00:00", "end": "13:00:00", "brightness_start": 40, "brightness_end": 80, "kelvin_start": 3000, "kelvin_end": 4000})
    assert r["type"] is F.CREATE_ENTRY; await hass.async_block_till_done()
    assert (B, 60, 3500, 10) in (c := e.take()) and (A, 100, 4500, 10) in c
    assert hass.states.get(CUR).state == "Day, Lunch"
    sid = next(s.subentry_id for s in entry.subentries.values() if s.title == "Lunch")
    r = await sf.async_init((entry.entry_id, "period"), context={"source": "reconfigure", "subentry_id": sid}); assert r["step_id"] == "reconfigure"
    r = await sf.async_configure(r["flow_id"], {"name": "Lunch2", "lights": [B], "start": "11:00:00", "end": "13:00:00", "brightness_start": 20, "brightness_end": 40, "kelvin_start": 3000, "kelvin_end": 4000})
    assert r["reason"] == "reconfigure_successful"; await hass.async_block_till_done()
    assert (B, 30, 3500, 10) in (c := e.take()) and (C, 100, 4500, 10) in c
    hass.config_entries.async_remove_subentry(entry, sid); await hass.async_block_till_done()
    assert (B, 100, 4500, 10) in e.take()
    o = hass.config_entries.options
    for step, inp in (("night", {"night_mode": "off", "night_start": "20:00:00", "night_end": "06:00:00", "night_brightness": 5, "night_kelvin": 2200}), ("manual", {"keep_manual": False, "reset_time": "05:00:00", "brightness_margin": 5, "kelvin_margin": 150}), ("lumens", {"A (light.a)": 400, "B (light.b)": 1600, "dimming_curve": 2})):
        r = await o.async_init(entry.entry_id); assert r["type"] is F.MENU
        r = await o.async_configure(r["flow_id"], {"next_step_id": step}); assert r["type"] is F.FORM
        r = await o.async_configure(r["flow_id"], inp); assert r["type"] is F.CREATE_ENTRY, r
        await hass.async_block_till_done()
    assert (B, 50, 4500, 10) in e.take() and entry.options["night_triggers"] == [] and entry.options["night_brightness"] == 5
    await e.plus(20); e.put(A, b=40); await e.plus(5); assert e.manual() == []
    r = await hass.config_entries.flow.async_init(D, context={"source": "user"}); assert r["reason"] == "single_instance_allowed"

async def test_start_with_unavailable(hass, env):
    e = env; await install(hass); e.take()
    e.put(A, "unavailable"); await hass.async_block_till_done(); e.put(A, b=100, k=2700); await hass.async_block_till_done()
    assert e.take() == [(A, 100, 4500, 1)]

async def test_one_bad_light(hass, env):
    e = env; await install(hass); await e.plus(20); e.take()
    async def bad(call):
        if call.data["entity_id"] == A or A in call.data["entity_id"]: raise RuntimeError("unreachable")
        await e.turn_on(call)
    hass.services.async_register("light", "turn_on", bad)
    await e.at(28, "20:00"); assert {c[0] for c in e.take()} == {B, C, X}
