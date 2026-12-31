import importlib.util, logging, pathlib
from types import SimpleNamespace as N
from custom_components.yardforce_400ri import protocol as P
spec=importlib.util.spec_from_file_location("find_codes",pathlib.Path(__file__).parents[1]/"tools/find_codes.py")
F=importlib.util.module_from_spec(spec); spec.loader.exec_module(F)
RID=bytes.fromhex("0a1b2c3d4e5f"); LOGIN=P.build(1,3,b"\x10"+b"A"*16+b"\x10"+b"B"*16)
def test_output_is_accepted_by_the_integration(caplog):
    a=F.FindCodes(); data=P.PING+LOGIN+P.build(2,3,RID)+P.build(2,1,RID)
    for x in data: # split in the worst possible way
        a.tcp_message(N(id="1",server_conn=N(address=("192.0.2.1",33473)),messages=[N(from_client=True,content=bytes([x]))]))
    got=dict(m.split(": ",1) for m in caplog.messages if not m.startswith("Server"))
    assert P.parse_robot_id(got["Mower ID"])==RID and P.parse_login(got["Access code (SECRET)"])==LOGIN
    assert len(caplog.messages)==3
