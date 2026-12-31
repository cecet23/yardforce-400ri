import asyncio, json, pathlib, re
import pytest
from custom_components.yardforce_400ri import protocol as P, client as C
from custom_components.yardforce_400ri.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState
RID=bytes.fromhex("0a1b2c3d4e5f"); LOGIN=P.build(1,3,b"\x10"+b"A"*16+b"\x10"+b"B"*16)
@pytest.fixture(autouse=True)
def _en(enable_custom_integrations, socket_enabled): yield
def test_real_frames():
    # real frames, no personal data
    assert P.PING.hex()=="55aa02030206"
    b=bytearray.fromhex("55aa0330 02285c 55aa03100301 16".replace(" ",""))
    assert [(f.kind,f.code,f.content) for f in P.split_frames(b)]==[(0x30,2,b"\x28"),(0x10,3,b"\x01")]
def test_readonly():
    for c in range(256):
        if c in (0x01,0x07,0x11,0x15,0x16,0x18,0x20,0x70,0x83): P.read_request(RID,c)
        else:
            with pytest.raises(ValueError): P.read_request(RID,c)
def test_split_partial_and_bad():
    f=P.build(0,0x81,RID+b"\x0b"); b=bytearray()
    out=[]
    for x in b"\x00\x55"+f+f[:-1]+b"\x00"+f: b.append(x); out+=P.split_frames(b)
    assert len(out)==2
class Srv:
    def __init__(s,ok=True): s.ok=ok; s.rx=[]; s.conns=0; s.w=None; s.sch=bytes(56); s.days=b'\0'; s.hist=[]; s.lie=False; s.rain=1; s.edge=1; s.stuck=False
    async def h(s,r,w):
        try: await s.h2(r,w)
        except OSError: s.err=getattr(s,'err',0)+1
    async def h2(s,r,w):
        s.conns+=1; s.w=w; b=bytearray()
        while (d:=await r.read(999)):
            b+=d
            for f in P.split_frames(b):
                s.rx.append(f)
                if f.kind==3: w.write(P.build(0x30,2,b"\x28"))
                elif f.kind==1: w.write(P.build(0x10,3,b"\x01" if s.ok else b"\x02"))
                elif f.kind==2: w.write(P.build(0x20,f.code,RID+b"\x01"))
                elif f.code in s.__dict__.get("mute",()): pass
                elif f.code==0x71: s.sch=f.content[6:]; s.hist.append(s.sch); w.write(P.build(0,0x71,RID))
                elif f.code==0x12: s.days=f.content[6:]; w.write(P.build(0,0x12,RID))
                elif f.code==0x70: w.write(P.build(0,0x70,RID+(s.sch if not s.lie else bytes(55)+b"\x01")))
                elif f.code==0x11: w.write(P.build(0,0x11,RID+s.days))
                elif f.code in (0x1a,0x1c): w.write(P.build(0,f.code,RID))
                elif f.code==7: w.write(P.build(0,7,RID+bytes([s.edge])))
                elif f.code==8: s.edge=f.content[6]; w.write(P.build(0,8,RID))
                elif f.code==0x20: w.write(P.build(0,0x20,RID+bytes([s.rain])))
                elif f.code==0x21: s.rain=s.rain if s.stuck else f.content[6]; w.write(P.build(0,0x21,RID))
                elif f.code==0x15: w.write(P.build(0,0x15,RID+bytes.fromhex("07ea0b0e11000207ea0b0e103b02")))   # as read from the real mower
                elif f.code==0x16: w.write(P.build(0,0x16,RID+bytes.fromhex("07ea0c1e0f1e07ea0c1e110a07ea0c1c0f2307ea0c1c112a")))
                elif f.code in (5,6,0x29): w.write(P.build(0,f.code,RID)+P.build(0,0x81,RID+{6:b"\x01",0x29:b"\x0e",5:b"\x0c" if any(s.sch) else b"\x09"}[f.code]))
                elif f.code==1: w.write(P.build(0,1,RID+b"RM V5.02_2020(210125)")+P.build(0,0x81,RID+b"\x0b"))
                elif f.code==0x83: w.write(P.build(0,0x83,RID+bytes.fromhex("0100d0640a04")))
                elif f.code==0x18: w.write(P.build(0,0x18,RID+bytes.fromhex("0731220743")))
        w.close()
async def start(ok=True):
    s=Srv(ok); s.srv=await asyncio.start_server(s.h,"127.0.0.1",0); s.port=s.srv.sockets[0].getsockname()[1]; return s
async def flow(hass,port,login=LOGIN.hex(" "),rid="0a:1b:2c:3d:4e:5f"):
    r=await hass.config_entries.flow.async_init(DOMAIN,context={"source":"user"}); assert r["menu_options"]==["local","cloud"]
    r=await hass.config_entries.flow.async_configure(r["flow_id"],{"next_step_id":"cloud"})
    return await hass.config_entries.flow.async_configure(r["flow_id"],{"robot_id":rid,"login":login,"host":"127.0.0.1","port":port})
def iso(x):
    from homeassistant.util import dt as d
    return d.as_utc(d.parse_datetime(x).replace(tzinfo=d.get_default_time_zone())).isoformat()
async def test_full(hass,monkeypatch):
    monkeypatch.setattr(C,"RETRY_MIN",0.2); monkeypatch.setattr(C,"PAUSE",.05)
    s=await start(); r=await flow(hass,s.port); assert r["type"]=="create_entry"
    await asyncio.sleep(1.6); await hass.async_block_till_done()
    st={x.entity_id:x.state for x in hass.states.async_all()}; print(st)
    assert sorted(st.values())==sorted(["charging","100","20.8","1841.6","RM V5.02_2020(210125)","on","docked","off","off","4.5","on","on","no_signal",*[iso(x) for x in ("2026-11-14 17:00","2026-12-30 15:30","2026-12-30 17:10")]])
    s.w.write(P.build(0,0x81,RID+b"\x09")); await asyncio.sleep(.2)
    assert "spare_time" in [x.state for x in hass.states.async_all()]
    n=s.conns; s.w.close(); await asyncio.sleep(1.5); assert s.conns==n+1
    assert "unavailable" not in [x.state for x in hass.states.async_all()]
    assert {(f.kind,f.code) for f in s.rx}<={(3,2),(1,3),(2,3),(2,1),(0,1),(0,0x83),(0,0x18),(0,7),(0,0x20),(0,0x15),(0,0x16)}
    e=hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_unload(e.entry_id); assert e.state is ConfigEntryState.NOT_LOADED
    s.srv.close()
async def test_errors(hass):
    s=await start(False); r=await flow(hass,s.port); assert r["errors"]=={"base":"login_refused"}; s.srv.close()
    r=await flow(hass,1); assert r["errors"]=={"base":"cannot_connect"}
    r=await flow(hass,1,login="55aa",rid="zz"); assert set(r["errors"])=={"robot_id","login"}

from datetime import datetime, timedelta, timezone
TEXT=json.loads((pathlib.Path(__file__).parents[1]/"custom_components/yardforce_400ri/translations/en.json").read_text())["exceptions"]
K=lambda key: re.escape(TEXT[key]["message"])
def frame(head,*parts):
    """Expected frame: header, mower id, data, checksum."""
    raw=bytes.fromhex(head)+RID+bytes.fromhex("".join(parts)); return raw+bytes([sum(raw)%256])
def test_window_matches_app():
    # same layout the app sends for "Wednesday 10:00-12:00" (mower id replaced)
    sch,days=P.today_window(datetime(2026,12,30,10,0),datetime(2026,12,30,12,0))
    assert P.set_schedule(RID,sch)==frame("55aa400071","00"*24,"0a000c000a000c00","00"*24)
    assert P.set_days(RID,days)==frame("55aa090012","08")
    assert P.set_schedule(RID,P.EMPTY_SCHEDULE)==frame("55aa400071","00"*56)
    assert P.set_days(RID,P.NO_DAYS)==frame("55aa090012","00")
    assert P.set_date(RID,datetime(2026,12,27))==frame("55aa0c001a","07ea0c1b")
    assert P.set_time(RID,datetime(2026,12,27,19,33))==frame("55aa0a001c","1321")
    assert P.command_request(RID,5)==frame("55aa080005")
    assert P.today_window(datetime(2026,12,27,1),datetime(2026,12,27,2))[1]==b"\x01" # Sunday
    ok=[]
    for c in range(256):
        try: P.command_request(RID,c); ok.append(c)
        except ValueError: pass
    assert ok==[5,6,0x29]
@pytest.fixture
def clock(monkeypatch):
    class Clock: t=datetime(2026,12,27,19,45,30,tzinfo=timezone(timedelta(hours=1)))
    import custom_components.yardforce_400ri as I
    monkeypatch.setattr(I.dt_util,"now",lambda *a:Clock.t)
    for k,v in dict(SETTLE=.05,CONFIRM_LIMIT=.2,RETRY_MIN=.3,PING_EVERY=.2,PAUSE=.02).items(): monkeypatch.setattr(C,k,v)
    return Clock
async def up(hass):
    s=await start(); await flow(hass,s.port); await asyncio.sleep(1.4)
    m=hass.states.async_entity_ids("lawn_mower")[0]; sw=hass.states.async_entity_ids("switch")[0]
    async def do(d,a,e): await hass.services.async_call(d,a,{"entity_id":e},blocking=True); await asyncio.sleep(.03)
    async def go(): await do("switch","turn_on",sw); await do("lawn_mower","start_mowing",m)
    s.sent=lambda:[f.code for f in s.rx if f.kind==0 and f.code in(5,6,0x29)]
    s.writes=lambda:[f.code for f in s.rx if f.kind==0 and f.code in(0x71,0x12,0x1a,0x1c)]
    return s,m,sw,do,go
async def down(hass,s):
    for e in hass.config_entries.async_entries(DOMAIN): await hass.config_entries.async_unload(e.entry_id)
    s.srv.close()
def cl(hass): return hass.config_entries.async_entries(DOMAIN)[0].runtime_data
async def test_start_home(hass,clock):
    from homeassistant.exceptions import HomeAssistantError
    s,m,sw,do,go=await up(hass); st=lambda e:hass.states.get(e).state
    assert s.sent()==[] and s.writes()==[]
    with pytest.raises(HomeAssistantError,match=K("start_not_allowed")): await do("lawn_mower","start_mowing",m)
    assert s.sent()==[] and s.writes()==[]
    await go(); assert s.sent()==[5]; assert st(m)=="mowing" and st(sw)=="off"
    assert s.sch[0:8]==bytes([19,44,23,59])*2 and not any(s.sch[8:]) and s.days==b"\x01"
    assert cl(hass).until==clock.t.replace(hour=23,minute=59,second=0)
    await do("lawn_mower","dock",m); assert s.sent()==[5,6]; assert not any(s.sch) and s.days==b"\0"; assert cl(hass).until is None
    await go(); await do("lawn_mower","pause",m); assert st(m)=="paused"; assert not any(s.sch)
    n=len(s.writes()); await do("lawn_mower","dock",m); assert len(s.writes())==n # nothing to clear
    await down(hass,s)
async def test_expiry_and_reload(hass,clock):
    s,m,sw,do,go=await up(hass); await go(); await asyncio.sleep(.5); assert s.sent()==[5]
    e=hass.config_entries.async_entries(DOMAIN)[0]
    await hass.config_entries.async_reload(e.entry_id); await asyncio.sleep(.6)
    assert s.sent()==[5] and any(s.sch); assert cl(hass).until is not None      # resumes
    clock.t+=timedelta(hours=5); await asyncio.sleep(.8)
    assert s.sent()==[5,6] and not any(s.sch) and cl(hass).until is None
    await down(hass,s)
async def test_failures(hass,clock):
    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.helpers import issue_registry as ir
    notes=lambda: [i for i in ir.async_get(hass).issues.values() if i.domain==DOMAIN]
    s,m,sw,do,go=await up(hass)
    s.lie=True                                                              # read-back differs: no Start
    with pytest.raises(HomeAssistantError,match=K("schedule_mismatch")): await go()
    assert 5 not in s.sent(); assert notes(); s.lie=False; await asyncio.sleep(1)
    assert not any(s.sch) and cl(hass).until is None and not notes()       # recovers by itself
    s.mute=(5,)                                                             # Start not confirmed: Home + clear
    with pytest.raises(HomeAssistantError,match=K("not_confirmed")): await go()
    assert s.sent()[-2:]==[5,6] and not any(s.sch) and cl(hass).until is None
    s.mute=(0x29,); await go() ; s.mute=(0x29,)                             # Stop unsupported: window still cleared
    with pytest.raises(HomeAssistantError,match=K("not_confirmed")): await do("lawn_mower","pause",m)
    assert not any(s.sch)
    s.mute=(); await go(); s.w.close(); await asyncio.sleep(1); assert any(s.sch) # connection drop and recovery
    clock.t+=timedelta(hours=5); await asyncio.sleep(1); assert not any(s.sch); clock.t=clock.t.replace(hour=12)
    clock.t=clock.t.replace(hour=23,minute=55)
    with pytest.raises(HomeAssistantError,match=K("too_late")): await go()
    clock.t=clock.t.replace(hour=22,minute=30); await go(); assert bytes([22,29,23,59]) in s.sch
    await do("lawn_mower","dock",m); await down(hass,s)

async def test_duration(hass,clock):
    clock.t=clock.t.replace(hour=14,minute=0)
    s,m,sw,do,go=await up(hass); n=hass.states.async_entity_ids("number")[0]; w="binary_sensor.yard_force_400ri_mowing_window"
    assert n=="number.yard_force_400ri_mowing_time" and hass.states.get(w).state=="off"
    await go(); assert bytes([13,59,18,30]) in s.sch and hass.states.get(w).state=="on"
    await do("lawn_mower","dock",m); assert hass.states.get(w).state=="off"
    await hass.services.async_call("number","set_value",{"entity_id":n,"value":2},blocking=True)
    await go(); assert bytes([13,59,16,0]) in s.sch; await do("lawn_mower","dock",m); await down(hass,s)

async def test_start_while_returning(hass,clock):
    s,m,sw,do,go=await up(hass); await go(); await do("lawn_mower","dock",m); assert hass.states.get(m).state=="returning"
    n=len(s.sent()); await go(); assert s.sent()[n:]==[0x29,5] and hass.states.get(m).state=="mowing" and any(s.sch) # stopped first, as seen on the real mower
    await do("lawn_mower","dock",m); cl(hass).data.battery=20; n=len(s.sent()); await go(); assert s.sent()[n:]==[5]   # low battery: let it go home
    await do("lawn_mower","dock",m); await down(hass,s)

async def test_rain_sensor(hass,clock):
    from homeassistant.exceptions import HomeAssistantError
    s,m,sw,do,go=await up(hass); r="switch.yard_force_400ri_mower_rain_sensor"; st=lambda:hass.states.get(r).state
    assert st()=="on" and not any(f.code==0x21 for f in s.rx)                # only read, never written on its own
    await do("switch","turn_off",r); assert s.rain==0 and st()=="off"
    s.mute=(0x21,); await do("switch","turn_off",r); s.mute=()               # not acknowledged, but the check is what counts
    s.stuck=True
    with pytest.raises(HomeAssistantError,match=K("setting_mismatch")): await do("switch","turn_on",r)
    assert st()=="off"; s.stuck=False; await do("switch","turn_on",r); assert s.rain==1 and st()=="on"
    s.mute=(0x20,)
    with pytest.raises(HomeAssistantError,match=K("not_confirmed")): await do("switch","turn_off",r)
    await down(hass,s)
async def test_edge_cut(hass,clock):
    s,m,sw,do,go=await up(hass); e="switch.yard_force_400ri_edge_cut_at_start"; assert hass.states.get(e).state=="on"
    await do("switch","turn_off",e); assert s.edge==0 and s.rain==1 and hass.states.get(e).state=="off"      # only this setting changes
    await do("switch","turn_on",e); assert s.edge==1 and hass.states.get(e).state=="on"; await down(hass,s)
def test_only_known_settings():
    ok=[]
    for c in range(256):
        try: ok.append((c,P.set_setting(RID,c,True)[4]))
        except KeyError: pass
    assert ok==[(7,8),(0x20,0x21)]
async def test_no_answer_to_new_reads(hass,clock,monkeypatch):
    old=Srv.__init__
    def init(s,ok=True): old(s,ok); s.mute=(0x15,0x16,0x20)
    monkeypatch.setattr(Srv,"__init__",init); s,m,sw,do,go=await up(hass)
    assert hass.states.get("switch.yard_force_400ri_mower_rain_sensor").state=="unavailable"
    assert hass.states.get("sensor.yard_force_400ri_last_error").state=="unknown"
    await go(); assert hass.states.get(m).state=="mowing"; await do("lawn_mower","dock",m); await down(hass,s)
async def test_reads_again_when_docked(hass,clock):
    s,m,sw,do,go=await up(hass); n=lambda:sum(f.code==0x16 for f in s.rx)
    await go(); await asyncio.sleep(.5); a=n(); s.w.write(P.build(0,0x81,RID+b"\x0b")); await asyncio.sleep(.6); assert n()==a+1
    await down(hass,s)
def test_records():
    d=P.RobotData(); f=lambda c,h: P.apply(d,RID,P.Frame(0,c,RID+bytes.fromhex(h)))
    for h in ("","000000000000","07ea"): f(0x16,h); f(0x15,h)
    assert d.last_mow_start is None and d.last_error is None
    f(0x16,"07ea0c1f0e0007ea0c1e110a"); assert d.last_mow_start==datetime(2026,12,31,14) and d.last_mow_end is None   # still mowing
    f(0x15,"07ea0b0e110077"); assert (d.last_error,d.last_error_code)==("unknown_code",0x77)
