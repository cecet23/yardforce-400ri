import pathlib
import pytest, yaml
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed, async_mock_service
TZ=ZoneInfo("Europe/Rome")
PKG=yaml.safe_load(open(pathlib.Path(__file__).parents[1]/"examples/mower_rules.yaml").read().replace('timeout: "00:02:00"',"timeout: 0").replace('delay: "00:01:00"',"delay: 0"))
M="lawn_mower.yard_force_400ri"; W="binary_sensor.yard_force_400ri_mowing_window"; S="sensor.my_"; ST="sensor.yard_force_400ri_state"
class E:
    def __init__(s,h,f): s.h=h; s.f=f
    async def at(s,t):
        s.f.move_to(t); async_fire_time_changed(s.h,t); await s.h.async_block_till_done(); await s.h.async_block_till_done()
    async def step(s,m):
        for _ in range(m): await s.at(dt_util.now()+timedelta(minutes=1))
    def v(s): return s.h.states.get("sensor.mower_verdict").state
    def o(s): return s.h.states.get("sensor.mower_today").state
    async def set(s,k,v):
        s.h.states.async_set(k,v)
        for _ in range(3): await s.h.async_block_till_done()
    async def num(s,k,v): await s.h.services.async_call("input_number","set_value",{"entity_id":"input_number.mower_"+k,"value":v},blocking=True); await s.h.async_block_till_done()
    async def bo(s,k,v=True): await s.h.services.async_call("input_boolean","turn_on" if v else "turn_off",{"entity_id":"input_boolean.mower_"+k},blocking=True); await s.h.async_block_till_done()
    async def dt(s,k,**v): await s.h.services.async_call("input_datetime","set_datetime",{"entity_id":"input_datetime.mower_"+k,**v},blocking=True); await s.h.async_block_till_done()
@pytest.fixture
async def e(hass,freezer):
    await hass.config.async_set_time_zone("Europe/Rome")
    freezer.move_to(datetime(2027,5,3,8,0,2,tzinfo=TZ)) # Monday
    x=E(hass,freezer)
    for k,v in dict(rain_rate="0.0",humidity="60",temperature="22",dew_point="12",total_rain="919.3").items(): hass.states.async_set(S+k,v)
    hass.states.async_set(M,"docked"); hass.states.async_set(W,"off"); hass.states.async_set(ST,"charging")
    for z in "12": hass.states.async_set("switch.my_irrigation_"+z,"off"); hass.states.async_set("sensor.my_soil_moisture_"+z,"unavailable")
    x.n=async_mock_service(hass,"notify","my_phone"); x.start=[]; x.works=True
    async def st(c):
        x.start.append(c)
        if not x.works:
            from homeassistant.exceptions import HomeAssistantError
            raise HomeAssistantError("no")
        hass.states.async_set(W,"on"); hass.states.async_set(M,"mowing")
    hass.services.async_register("lawn_mower","start_mowing",st); x.dock=async_mock_service(hass,"lawn_mower","dock"); x.on=async_mock_service(hass,"switch","turn_on"); x.off=async_mock_service(hass,"switch","turn_off")
    for d in("input_boolean","input_datetime","input_number","template","automation"): assert await async_setup_component(hass,d,{d:PKG[d]}),d
    await hass.async_block_till_done()
    assert len(hass.states.async_entity_ids("automation"))==len(PKG["automation"]) and not [a for a in hass.states.async_all("automation") if a.state!="on"]
    assert await async_setup_component(hass,"script",{"script":PKG["script"]})
    await hass.services.async_call("script","mower_set_defaults",blocking=True); await hass.async_block_till_done()
    await x.step(1); return x
D=lambda d,h,m=0: datetime(2027,5,d,h,m,2,tzinfo=TZ)
async def test_normal(e):
    assert e.v()=="OK to mow" and e.o()=="Scheduled"
    await e.at(D(3,14,1)); await e.step(6); assert not e.start          # automatic is off
    await e.bo("automatic"); await e.at(D(5,13,55)); await e.step(3); assert not e.start
    await e.at(D(5,14,3)); await e.step(3); assert len(e.start)==1 and len(e.on)==1
    assert "started" in e.n[-1].data["message"]
    assert e.o()=="Done"; await e.step(12); assert len(e.start)==1
    n=len(e.n); await e.at(D(5,16,30)); await e.step(2); assert len(e.n)==n          # no "skipped" message
    await e.at(D(5,20,30)); assert len(e.dock)==1
async def test_failed_start(e):
    e.works=False; await e.bo("automatic"); await e.at(D(3,14,4)); await e.step(20); assert len(e.start)==1
    assert "does not seem" in e.n[-1].data["message"] and len(e.off)==1
async def test_rain_during(e):
    await e.set(M,"docked"); await e.set(W,"on")                          # charging with the window open
    await e.set(S+"rain_rate","1.2"); assert len(e.dock)==1 and "raining" in e.n[-1].data["message"]
async def test_rain_idle(e):
    await e.set(S+"rain_rate","1.2"); assert not e.dock and not e.n; assert "it is raining" in e.v()
async def test_wet_and_recover(e):
    await e.bo("automatic"); await e.at(D(3,10)); await e.set(S+"total_rain","920.3"); assert "1.0 mm, 6 h" in e.v()
    await e.set(S+"total_rain","924.8"); await e.step(1); assert "5.5 mm, 24 h" in e.v(),e.v()
    await e.at(D(3,14,2)); await e.step(5); assert not e.start
    await e.at(D(3,16,30)); await e.step(2); assert "5.5 mm" in e.n[-1].data["message"] and "again tomorrow" in e.n[-1].data["message"]
    await e.at(D(4,9)); await e.step(1); assert e.o()=="Catch-up"   # Tuesday
    await e.at(D(4,14,3)); await e.step(4); assert len(e.start)==1
    await e.set(W,"on"); await e.set(W,"off"); await e.at(D(6,9)); await e.step(1); assert e.o()=="Rest"
async def test_memory_edge(e):
    await e.set(S+"total_rain","unavailable"); await e.set(S+"total_rain","919.3"); assert e.v()=="OK to mow"
    await e.set(S+"total_rain","0.0"); assert e.v()=="OK to mow"      # yearly reset
    await e.set(S+"total_rain","0.4"); assert "0.4 mm" in e.v()
    await e.num("rain_gauge",0); await e.num("rain_amount",0); await e.set(S+"total_rain","919.3"); assert e.v()=="OK to mow"
async def test_blocks(e):
    for k,bad,good,t in((S+"humidity","80","60","humid air 80%"),(S+"dew_point","20","12","dew point, 2.0"),(S+"humidity","unavailable","60","humidity sensor not available"),(M,"unavailable","docked","not connected"),(M,"error","docked","not docked"),("switch.my_irrigation_1","on","on","irrigation running")):
        await e.set(k,bad); assert t in e.v(),(t,e.v()); await e.set(k,good)
    await e.set("switch.my_irrigation_1","off"); assert "just irrigated, 6 h" in e.v()
    await e.at(D(3,15)); await e.step(1); assert e.v()=="OK to mow"
    await e.set("sensor.my_soil_moisture_2","90"); assert e.v()=="OK to mow"
    await e.num("max_soil",70); assert "soil sensor 2 at 90%" in e.v()
async def test_alerts(e):
    await e.set(ST,"stuck"); assert "Stuck" in e.n[-1].data["message"]; await e.set(ST,"charging")
    n=len(e.n); await e.set(M,"returning"); await e.step(25); assert len(e.n)==n; await e.step(7); assert len(e.n)==n+1
    await e.set(M,"docked"); await e.set(M,"unavailable"); await e.step(17); assert len(e.n)==n+1
    await e.set(M,"docked"); await e.set(W,"on"); await e.set(M,"unavailable"); await e.step(17); assert "15 minutes" in e.n[-1].data["message"]
    n=len(e.n); await e.set(M,"docked"); await e.set(W,"off"); await e.step(35); assert len(e.n)==n

SENSORS=[S+k for k in("rain_rate","humidity","temperature","dew_point","total_rain","soil_moisture_1","soil_moisture_2")]+["switch.my_irrigation_1","switch.my_irrigation_2"]
async def drop(e,*ids):
    for i in ids: e.h.states.async_remove(i)
    for _ in range(3): await e.h.async_block_till_done()
async def test_without_any_sensor(e):
    await drop(e,*SENSORS); await e.step(1); assert e.v()=="OK to mow"
    a=e.h.states.get("sensor.mower_verdict").attributes["skipped_checks"]; assert a.count(",")==8 and "rain now" in a
    await e.set(M,"error"); assert "not docked" in e.v(); await e.set(M,"docked")
    await e.bo("automatic"); await e.at(D(3,14,3)); await e.step(4); assert len(e.start)==1 and e.o()=="Done"
    await e.at(D(3,20,30)); assert len(e.dock)==1                        # days, times and evening return still work
async def test_each_sensor_is_optional(e):
    for k in SENSORS[:5]:
        v=e.h.states.get(k).state; await drop(e,k); assert e.v()=="OK to mow",(k,e.v())
        await e.set(k,"unavailable"); assert "not available" in e.v(),k; await e.set(k,v); assert e.v()=="OK to mow"
    assert e.h.states.get("sensor.mower_verdict").attributes["skipped_checks"]=="none"
async def test_rain_without_counter(e):
    await drop(e,S+"total_rain"); await e.step(1); await e.set(S+"rain_rate","1"); assert "it is raining" in e.v()
    await e.at(D(3,12)); await e.set(S+"rain_rate","0"); assert "it rained, 24 h to wait" in e.v(),e.v()
    await e.at(D(4,12,5)); await e.step(1); assert e.v()=="OK to mow"
async def test_names_can_be_replaced():
    t=(pathlib.Path(__file__).parents[1]/"examples/mower_rules.yaml").read_text()
    for k in SENSORS: t=t.replace(k,"x.x")
    assert "my_" not in t.replace("notify.my_phone","")                 # nothing is built from pieces
async def test_weather_entity(hass):
    W2=yaml.safe_load((pathlib.Path(__file__).parents[1]/"examples/mower_weather.yaml").read_text())
    hass.states.async_set("weather.forecast_home","rainy",{"temperature":20,"humidity":50})
    assert await async_setup_component(hass,"template",W2); await hass.async_block_till_done(); g=lambda k:hass.states.get(S+k).state
    assert (g("rain_rate"),g("humidity"),g("temperature"),g("dew_point"))==("1","50","20","9.3")
    hass.states.async_set("weather.forecast_home","sunny",{"temperature":20,"humidity":100}); await hass.async_block_till_done(); assert g("rain_rate")=="0" and float(g("dew_point"))==20
    hass.states.async_set("weather.forecast_home","unavailable"); await hass.async_block_till_done(); assert g("rain_rate")==g("dew_point")=="unavailable"
