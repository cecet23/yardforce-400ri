import asyncio
from datetime import datetime, timedelta, timezone
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from custom_components.yardforce_400ri import client as C, local as L, protocol as P
from custom_components.yardforce_400ri.const import DOMAIN
from .test_integration import LOGIN, RID, Srv
M="lawn_mower.yard_force_400ri"
@pytest.fixture(autouse=True)
def _en(enable_custom_integrations, socket_enabled, monkeypatch, unused_tcp_port_factory):
    monkeypatch.setattr(L,"DIRECTORY_PORT",unused_tcp_port_factory()); monkeypatch.setattr(L,"SERVER_PORT",unused_tcp_port_factory())
    monkeypatch.setattr(C,"CONFIRM_LIMIT",.3); monkeypatch.setattr(C,"SETTLE",.05); monkeypatch.setattr(L,"RETRY_MIN",.2); yield
class Robot(Srv):
    """Behaves like the captured mower: directory first, then login, then answers."""
    async def on(s,rid=RID):
        r,w=await asyncio.open_connection("127.0.0.1",L.DIRECTORY_PORT); w.write(P.build(1,0,rid))
        a=await asyncio.wait_for(r.readexactly(12),1) if rid==RID else await r.read(1); w.close()
        s.where=(".".join(map(str,a[5:9])),int.from_bytes(a[9:11]))
        r,w=await asyncio.open_connection(*s.where); s.w2=w; w.write(P.build(1,1,rid+bytes.fromhex("2020120210")))
        s.hello=await asyncio.wait_for(r.readexactly(7),1); s.task=asyncio.create_task(s.h(r,w)); s.w2.write(P.build(3,1)); await asyncio.sleep(1.3)
class Cloud:
    def __init__(s): s.rx=[]; s.n=0
    async def d(s,r,w): await r.read(99); w.write(P.build(0x10,0,bytes([127,0,0,1])+s.port.to_bytes(2))); await r.read(1); w.close()
    async def c(s,r,w):
        s.n+=1; s.w=w; b=bytearray()
        while d:=await r.read(999):
            b+=d; s.rx+=P.split_frames(b)
        w.close()
    async def up(s): s.srv=await asyncio.start_server(s.c,"127.0.0.1",0); s.port=s.srv.sockets[0].getsockname()[1]; s.dir=await asyncio.start_server(s.d,"127.0.0.1",0); return s.dir.sockets[0].getsockname()[1]
async def setup(hass,relay=False):
    e=MockConfigEntry(domain=DOMAIN,unique_id=RID.hex(),data={"host":"x","port":1,"robot_id":RID.hex(),"login":LOGIN.hex()},options={"connection":"local","relay":relay,"address":"127.0.0.1"}); e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id); await hass.async_block_till_done(); return e
async def do(hass,d,a,e): await hass.services.async_call(d,a,{"entity_id":e},blocking=True); await asyncio.sleep(.05)
async def go(hass): await do(hass,"switch","turn_on","switch.yard_force_400ri_allow_start"); await do(hass,"lawn_mower","start_mowing",M)
def test_captured_directory_answer():
    assert P.split_frames(bytearray(P.build(0x10,0,bytes([18,192,174,192])+(33475).to_bytes(2))))[0].content.hex()=="12c0aec082c3"
    assert P.build(3,1).hex()=="55aa02030105" and P.build(0x30,1,L.PING_SECONDS).hex()=="55aa0330015a8d"
async def test_local_without_cloud(hass):
    e=await setup(hass); st=lambda:hass.states.get(M).state
    assert st()=="unavailable"
    x=Robot(); await x.on(); assert x.where==("127.0.0.1",L.SERVER_PORT) and x.hello==P.build(0x10,1,b"\x01")
    assert st()=="docked" and hass.states.get("sensor.yard_force_400ri_battery").state=="100" and hass.states.get("sensor.yard_force_400ri_firmware").state.startswith("RM V5")
    assert any(f.kind==0x30 and f.content==b"\x5a" for f in x.rx) and not any(f.kind==3 for f in x.rx)
    await go(hass); assert st()=="mowing" and any(x.sch)
    x.w2.close(); await asyncio.sleep(.2); assert st()=="unavailable"        # connection drops while mowing
    await x.on(); assert any(x.sch) and hass.states.get("binary_sensor.yard_force_400ri_mowing_window").state=="on"
    await do(hass,"lawn_mower","pause",M); assert st()=="paused" and not any(x.sch)
    await do(hass,"lawn_mower","dock",M); assert st()=="returning"
    assert await hass.config_entries.async_unload(e.entry_id); await asyncio.sleep(.1)
    with pytest.raises(OSError): await asyncio.open_connection("127.0.0.1",L.SERVER_PORT)
async def test_window_expires_while_disconnected(hass,monkeypatch):
    import custom_components.yardforce_400ri as I
    class K: t=datetime(2026,12,28,14,0,tzinfo=timezone(timedelta(hours=1)))
    monkeypatch.setattr(I.dt_util,"now",lambda *a:K.t)
    e=await setup(hass); x=Robot(); await x.on(); await go(hass); x.w2.close(); await asyncio.sleep(.1)
    K.t+=timedelta(hours=5); await x.on(); assert not any(x.sch); assert [f.code for f in x.rx if f.kind==0 and f.code in (5,6)]==[5,6]
    await hass.config_entries.async_unload(e.entry_id)
async def test_other_mower_refused(hass):
    e=await setup(hass)
    r,w=await asyncio.open_connection("127.0.0.1",L.SERVER_PORT); w.write(P.build(1,1,b"\1"*6)); assert await asyncio.wait_for(r.read(9),1)==b""
    x=Robot(); await x.on(); assert hass.states.get(M).state=="docked"; await hass.config_entries.async_unload(e.entry_id)
async def test_relay_keeps_app_working(hass,monkeypatch):
    c=Cloud(); port=await c.up(); monkeypatch.setattr(L,"CLOUD_DIRECTORY","127.0.0.1")
    real=asyncio.open_connection; here=L.DIRECTORY_PORT
    class A:  # only the relay's lookup goes to the fake cloud directory
        def __getattr__(s,k): return getattr(asyncio,k)
        async def open_connection(s,h,p): return await real(h,port if p==here else p)
    monkeypatch.setattr(L,"asyncio",A())
    e=await setup(hass,True); x=Robot(); await x.on(); await asyncio.sleep(.2)
    assert c.rx[0].kind==1 and c.rx[0].content==RID+bytes.fromhex("2020120210")
    assert not any(f.kind==0 and f.code in(1,0x18,0x83) for f in c.rx)         # answers to HA stay in HA
    c.w.write(P.build(0,0x83,RID)); await asyncio.sleep(.2); assert [f.code for f in c.rx if f.kind==0 and f.code==0x83]==[0x83]
    c.w.write(P.build(0,6,RID)); await asyncio.sleep(.2); assert 6 in [f.code for f in x.rx if f.kind==0] and hass.states.get(M).state=="returning" # Dock from the app
    c.w.close(); await asyncio.sleep(.1); await go(hass); assert hass.states.get(M).state=="mowing"      # cloud down, HA keeps working
    await asyncio.sleep(1); assert c.n==2; await do(hass,"lawn_mower","dock",M); assert not any(x.sch)
    await hass.config_entries.async_unload(e.entry_id); c.srv.close(); c.dir.close()
async def test_options(hass):
    e=MockConfigEntry(domain=DOMAIN,unique_id=RID.hex(),data={"host":"127.0.0.1","port":1,"robot_id":RID.hex(),"login":LOGIN.hex()}); e.add_to_hass(hass)
    r=await hass.config_entries.options.async_init(e.entry_id)
    r=await hass.config_entries.options.async_configure(r["flow_id"],{"connection":"local","relay":False,"address":"casa"}); assert r["errors"]=={"address":"invalid_address"}
    r=await hass.config_entries.options.async_configure(r["flow_id"],{"connection":"local","relay":False}); assert r["type"]=="create_entry" and e.options=={"connection":"local","relay":False}

async def test_setup_finds_the_mower(hass,monkeypatch):
    f=hass.config_entries.flow
    r=await f.async_init(DOMAIN,context={"source":"user"}); r=await f.async_configure(r["flow_id"],{"next_step_id":"local"}); assert r["step_id"]=="local"
    r=await f.async_configure(r["flow_id"],{"address":"casa","relay":False}); assert r["errors"]=={"address":"invalid_address"}
    r=await f.async_configure(r["flow_id"],{"address":"127.0.0.1","relay":False}); assert r["type"]=="progress"; await asyncio.sleep(.1)
    a,w=await asyncio.open_connection("127.0.0.1",L.DIRECTORY_PORT); w.write(b"GET / HTTP/1.1\r\n\r\n"); await asyncio.sleep(.1); w.close()   # noise is ignored
    a,w=await asyncio.open_connection("127.0.0.1",L.DIRECTORY_PORT); w.write(P.build(1,0,RID)); assert await asyncio.wait_for(a.read(9),1)==b""; w.close()
    await hass.async_block_till_done(); r=await f.async_configure(r["flow_id"]); assert r["step_id"]=="found" and r["description_placeholders"]["robot_id"]==RID.hex(":")
    r=await f.async_configure(r["flow_id"],{}); assert r["type"]=="create_entry"; await hass.async_block_till_done(); e=r["result"]
    assert e.data=={"robot_id":RID.hex()} and e.options=={"connection":"local","address":"127.0.0.1","relay":False}
    x=Robot(); await x.on(); assert hass.states.get(M).state=="docked"      # works right away, no codes typed
    o=await hass.config_entries.options.async_init(e.entry_id); o=await hass.config_entries.options.async_configure(o["flow_id"],{"connection":"cloud","relay":False}); assert o["errors"]=={"connection":"no_login"}
    r=await f.async_init(DOMAIN,context={"source":"user"}); r=await f.async_configure(r["flow_id"],{"next_step_id":"local"}); r=await f.async_configure(r["flow_id"],{"address":"127.0.0.1","relay":False})
    await hass.async_block_till_done(); r=await f.async_configure(r["flow_id"]) if r["type"]!="abort" else r; assert r["reason"]=="port_in_use"
    await hass.config_entries.async_unload(e.entry_id)
async def test_setup_timeout_and_cancel(hass,monkeypatch):
    import custom_components.yardforce_400ri.config_flow as CF; monkeypatch.setattr(CF,"WAIT_FOR_MOWER",.2); f=hass.config_entries.flow
    async def begin(): r=await f.async_init(DOMAIN,context={"source":"user"}); r=await f.async_configure(r["flow_id"],{"next_step_id":"local"}); return await f.async_configure(r["flow_id"],{"address":"127.0.0.1","relay":False})
    r=await begin(); await asyncio.sleep(.4); await hass.async_block_till_done(); r=await f.async_configure(r["flow_id"]); assert r["step_id"]=="not_found"
    r=await f.async_configure(r["flow_id"],{}); assert r["type"]=="progress"; monkeypatch.setattr(CF,"WAIT_FOR_MOWER",60)
    f.async_abort(r["flow_id"]); await asyncio.sleep(.1); r=await begin(); await asyncio.sleep(.1); f.async_abort(r["flow_id"]); await asyncio.sleep(.1)
    with pytest.raises(OSError): await asyncio.open_connection("127.0.0.1",L.DIRECTORY_PORT) # nothing left listening
