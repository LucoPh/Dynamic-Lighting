from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pytest
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResultType as F
from homeassistant.helpers import translation
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

D = "dynamic_lighting"
A, B, C, X = "light.a", "light.b", "light.c", "light.white"
SW, NS = "switch.dynamic_lighting_automatic_adjustment", "switch.dynamic_lighting_night_mode"
MAN, CUR, RST = "sensor.dynamic_lighting_manual_lights", "sensor.dynamic_lighting_current_period", "button.dynamic_lighting_reset_manual_changes"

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

def _sug(r): return {str(k): k.description["suggested_value"] for k in r["data_schema"].schema if k.description and "suggested_value" in k.description}
def _times(r):
    """What the screen with times shows, as the interface would send it back."""
    out = {}
    for slot, sec in r["data_schema"].schema.items():
        v = {str(k): k.description["suggested_value"] for k in sec.schema.schema if k.description and k.description["suggested_value"] is not None}
        v["use"] = next(k for k in sec.schema.schema if str(k) == "use").default()
        assert sec.options["collapsed"] is not v["use"]
        out[str(slot)] = v
    return out

async def install(hass, night=None, lumens=None):
    fl = hass.config_entries.flow; sug = _sug
    r = await fl.async_init(D, context={"source": "user"}); fid = r["flow_id"]
    assert r["step_id"] == "times"; t = _times(r)
    assert len(t) == 6 and [k for k, v in t.items() if v["use"]] == ["period_1", "period_2"]
    r = await fl.async_configure(fid, {k: v | {"use": False} for k, v in t.items()}); assert r["errors"] == {"base": "no_periods"}
    r = await fl.async_configure(fid, t | {"period_3": {"use": True, "name": "X"}}); assert r["errors"] == {"base": "incomplete"}
    r = await fl.async_configure(fid, t)
    v = sug(r); assert r["step_id"] == "settings" and r["description_placeholders"] == {"name": "Day", "start": "06:00", "end": "18:00", "number": "1", "total": "2"}
    r = await fl.async_configure(fid, v | {"lights": []}); assert r["errors"] == {"lights": "no_lights"}
    r = await fl.async_configure(fid, v | {"lights": [A, "light.room", X]})
    v = sug(r); assert r["description_placeholders"]["name"] == "Evening" and v["lights"] == [A, B, C, X] and v["brightness_end"] == 30, v
    r = await fl.async_configure(fid, v); assert r["step_id"] == "night"
    assert r["type"] is F.MENU
    night = night or {"mode": "signal"}
    r = await fl.async_configure(r["flow_id"], {"next_step_id": "night_" + night["mode"]})
    if night["mode"] != "off":
        fields = {str(k) for k in r["data_schema"].schema}
        v = sug(r)
        if night["mode"] == "signal":
            assert fields == {"night_start", "night_end", "night_brightness", "night_kelvin", "night_triggers", "go_back"} and v["night_end"] == "06:00:00"
            v |= {"night_triggers": ["event.bed"]}
        else:
            assert fields == {"night_start", "night_end", "night_brightness", "night_kelvin", "go_back"} and v["night_end"] == "06:00:00"
        r = await fl.async_configure(r["flow_id"], v | {k: x for k, x in night.items() if k != "mode"})
    assert r["type"] is F.MENU and r["step_id"] == "match"
    if lumens is None: r = await fl.async_configure(r["flow_id"], {"next_step_id": "finish"})
    else:
        r = await fl.async_configure(r["flow_id"], {"next_step_id": "lumens"})
        r = await fl.async_configure(r["flow_id"], {"dimming_curve": 2} | lumens)
    assert r["type"] is F.CREATE_ENTRY, r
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
    e = env; await install(hass, {"mode": "always", "night_start": "23:00:00"}); e.take()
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
    r = await sf.async_configure(r["flow_id"], {"name": "Lunch", "customize_lights": False, "lights": ["light.room"], "start": "11:00:00", "end": "13:00:00", "brightness_start": 40, "brightness_end": 80, "kelvin_start": 3000, "kelvin_end": 4000})
    assert r["type"] is F.CREATE_ENTRY; await hass.async_block_till_done()
    assert (B, 60, 3500, 10) in (c := e.take()) and (A, 100, 4500, 10) in c
    assert hass.states.get(CUR).state == "Day, Lunch"
    sid = next(s.subentry_id for s in entry.subentries.values() if s.title == "Lunch")
    r = await sf.async_init((entry.entry_id, "period"), context={"source": "reconfigure", "subentry_id": sid}); assert r["type"] is F.MENU
    r = await sf.async_configure(r["flow_id"], {"next_step_id": "period"}); assert r["step_id"] == "period"
    r = await sf.async_configure(r["flow_id"], {"name": "Lunch2", "lights": [B], "start": "11:00:00", "end": "13:00:00", "brightness_start": 20, "brightness_end": 40, "kelvin_start": 3000, "kelvin_end": 4000})
    assert r["type"] is F.MENU and r["description_placeholders"]["status"]; await hass.async_block_till_done()
    assert (B, 30, 3500, 10) in (c := e.take()) and (C, 100, 4500, 10) in c
    hass.config_entries.async_remove_subentry(entry, sid); await hass.async_block_till_done()
    assert (B, 100, 4500, 10) in e.take()
    o = hass.config_entries.options
    for path, inp in ((("night", "night_always"), {"night_start": "23:00:00", "night_end": "05:00:00", "night_brightness": 5, "night_kelvin": 2200}),
                      (("night", "night_off"), None), (("manual", "manual_keep"), {"reset_time": "05:00:00", "brightness_margin": 5, "kelvin_margin": 150}), (("manual", "manual_ignore"), None),
                      (("lumens",), {"A (light.a)": 400, "B (light.b)": 1600, "dimming_curve": 2})):
        r = await o.async_init(entry.entry_id)
        for p in path:
            assert r["type"] is F.MENU; r = await o.async_configure(r["flow_id"], {"next_step_id": p})
        if inp: assert r["type"] is F.FORM; r = await o.async_configure(r["flow_id"], inp)
        await hass.async_block_till_done()
        assert r["type"] is F.MENU and r["step_id"] == "init" and r["description_placeholders"]["status"], r
        r = await o.async_configure(r["flow_id"], {"next_step_id": "done"}); assert r["type"] is F.CREATE_ENTRY
        await hass.async_block_till_done()
    assert "go_back" not in entry.options
    assert entry.options["night_mode"] == "off" and entry.options["night_start"] == "23:00:00" and entry.options["keep_manual"] is False and entry.options["reset_time"] == "05:00:00"
    assert (B, 50, 4500, 10) in e.take() and entry.options["night_brightness"] == 5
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

def _v(b0, b1, k0, k1): return {"brightness_start": b0, "brightness_end": b1, "kelvin_start": k0, "kelvin_end": k1}

N = {"brightness_start": "Brightness at the start", "brightness_end": "Brightness at the end", "kelvin_start": "Color temperature at the start", "kelvin_end": "Color temperature at the end"}
def _shown(r):
    """Default values and collapsed state per light, as the form shows them."""
    return {str(k): ({str(f): f.default() for f in s.schema.schema}, s.options["collapsed"]) for k, s in r["data_schema"].schema.items() if str(k) != "go_back"}
def _lv(*v): return {N[k]: x for k, x in _v(*v).items()}

async def test_individual_lights_later(hass, env):
    e = env; entry = await install(hass, lumens={"A (light.a)": 1600, "B (light.b)": 800}); e.take()
    sf = hass.config_entries.subentries
    sid = next(s.subentry_id for s in entry.subentries.values() if s.title == "Evening")
    ctx = {"source": "reconfigure", "subentry_id": sid}
    async def opened():
        r = await sf.async_init((entry.entry_id, "period"), context=ctx)
        return await sf.async_configure(r["flow_id"], {"next_step_id": "lights"})
    r = await opened(); shown = _shown(r); shared = _lv(100, 30, 4500, 2200)
    assert list(shown) == ["A (light.a)", "B (light.b)", "C (light.c)", "WHITE (light.white)"] and all(x == (shared, True) for k, x in shown.items() if "white" not in k)
    assert shown["WHITE (light.white)"] == ({N[k]: shared[N[k]] for k in ("brightness_start", "brightness_end")}, True)
    r = await sf.async_configure(r["flow_id"], {k: x[0] for k, x in shown.items()} | {"A (light.a)": _lv(50, 10, 3000, 2400), "C (light.c)": _lv(80, 80, 4000, 4000)})
    assert r["type"] is F.MENU and r["description_placeholders"]["status"]; await hass.async_block_till_done()
    assert set(entry.subentries[sid].data["individual"]) == {A, C}
    await e.plus(20); e.take()
    await e.at(28, "20:00"); assert sorted(e.take()) == [(A, 30, 2700, 10), (B, 65, 3350, 10), (C, 80, 4000, 10), (X, 65, None, 10)]
    # changing the period keeps own values, dropping a light forgets them
    r = await sf.async_init((entry.entry_id, "period"), context=ctx); r = await sf.async_configure(r["flow_id"], {"next_step_id": "period"})
    await sf.async_configure(r["flow_id"], {"name": "Evening", "lights": [A, B], "start": "18:00:00", "end": "22:00:00"} | _v(100, 40, 4500, 2200)); await hass.async_block_till_done()
    assert set(entry.subentries[sid].data["individual"]) == {A}
    c = e.take(); assert (A, 30, 2700, 10) in c and (B, 70, 3350, 10) in c and (C, 100, 4500, 10) in c
    r = await opened(); shown = _shown(r); assert shown["A (light.a)"] == (_lv(50, 10, 3000, 2400), False) and shown["B (light.b)"][1]
    await sf.async_configure(r["flow_id"], dict.fromkeys(shown, _lv(100, 40, 4500, 2200))); await hass.async_block_till_done()
    assert entry.subentries[sid].data["individual"] == {} and (A, 49, 3350, 10) in e.take()

async def test_individual_lights_in_setup(hass, env):
    e = env; fl = hass.config_entries.flow
    r = await fl.async_init(D, context={"source": "user"}); fid = r["flow_id"]
    base = {"lights": [A, B], "start": "07:30:00", "end": "18:00:00"} | _v(100, 100, 4500, 4500)
    r = await fl.async_configure(fid, _times(r) | {"period_1": {"use": True, "name": "Day", "start": "07:30:00", "end": "18:00:00"}})
    r = await fl.async_configure(fid, {"lights": [A, B], "customize_lights": True} | _v(100, 100, 4500, 4500)); assert r["step_id"] == "lights"
    r = await fl.async_configure(fid, {"A (light.a)": _lv(100, 100, 4500, 4500), "B (light.b)": _lv(40, 40, 3000, 3000)}); assert _sug(r)["customize_lights"] is False
    r = await fl.async_configure(fid, _sug(r)); assert r["step_id"] == "night"
    r = await fl.async_configure(fid, {"next_step_id": "night_signal"}); v = _sug(r); assert v["night_end"] == "07:30:00"
    r = await fl.async_configure(fid, v | {"night_start": "21:30:00", "night_brightness": 5})
    r = await fl.async_configure(fid, {"next_step_id": "finish"}); await hass.async_block_till_done()
    assert sorted(e.take()) == [(A, 100, 4500, 10), (B, 40, 3000, 10)]
    entry = r["result"]; assert entry.options["reset_time"] == "07:30:00"
    # the button only counts between the two times
    await e.at(28, "21:00"); await e.call("switch", "turn_on", NS); assert hass.states.get(NS).state == "off"
    await e.at(28, "22:00"); await e.call("switch", "turn_on", NS); assert hass.states.get(NS).state == "on"
    await e.at(29, "07:29"); assert hass.states.get(NS).state == "on"
    e.take(); await e.at(29, "07:30"); assert hass.states.get(NS).state == "off" and (B, 40, 3000, 10) in e.take()
    # and when adding a period later
    sf = hass.config_entries.subentries
    await e.at(29, "12:00"); e.take()
    r = await sf.async_init((entry.entry_id, "period"), context={"source": "user"})
    r = await sf.async_configure(r["flow_id"], base | {"name": "Lunch", "customize_lights": True, "start": "11:00:00", "end": "13:00:00"})
    r = await sf.async_configure(r["flow_id"], {"A (light.a)": _lv(20, 40, 3000, 3000), "B (light.b)": _lv(100, 100, 4500, 4500)}); assert r["type"] is F.CREATE_ENTRY
    await hass.async_block_till_done(); assert (A, 30, 3000, 10) in e.take()

async def test_back_in_setup(hass, env):
    fl = hass.config_entries.flow
    r = await fl.async_init(D, context={"source": "user"}); fid = r["flow_id"]
    async def go(x): return await fl.async_configure(fid, x)
    async def menu(x): return await go({"next_step_id": x})
    def name(r): return r["description_placeholders"]["name"]
    t = _times(r) | {"period_3": {"use": True, "name": "Late", "start": "23:00:00", "end": "23:30:00"}}
    # back is possible before choosing lights
    r = await go(t); assert "lights" not in _sug(r); r = await go(_sug(r) | {"go_back": True}); assert r["step_id"] == "times"
    r = await go(t); r = await go(_sug(r)); assert r["errors"] == {"lights": "no_lights"}
    v = _sug(r) | {"lights": [A, B]}
    r = await go(v | {"customize_lights": True}); own = {"A (light.a)": _lv(20, 20, 3000, 3000), "B (light.b)": _lv(100, 100, 4500, 4500)}
    # from the lights back to the period, and on again: nothing is lost
    r = await go(own | {"go_back": True}); assert r["step_id"] == "settings" and name(r) == "Day" and _sug(r)["customize_lights"]
    r = await go(_sug(r) | {"customize_lights": True}); assert _shown_lights(r)["A (light.a)"] == (_lv(20, 20, 3000, 3000), False)
    r = await go(own); assert name(r) == "Evening"
    # one period back
    r = await go(_sug(r) | {"go_back": True}); assert name(r) == "Day" and _sug(r)["customize_lights"]
    # and back to the times, where a period is dropped
    r = await go(_sug(r) | {"go_back": True}); assert r["step_id"] == "times" and _times(r)["period_3"]["name"] == "Late"
    r = await go(_times(r) | {"period_2": _times(r)["period_2"] | {"use": False}}); assert name(r) == "Day" and _sug(r)["lights"] == [A, B]
    r = await go(_sug(r)); r = await go(own); assert name(r) == "Late" and r["description_placeholders"]["total"] == "2"
    r = await go(_sug(r)); assert r["step_id"] == "night"
    r = await menu("last_period"); assert name(r) == "Late"
    r = await go(_sug(r)); r = await menu("night_always"); n = {"night_start": "23:00:00", "night_end": "07:00:00", "night_brightness": 7, "night_kelvin": 2000}
    r = await go(n | {"go_back": True}); assert r["step_id"] == "night"
    r = await menu("night_always"); r = await go(n); assert r["step_id"] == "match"
    r = await menu("night"); r = await menu("night_always"); assert _sug(r)["night_brightness"] == 7
    r = await go(n | {"night_brightness": 8})
    r = await menu("lumens"); r = await go({"dimming_curve": 2, "go_back": True}); assert r["step_id"] == "match"
    r = await menu("finish"); entry = r["result"]; await hass.async_block_till_done()
    assert [(s.title, s.data["start"], sorted(s.data.get("individual", {}))) for s in entry.subentries.values()] == [("Day", "06:00:00", [A]), ("Late", "23:00:00", [])]
    assert entry.options["night_brightness"] == 8 and entry.options["night_mode"] == "always" and "go_back" not in entry.options
    assert all(not {"go_back", "customize_lights", "use"} & set(s.data) for s in entry.subentries.values())

def _shown_lights(r):
    return {str(k): ({str(f): f.default() for f in s.schema.schema}, s.options["collapsed"]) for k, s in r["data_schema"].schema.items() if str(k) != "go_back"}

async def test_back_in_settings(hass, env):
    entry = await install(hass); o = hass.config_entries.options; before = dict(entry.options)
    r = await o.async_init(entry.entry_id); fid = r["flow_id"]; assert not r["description_placeholders"]["status"]
    for menu, form, inp in (("night", "night_signal", {"night_start": "01:00:00", "night_end": "02:00:00", "night_brightness": 50, "night_kelvin": 3000}), ("manual", "manual_keep", {"reset_time": "01:00:00", "brightness_margin": 9, "kelvin_margin": 500})):
        r = await o.async_configure(fid, {"next_step_id": menu}); r = await o.async_configure(fid, {"next_step_id": form})
        r = await o.async_configure(fid, inp | {"go_back": True}); assert r["step_id"] == menu
        r = await o.async_configure(fid, {"next_step_id": "init"}); assert r["step_id"] == "init"
    r = await o.async_configure(fid, {"next_step_id": "lumens"}); r = await o.async_configure(fid, {"dimming_curve": 3, "go_back": True}); assert r["step_id"] == "init"
    assert dict(entry.options) == before
    # two changes in one go
    for m, f in (("night", "night_off"), ("manual", "manual_ignore")):
        await o.async_configure(fid, {"next_step_id": m}); r = await o.async_configure(fid, {"next_step_id": f}); assert r["step_id"] == "init"; await hass.async_block_till_done()
    assert entry.options["night_mode"] == "off" and not entry.options["keep_manual"] and entry.state is config_entries.ConfigEntryState.LOADED
    # period
    sf = hass.config_entries.subentries; sub = list(entry.subentries.values())[1]
    r = await sf.async_init((entry.entry_id, "period"), context={"source": "reconfigure", "subentry_id": sub.subentry_id}); fid = r["flow_id"]
    r = await sf.async_configure(fid, {"next_step_id": "period"})
    r = await sf.async_configure(fid, _sug(r) | {"name": "X", "go_back": True}); assert r["step_id"] == "reconfigure"
    r = await sf.async_configure(fid, {"next_step_id": "lights"}); keep = {k: x[0] for k, x in _shown_lights(r).items()}
    r = await sf.async_configure(fid, {k: {f: 2000 if "Color" in f else 1 for f in v} for k, v in keep.items()} | {"go_back": True}); assert r["step_id"] == "reconfigure"
    assert entry.subentries[sub.subentry_id].title == "Evening" and entry.subentries[sub.subentry_id].data == sub.data
    r = await sf.async_configure(fid, {"next_step_id": "period"}); r = await sf.async_configure(fid, _sug(r) | {"name": "Late"}); await hass.async_block_till_done()
    assert r["step_id"] == "reconfigure" and r["description_placeholders"]["name"] == "Late"
    r = await sf.async_configure(fid, {"next_step_id": "done"}); assert r["reason"] == "done"

@pytest.mark.parametrize("found", [True, False])
async def test_take_over(hass, env, found, monkeypatch):
    """Settings of the previous name are taken over, also if its folder is gone."""
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry, MockModule, mock_integration, mock_platform
    unloaded = []
    if found:
        async def setup(hass, entry): return True
        async def unload(hass, entry): unloaded.append(1); return True
        mock_integration(hass, MockModule("daylight_lighting", async_setup_entry=setup, async_unload_entry=unload)); mock_platform(hass, "daylight_lighting.config_flow", None)
        class OldFlow(config_entries.ConfigFlow): VERSION = 1
        monkeypatch.setitem(config_entries.HANDLERS, "daylight_lighting", OldFlow)
    period = {"lights": [A, B], "start": "06:00:00", "end": "18:00:00", "individual": {B: _v(40, 40, 3000, 3000)}} | _v(90, 90, 4000, 4000)
    old = MockConfigEntry(domain="daylight_lighting", title="Dynamic Lighting", options={"night_mode": "always", "night_start": "23:00:00", "night_end": "05:00:00", "night_brightness": 7},
        subentries_data=[{"data": period, "subentry_type": "period", "title": "Day", "unique_id": None}])
    old.add_to_hass(hass); await hass.config_entries.async_setup(old.entry_id); await hass.async_block_till_done()
    if found: assert old.state is config_entries.ConfigEntryState.LOADED, (old.state, old.reason)
    er.async_get(hass).async_get_or_create("switch", "daylight_lighting", "x", config_entry=old)
    r = await hass.config_entries.flow.async_init(D, context={"source": "user"}); assert r["type"] is F.MENU
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "take_over"}); await hass.async_block_till_done()
    new = r["result"]; assert new.state is config_entries.ConfigEntryState.LOADED and new.data == {}
    assert dict(new.options) == dict(old.options) and [(s.title, dict(s.data)) for s in new.subentries.values()] == [("Day", period)]
    assert not hass.config_entries.async_entries("daylight_lighting") and bool(unloaded) == found
    assert not [e for e in er.async_get(hass).entities.values() if e.platform == "daylight_lighting"]
    assert sorted(env.take()) == [(A, 90, 4000, 10), (B, 40, 3000, 10)] and hass.states.get(CUR).state == "Day"
    assert await hass.config_entries.async_reload(new.entry_id)

async def test_start_from_scratch(hass, env):
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    MockConfigEntry(domain="daylight_lighting").add_to_hass(hass); fl = hass.config_entries.flow
    r = await fl.async_init(D, context={"source": "user"}); fid = r["flow_id"]
    r = await fl.async_configure(fid, {"next_step_id": "times"}); r = await fl.async_configure(fid, _times(r))
    r = await fl.async_configure(fid, _sug(r) | {"lights": [A]}); r = await fl.async_configure(fid, _sug(r))
    r = await fl.async_configure(fid, {"next_step_id": "night_off"}); assert hass.config_entries.async_entries("daylight_lighting")
    r = await fl.async_configure(fid, {"next_step_id": "finish"}); await hass.async_block_till_done()
    assert not hass.config_entries.async_entries("daylight_lighting") and r["result"].data == {} and len(r["result"].subentries) == 2

async def test_brightness_only(hass, env):
    """Each light shows and gets what it supports."""
    e = env; entry = await install(hass); await e.plus(20); e.take()
    hass.states.async_set("light.plug", "on", {"supported_color_modes": ["onoff"], "color_mode": "onoff", "friendly_name": "Plug"})
    hass.states.async_set("light.rgb", "on", {"supported_color_modes": ["xy"], "color_mode": "xy", "brightness": 255, "friendly_name": "Rgb"})
    hass.states.async_set("light.gone", "unavailable", {"friendly_name": "Gone"})
    day = next(s for s in entry.subentries.values() if s.title == "Day")
    hass.config_entries.async_update_subentry(entry, day, data={**day.data, "lights": [A, X, "light.plug", "light.rgb", "light.gone"]}); await hass.async_block_till_done(); e.take()
    sf = hass.config_entries.subentries
    async def opened():
        r = await sf.async_init((entry.entry_id, "period"), context={"source": "reconfigure", "subentry_id": day.subentry_id})
        return await sf.async_configure(r["flow_id"], {"next_step_id": "lights"})
    hass.states.async_set("light.rgb", "on", {"supported_color_modes": ["xy"], "color_mode": "xy", "brightness": 255, "friendly_name": "Rgb"})
    r = await opened(); shown = _shown_lights(r)
    assert {k: len(v[0]) for k, v in shown.items()} == {"A (light.a)": 4, "WHITE (light.white)": 2, "Rgb (light.rgb)": 4, "Gone (light.gone)": 4}
    b = {N["brightness_start"]: 40, N["brightness_end"]: 40}
    r = await sf.async_configure(r["flow_id"], {k: v[0] for k, v in shown.items()} | {"WHITE (light.white)": b}); await hass.async_block_till_done()
    assert entry.subentries[day.subentry_id].data["individual"] == {X: {"brightness_start": 40, "brightness_end": 40}}
    assert (X, 40, None, 10) in e.take()
    # replaced by a bulb with color temperature: follows the period for that, and shows all fields
    hass.states.async_set(X, "on", {"supported_color_modes": ["color_temp"], "color_mode": "color_temp", "brightness": 255, "color_temp_kelvin": 3000, "friendly_name": "WHITE"})
    assert _shown_lights(await opened())["WHITE (light.white)"] == (b | {N["kelvin_start"]: 4500, N["kelvin_end"]: 4500}, False)
    c = entry.runtime_data.target(X, dt_util.now()); assert (c.brightness, c.kelvin) == (40, 4500)

@pytest.fixture
async def z2m(hass, env, mqtt_mock, monkeypatch):
    """Three lights in MQTT: two by Zigbee2MQTT (one brightness only) and one by something else."""
    import json
    from pytest_homeassistant_custom_component.common import async_fire_mqtt_message
    from custom_components.dynamic_lighting import controller
    monkeypatch.setattr(controller, "PREPARE_ALLOW_DELAY", 0)
    for n, modes, origin in (("lamp", ["color_temp"], "Zigbee2MQTT"), ("spot", ["brightness"], "Zigbee2MQTT"), ("other", ["color_temp"], "Tasmota")):
        c = {"~": "ignored", "name": None, "schema": "json", "unique_id": n, "command_topic": f"zigbee2mqtt/My {n}/set", "state_topic": f"zigbee2mqtt/My {n}", "brightness": True, "brightness_scale": 254,
             "supported_color_modes": modes, "device": {"identifiers": [n], "name": n}, "origin": {"name": origin}}
        async_fire_mqtt_message(hass, f"homeassistant/light/{n}/light/config", json.dumps(c))
    await hass.async_block_till_done()
    class Z:
        def state(s, n, **p): async_fire_mqtt_message(hass, f"zigbee2mqtt/My {n}", json.dumps(p))
        def take(s):
            out = [(c.args[0], json.loads(c.args[1])) for c in mqtt_mock.async_publish.call_args_list]; mqtt_mock.async_publish.reset_mock(); return out
    z = Z()
    for n in ("lamp", "spot", "other"): z.state(n, state="OFF")
    await hass.async_block_till_done(); return z

L_, S_, O_ = "light.lamp", "light.spot", "light.other"

async def test_prepare(hass, env, z2m):
    e = env; entry = await install(hass)
    for s in list(entry.subentries.values()): hass.config_entries.async_update_subentry(entry, s, data={**s.data, "lights": [L_, S_, O_, A]})
    await hass.async_block_till_done(); await e.at(28, "17:00"); assert z2m.take() == []   # off by default
    o = hass.config_entries.options
    r = await o.async_init(entry.entry_id); fid = r["flow_id"]; r = await o.async_configure(fid, {"next_step_id": "prepare"})
    assert r["description_placeholders"] == {"current": "None"}; r = await o.async_configure(fid, {"next_step_id": "prepare_choose"})
    sel = next(v for k, v in r["data_schema"].schema.items() if str(k) == "prepare"); assert [x["value"] for x in sel.config["options"]] == [L_, S_]
    r = await o.async_configure(fid, {"prepare": [L_, S_]}); assert r["step_id"] == "init"; await hass.async_block_till_done()
    lt, st = "zigbee2mqtt/My lamp/set", "zigbee2mqtt/My spot/set"; got = z2m.take()
    assert [p for t, p in got if t == lt] == [{"level_config": {"execute_if_off": True}, "color_options": {"execute_if_off": True}}, {"state": None, "brightness": 254, "color_temp": 222}]
    assert [p for t, p in got if t == st] == [{"level_config": {"execute_if_off": True}}, {"state": None, "brightness": 254}] and len(got) == 4
    # follows the evening in bigger steps, exact at the end, and never switches on
    got = []
    for m in range(0, 245): await e.at(28, f"{18 + m // 60}:{m % 60:02}"); got += z2m.take()
    lamp = [p for t, p in got if t == lt]; assert 8 < len(lamp) < 20 and lamp[-1] == {"state": None, "brightness": 76, "color_temp": 454} and all(p["state"] is None for _, p in got)
    assert {t for t, _ in got} == {lt, st} and hass.states.get(L_).state == "off"
    # switched on: normal setting as before, nothing is prepared
    e.calls.clear(); z2m.state("lamp", state="ON", brightness=76, color_temp=455, color_mode="color_temp"); await hass.async_block_till_done()
    assert z2m.take() == [(lt, {"state": "ON", "brightness": 76, "color_temp": 454, "transition": 1.0})]

async def test_prepare_after_off_night_manual_power(hass, env, z2m):
    from custom_components.dynamic_lighting.const import CONF_PREPARE
    e = env; entry = await install(hass)
    for s in list(entry.subentries.values()): hass.config_entries.async_update_subentry(entry, s, data={**s.data, "lights": [L_]})
    z2m.state("lamp", state="ON", brightness=254, color_temp=222, color_mode="color_temp"); await hass.async_block_till_done()
    await e.at(28, "22:30"); hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_PREPARE: [L_]}); await hass.async_block_till_done()
    c = entry.runtime_data; hass.states.async_set(L_, "on", {"supported_color_modes": ["color_temp"], "color_mode": "color_temp", "brightness": 76, "color_temp_kelvin": 2200}); await e.plus(20); z2m.take()
    def sets(): return [p for _, p in z2m.take() if "state" in p]
    off = {"supported_color_modes": ["color_temp"]}
    # bedside button while the light goes off: ready for the night, not for the evening
    hass.states.async_set("event.bed", "2026-12-28T22:30:30"); hass.states.async_set(L_, "off", off); await hass.async_block_till_done()
    await e.plus(6); assert sets() == []
    await e.plus(6); assert sets() == [{"state": None, "brightness": 25, "color_temp": 454}]
    await e.at(28, "23:30"); assert sets() == []
    await e.at(29, "06:00"); assert sets() == [{"state": None, "brightness": 254, "color_temp": 222}]
    # a manual light keeps its own value, until it is reset
    c.manual.add(L_); await e.at(29, "20:00"); assert sets() == []
    await e.call("button", "press", RST); assert sets() == [{"state": None, "brightness": 165, "color_temp": 298}]
    # after a power cut it is told again to accept changes
    hass.states.async_set(L_, "unavailable"); await hass.async_block_till_done(); await e.at(29, "20:30"); assert z2m.take() == []
    hass.states.async_set(L_, "off", off); await e.plus(6); assert "level_config" in z2m.take()[0][1]
    # switched off within the delay and on again: nothing is sent
    hass.states.async_set(L_, "on", off); await e.plus(1); hass.states.async_set(L_, "off", off); await e.plus(2); z2m.take(); hass.states.async_set(L_, "on", off); await e.plus(10); assert [p["state"] for _, p in z2m.take()] == ["ON"]
    # paused
    await e.call("switch", "turn_off", SW); hass.states.async_set(L_, "off", off); await e.plus(10); await e.at(29, "21:30"); assert z2m.take() == []

async def test_prepare_without_zigbee2mqtt(hass, env):
    entry = await install(hass); o = hass.config_entries.options
    r = await o.async_init(entry.entry_id); r = await o.async_configure(r["flow_id"], {"next_step_id": "prepare"}); assert r["step_id"] == "prepare_none"
    r = await o.async_configure(r["flow_id"], {"next_step_id": "init"}); assert r["step_id"] == "init"

async def test_changed_and_quickly_off(hass, env, z2m):
    """A change by hand counts, also if the light is switched off right after it."""
    e = env; entry = await install(hass)
    for s in list(entry.subentries.values()): hass.config_entries.async_update_subentry(entry, s, data={**s.data, "lights": [L_]})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "prepare": [L_]}); await hass.async_block_till_done()
    async def lamp(state, b=100, ct=222):
        z2m.state("lamp", **({"state": "ON", "brightness": round(b * 2.54), "color_temp": ct, "color_mode": "color_temp"} if state == "ON" else {"state": "OFF"})); await hass.async_block_till_done()
    async def cycle(day, hm, wait, b, before_off, ct=222):
        """Switch on, change by hand after a while, and switch off."""
        await e.at(day, hm); await lamp("ON"); await e.plus(wait); await lamp("ON", b, ct); await e.plus(before_off); await lamp("OFF"); z2m.take(); await e.plus(6)
        return e.manual(), z2m.take()
    # long after our last command, off within the second that the check takes... and a bit later
    for n, (wait, before_off) in enumerate(((120, 1), (120, 3), (3, 1), (3, 2), (10, 2))):
        m, sent = await cycle(28, f"12:{n * 5:02}", wait, 40, before_off); assert m == [L_] and sent == [], (wait, before_off, m, sent)
        # it keeps its value when switched on again
        await lamp("ON", 40); assert z2m.take() == []; await lamp("OFF")
        await e.call("button", "press", RST); await e.plus(6); assert e.manual() == []; z2m.take()
    # not changed: prepared as before
    m, sent = await cycle(28, "13:00", 30, 100, 3); assert m == [] and all(p["state"] is None for _, p in sent) and sent
    # only the color temperature
    m, sent = await cycle(28, "13:10", 30, 100, 2, ct=400); assert m == [L_] and sent == []

async def test_own_fade_and_quickly_off(hass, env):
    """Our own change is not mistaken for one by hand when the light goes off halfway."""
    e = env; await install(hass); await e.plus(30); await e.at(28, "22:30"); await e.plus(30); e.take()
    hass.services.async_register("light", "turn_on", lambda call: None)
    await e.at(29, "06:00"); await e.plus(3); e.put(A, b=60, k=3300); e.put(B, b=10, k=2300); await e.plus(3)   # A is halfway from 30 to 100, B was dimmed
    e.put(A, "off"); e.put(B, "off"); await hass.async_block_till_done(); assert e.manual() == [B]
    # fading to off: reports until the very end
    await e.call("button", "press", RST); await e.plus(30); e.put(C, b=100); await e.plus(30); await e.call("button", "press", RST); await e.plus(30)
    for b in (60, 30, 8): e.put(C, b=b); await hass.async_block_till_done(); await e.plus(0.3)
    e.put(C, "off"); await hass.async_block_till_done(); assert C not in e.manual()

async def test_prepare_all(hass, env, z2m):
    e = env; entry = await install(hass)
    for s in list(entry.subentries.values()): hass.config_entries.async_update_subentry(entry, s, data={**s.data, "lights": [L_, S_, O_, A]})
    await hass.async_block_till_done(); e.put(A, "off"); z2m.take(); o = hass.config_entries.options
    r = await o.async_init(entry.entry_id); fid = r["flow_id"]
    async def go(*steps):
        for s in steps: r = await o.async_configure(fid, {"next_step_id": s})
        await hass.async_block_till_done(); return r
    r = await go("prepare", "prepare_all"); assert r["step_id"] == "init"
    assert {t for t, p in z2m.take() if "state" in p} == {"zigbee2mqtt/My lamp/set", "zigbee2mqtt/My spot/set"}
    r = await go("prepare"); assert r["description_placeholders"] == {"current": "All lights"}
    r = await go("prepare_choose"); assert _sug(r)["prepare"] == [L_, S_]
    r = await o.async_configure(fid, {"prepare": [S_]}); await hass.async_block_till_done(); assert z2m.take() == []  # it was ready already
    r = await go("prepare"); assert r["description_placeholders"] == {"current": "1 chosen"}
    await go("prepare_off"); await e.at(28, "20:00"); assert z2m.take() == [] and entry.options["prepare"] == []

async def test_who_changed_it(hass, env):
    from homeassistant.core import Context
    e = env; await install(hass); e.take(); await e.plus(30)
    def put(l, ctx=None, state="on", **kw):
        e.put("light.tmp", state, **kw); s = hass.states.get("light.tmp"); hass.states.async_set(l, s.state, s.attributes, context=ctx)
    user, auto = Context(user_id="u"), Context(parent_id="p")
    # straight away when we are not adjusting: a user, an automation or a remote
    put(A, user, b=40); put(B, auto, b=40); put(C, b=40); await hass.async_block_till_done(); assert e.manual() == [A, B, C]
    await e.call("button", "press", RST); await e.plus(30); assert e.manual() == []; e.take()
    # halfway our own fade from 100 to 30: someone in Home Assistant counts at once, a remote only outside that range
    await e.at(28, "18:00"); await e.plus(30); await e.at(28, "22:30")
    hass.services.async_register("light", "turn_on", lambda call: None)
    await e.call("button", "press", RST)
    for l in (A, B, C): e.put(l, b=100)
    await e.plus(30); await e.call("button", "press", RST); await e.plus(30)
    await e.call("switch", "turn_off", SW); await e.call("switch", "turn_on", SW); assert e.manual() == []; await e.plus(3)
    put(A, Context(user_id="u"), b=60); put(B, b=60); put(C, b=5); await hass.async_block_till_done(); assert e.manual() == [A, C]
    await e.plus(15); await e.plus(2); assert e.manual() == [A, B, C]   # still at 60 when the fade is done
    # switching on by a user, followed by reports of the old value: not a change
    await e.call("button", "press", RST); on = Context(user_id="u"); put(A, state="off"); await hass.async_block_till_done()
    put(A, on, b=100); await hass.async_block_till_done(); put(A, on, b=90); await hass.async_block_till_done(); assert A not in e.manual()
    # fading to off, started in Home Assistant
    e.put(B, b=30, k=2200); await e.plus(30); await e.call("button", "press", RST); await e.plus(30)
    hass.services.async_register("light", "turn_off", lambda call: None); off = Context(user_id="u")
    await hass.services.async_call("light", "turn_off", {"entity_id": B, "transition": 5}, blocking=True, context=off)
    for b in (20, 10, 2): put(B, off, b=b, k=2200); await e.plus(2)
    put(B, off, state="off"); await hass.async_block_till_done(); assert B not in e.manual()

async def test_reset_individual_lights(hass, env):
    from homeassistant.exceptions import ServiceValidationError
    from homeassistant.helpers import entity_registry as er
    e = env; entry = await install(hass); await e.plus(30); e.take()
    def sw(l): return hass.states.get(f"switch.dynamic_lighting_{l[6:]}_automatic")
    assert [sw(l).state for l in (A, B, C, X)] == ["on"] * 4 and sw(A).attributes["friendly_name"] == "Dynamic Lighting A automatic" and sw(A).attributes["light"] == A
    for l in (A, B, C): e.put(l, b=40)
    await hass.async_block_till_done(); assert [sw(l).state for l in (A, B, C, X)] == ["off", "off", "off", "on"] and hass.states.get(MAN).attributes["names"] == ["A", "B", "C"]
    # one light
    await e.call("switch", "turn_on", sw(A).entity_id); assert e.take() == [(A, 100, 4500, 1)] and e.manual() == [B, C] and sw(A).state == "on"
    # several, also as a group; the rest stays
    e.put(X, b=40); await hass.async_block_till_done()
    async def act(**d): await hass.services.async_call(D, "reset_manual", d, blocking=True); await hass.async_block_till_done()
    await act(lights=["light.room"]); assert sorted(c[0] for c in e.take()) == [B, C] and e.manual() == [X]
    with pytest.raises(ServiceValidationError): await act(lights=["light.nope", X])
    assert e.manual() == [X]
    await act(); assert e.manual() == [] and len(e.take()) == 4
    # leave a light alone without changing it, until the next day
    await e.call("switch", "turn_off", sw(A).entity_id); assert e.manual() == [A]
    await e.at(28, "20:00"); assert A not in {c[0] for c in e.take()}
    await e.at(29, "06:00"); assert e.manual() == [] and sw(A).state == "on"
    # a light that leaves all periods loses its switch, and without manual changes there are none
    for s in list(entry.subentries.values()): hass.config_entries.async_update_subentry(entry, s, data={**s.data, "lights": [A, B]})
    await hass.async_block_till_done(); assert sw(C) is None and sw(A).state == "on"
    hass.config_entries.async_update_entry(entry, options={**entry.options, "keep_manual": False}); await hass.async_block_till_done()
    assert not [x for x in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id) if x.unique_id.count("light_automatic")]
    await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError): await act()

async def test_button_in_light_window(hass, env, hass_client_no_auth):
    from homeassistant.setup import async_setup_component
    from homeassistant.components import frontend
    assert await async_setup_component(hass, "http", {}); hass.data.setdefault(frontend.DATA_EXTRA_MODULE_URL, set()); hass.config.components.add("frontend")
    await install(hass); urls = [u for u in hass.data[frontend.DATA_EXTRA_MODULE_URL] if D in u]; assert len(urls) == 1 and "?v=" in urls[0]
    r = await (await hass_client_no_auth()).get(urls[0]); assert r.status == 200 and "more-info-light" in await r.text()
    def at(): return hass.states.get("switch.dynamic_lighting_a_automatic").attributes
    assert (at()["period"], at()["until"], at()["paused"]) == ("Day", "06:00", False)
    await env.at(28, "20:00"); assert at()["period"] == "Evening"
    await env.call("switch", "turn_on", NS); assert at()["period"] == "Night mode"
    await env.call("switch", "turn_off", SW); assert at()["paused"] is True

# The MQTT client of the test kit leaves a timer running
@pytest.mark.parametrize("expected_lingering_timers", [True])
async def test_zigbee2mqtt_group(hass, env, z2m):
    import json
    from pytest_homeassistant_custom_component.common import async_fire_mqtt_message
    G = "light.living"
    async_fire_mqtt_message(hass, "homeassistant/light/1/light/config", json.dumps({"name": None, "schema": "json", "unique_id": "g", "command_topic": "zigbee2mqtt/Living/set", "state_topic": "zigbee2mqtt/Living", "brightness": True,
        "supported_color_modes": ["color_temp"], "group": ["lamp", "spot"], "device": {"identifiers": ["g"], "name": "Living"}, "origin": {"name": "Zigbee2MQTT"}})); await hass.async_block_till_done()
    assert hass.states.get(G)
    # chosen in a form: replaced by its lights
    entry = await install(hass); sf = hass.config_entries.subentries; subs = list(entry.subentries.values())
    r = await sf.async_init((entry.entry_id, "period"), context={"source": "reconfigure", "subentry_id": subs[0].subentry_id}); r = await sf.async_configure(r["flow_id"], {"next_step_id": "period"})
    await sf.async_configure(r["flow_id"], _sug(r) | {"lights": [G, A]}); await hass.async_block_till_done()
    assert entry.subentries[subs[0].subentry_id].data["lights"] == [L_, S_, A]
    # saved as one light by an older version, with its own values
    hass.config_entries.async_update_subentry(entry, entry.subentries[subs[0].subentry_id], data={**subs[0].data, "lights": [G, A], "individual": {G: _v(40, 40, 3000, 3000)}})
    hass.config_entries.async_update_subentry(entry, subs[1], data={**subs[1].data, "lights": [A]}); await hass.async_block_till_done()
    c = entry.runtime_data; assert c.lights == [A, L_, S_]; t = c.target(L_, dt_util.now()); assert (t.brightness, t.kelvin) == (40, 3000)
    def sw(n): return hass.states.get(f"switch.dynamic_lighting_{n}_automatic")
    assert sw("living") is None and sw("lamp").attributes["groups"] == [G] and sw("spot").attributes["groups"] == [G] and sw("a").attributes["groups"] == []
    # only lights that are on get a command, and the group itself never does
    z2m.state("lamp", state="ON", brightness=254, color_temp=222, color_mode="color_temp"); await hass.async_block_till_done()
    assert {t for t, _ in z2m.take()} == {"zigbee2mqtt/My lamp/set"}
    await hass.services.async_call(D, "reset_manual", {"lights": [G]}, blocking=True)

@pytest.mark.parametrize("expected_lingering_timers", [True])
async def test_restart_does_not_repeat(hass, env, z2m):
    """After a restart, lights that are off are left alone if nothing changed."""
    e = env; entry = await install(hass)
    for s in list(entry.subentries.values()): hass.config_entries.async_update_subentry(entry, s, data={**s.data, "lights": [L_, S_]})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "prepare_all": True}); await hass.async_block_till_done(); assert len(z2m.take()) == 4
    # saving a setting that does not change these lights
    hass.config_entries.async_update_entry(entry, options={**entry.options, "kelvin_margin": 150}); await hass.async_block_till_done(); assert z2m.take() == []
    # a restart: lights are first unavailable or unknown, and then off again
    await hass.config_entries.async_unload(entry.entry_id); off = hass.states.get(L_).attributes
    hass.states.async_set(L_, "unavailable", off); await hass.config_entries.async_setup(entry.entry_id); await hass.async_block_till_done()
    hass.states.async_set(L_, "unknown", off); await hass.async_block_till_done(); hass.states.async_set(L_, "off", off); await e.plus(6); assert z2m.take() == []
    # but it was down until the evening
    await hass.config_entries.async_unload(entry.entry_id); await e.at(28, "22:30"); await hass.config_entries.async_setup(entry.entry_id); await hass.async_block_till_done()
    assert sorted(z2m.take(), key=str) == [("zigbee2mqtt/My lamp/set", {"state": None, "brightness": 76, "color_temp": 454}), ("zigbee2mqtt/My spot/set", {"state": None, "brightness": 76})]
    # switched on and off by hand, then reset: prepared again, because the light itself changed
    z2m.state("lamp", state="ON", brightness=20, color_temp=300, color_mode="color_temp"); await hass.async_block_till_done(); await e.plus(1); z2m.state("lamp", state="OFF"); await hass.async_block_till_done(); z2m.take()
    await e.plus(6); assert [p["state"] for t, p in z2m.take()] == [None]
